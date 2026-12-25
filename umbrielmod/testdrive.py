"""Umbriel Test Drive: build an upstream Umbriel state with Nix or from source
and try it in a session of its own. No GTK in this module.

A ref (pull request, branch or commit) is resolved to a full commit SHA with
``git ls-remote`` (no token, as the updater does) and built by one of two
backends. Where Nix is installed, with
``nix build github:noctalia-dev/umbriel/<sha> --out-link <build>/result``; the
out-link is a garbage-collector root, so the build survives
``nix-collect-garbage`` until it is removed here. On Arch, Fedora and openSUSE
Tumbleweed/Slowroll without Nix, from source with Meson into a private prefix
(``testdrive_source``). Every build lives in
``$XDG_DATA_HOME/umbrielmod/builds/<id>/``:

* ``build.json`` – ref, SHA, pull request metadata, dates, status, backend;
* ``build.log`` – the output of ``nix build``, or of fetching and ``build.sh``;
* ``result`` – the out-link (Nix, only after a successful build);
* ``prefix/`` – what ``meson install`` installed (source builds), with
  ``build.sh`` that built it;
* ``config/`` – a writable copy of the whole configuration, includes included;
* ``state/`` and ``cache/`` – Umbriel's own state and log of the test session;
* ``start`` – a script with the start command, written once the build succeeded;
* ``bin/umbrielmod`` – runs the UmbrielMod that wrote ``start``.

A build is never started by UmbrielMod. It shows the path of ``start`` to run
from a TTY (where nothing can be pasted); outside NixOS a login-screen entry
that runs ``start`` can be added (with pkexec). The script runs the build's
``umbriel`` with ``-c`` on the copy, its own ``XDG_STATE_HOME``/
``XDG_CACHE_HOME`` (Umbriel keeps its log and the global-shortcut and
input-capture grants there) and a D-Bus session of its own.
UmbrielMod comes along, and always the very UmbrielMod that wrote the script
(not whichever one comes first on ``PATH``, which may be an older one that
would edit the real configuration): ``bin/umbrielmod`` in the build directory
runs it by its absolute path, the script puts that ``bin`` first on ``PATH``
(for launchers and desktop entries in the session) and checks that the command
still exists before starting anything. The compositor starts it with ``-s``,
marked with ``$UMBRIELMOD_AUTOSTARTED``, and it then brings its window to the
front once (see ``focus_after_autostart``).
``start-umbriel`` is not used: on a systemd system it starts the
``umbriel.service`` unit, which runs the installed Umbriel and drops ``-c``.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import tomlkit

from . import paths, settings, umbriel
from . import testdrive_source as source
from .i18n import _

OWNER_REPO = "noctalia-dev/umbriel"
REPO_URL = f"https://github.com/{OWNER_REPO}"
API_URL = f"https://api.github.com/repos/{OWNER_REPO}"
FLAKE = f"github:{OWNER_REPO}"
SETTING = "show_test_drive"  # settings.json: the page is shown (hidden by default)
BACKEND_SETTING = "test_drive_backend"  # settings.json: "nix" or "source" where both work
# settings.json: the sources ("pr:753", "branch:main", "commit:<sha>") whose risk
# the user accepted with "I understand the risk" before their first build
RISK_SETTING = "test_drive_risk_accepted"
BACKENDS = ("nix", "source")
# set by a build's start script: UmbrielMod started in that test session edits for it
SESSION_ENV = "UMBRIELMOD_TEST_BUILD"
# what the test session loads: the config copy with only the chosen autostart entries
SESSION_FILE = ".umbrielmod-test-session.toml"
# set only on the UmbrielMod the test session starts itself (``umbriel -s``)
AUTOSTART_ENV = "UMBRIELMOD_AUTOSTARTED"
# the command of this very UmbrielMod, set by its launcher (the Nix wrapper, install.sh)
EXE_ENV = "UMBRIELMOD_EXE"
FOCUS_WAIT = 10.0  # seconds to wait for its window to appear in the compositor
FOCUS_POLL = 0.25
FOCUS_FOLLOW_UP = 3.0  # one more look, for autostart programs that map later and take the focus
DEFAULT_AUTOSTART_KEYS = ("general.autostart",)

_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
_SHA = re.compile(r"[0-9a-f]{7,40}")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_PR = re.compile(r"#?(\d{1,6})")
_URL = re.compile(r"(?:https?://)?github\.com/" + re.escape(OWNER_REPO) + r"/(pull|commit|tree)/([^?#]+?)/?(?:[?#].*)?")
_ID_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
# flake input and session names: a "." would make `inputs.<name>` a nested attribute
_NIX_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")


class TestDriveError(RuntimeError):
    """A ref that cannot be resolved, a build that cannot be started, … (message for people)."""

    __test__ = False  # not a test class, despite the name


# --------------------------------------------------------------------------- refs


@dataclass(frozen=True)
class Ref:
    kind: str  # "pr", "branch" or "commit"
    name: str  # "753", "main", "1a2b3c4" (lower case)

    def label(self) -> str:
        if self.kind == "pr":
            return _("Pull request #{number}").format(number=self.name)
        if self.kind == "branch":
            return _("Branch {name}").format(name=self.name)
        return _("Commit {sha}").format(sha=self.name[:7])


def source_key(ref: Ref) -> str:
    """What the risk is accepted for: one pull request, branch or commit."""
    return f"{ref.kind}:{ref.name}"


def risk_accepted(ref: Ref) -> bool:
    """The user accepted the risk for this source (pull request, branch or
    commit), or it has a build already: its first build was confirmed then."""
    accepted = settings.get(RISK_SETTING)
    if isinstance(accepted, list) and source_key(ref) in accepted:
        return True
    return any(b.kind == ref.kind and b.ref == ref.name for b in list_builds())


def accept_risk(ref: Ref) -> None:
    """Remember "I understand the risk" for this source."""
    accepted = settings.get(RISK_SETTING)
    accepted = [k for k in accepted if isinstance(k, str)] if isinstance(accepted, list) else []
    if source_key(ref) not in accepted:
        settings.set(RISK_SETTING, [*accepted, source_key(ref)])


def valid_branch(name: str) -> bool:
    """The rules of `git check-ref-format --branch` that matter for input."""
    if not name or name.startswith(("-", "/")) or name.endswith(("/", ".", ".lock")) or name == "@":
        return False
    if any(c in name for c in " ~^:?*[\\\t\n") or ".." in name or "@{" in name or "//" in name:
        return False
    return not any(part.startswith(".") for part in name.split("/"))


def parse_ref(text: str) -> Ref:
    """``#753`` or ``753`` (a pull request), a commit SHA (7 to 40 hex digits),
    a GitHub link to a pull request, commit or branch, or a branch name."""
    text = text.strip()
    if not text:
        raise TestDriveError(_("Enter a pull request number, a branch or a commit."))
    if m := _URL.fullmatch(text):
        kind, rest = m.groups()
        if kind == "pull":
            return parse_ref(rest.split("/", 1)[0])
        text = rest
        if kind == "tree":
            if valid_branch(text):
                return Ref("branch", text)
            raise TestDriveError(_("“{text}” is not a valid branch name.").format(text=text))
    if m := _PR.fullmatch(text):
        if text.startswith("#") or len(text) < 7:
            return Ref("pr", str(int(m.group(1))))
    if _SHA.fullmatch(text.lower()) and (not text.isdigit() or len(text) >= 7):
        return Ref("commit", text.lower())
    if valid_branch(text):
        return Ref("branch", text)
    raise TestDriveError(_("“{text}” is neither a pull request, a commit nor a branch name.").format(text=text))


def ls_remote(*patterns: str, timeout: float = 20) -> dict[str, str]:
    """``git ls-remote`` of the upstream repository: {ref: sha}. Raises TestDriveError."""
    try:
        proc = subprocess.run(["git", "ls-remote", REPO_URL, *patterns], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=_ENV, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TestDriveError(_("Could not reach {url}: {error}").format(url=REPO_URL, error=exc)) from exc
    if proc.returncode != 0:
        raise TestDriveError(_("Could not reach {url}: {error}").format(
            url=REPO_URL, error=proc.stderr.strip() or proc.returncode))
    refs = {}
    for line in proc.stdout.splitlines():
        sha, _sep, name = line.partition("\t")
        if _FULL_SHA.fullmatch(sha) and name:
            refs[name] = sha
    return refs


def fetch_json(url: str, timeout: float = 10):
    """GET a GitHub API URL without a token; None offline, when rate-limited or on any error."""
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "umbrielmod-test-drive"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
            return json.loads(response.read(1 << 22).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None


LsRemote = Callable[..., dict[str, str]]
Fetch = Callable[[str], object]


def resolve(ref: Ref, *, ls: LsRemote = ls_remote, fetch: Fetch = fetch_json) -> str:
    """The full commit SHA ``ref`` points at now. Raises TestDriveError."""
    if ref.kind == "pr":
        name = f"refs/pull/{ref.name}/head"
        sha = ls(name).get(name)
        if not sha:
            raise TestDriveError(_("Pull request #{number} does not exist upstream.").format(number=ref.name))
        return sha
    if ref.kind == "branch":
        name = f"refs/heads/{ref.name}"
        sha = ls(name).get(name)
        if not sha:
            raise TestDriveError(_("Branch “{name}” does not exist upstream.").format(name=ref.name))
        return sha
    if _FULL_SHA.fullmatch(ref.name):
        return ref.name
    # a short SHA: a branch or pull request head that starts with it, else the GitHub API
    found = {sha for sha in ls().values() if sha.startswith(ref.name)}
    if len(found) == 1:
        return found.pop()
    data = fetch(f"{API_URL}/commits/{ref.name}")
    sha = data.get("sha") if isinstance(data, dict) else None
    if isinstance(sha, str) and _FULL_SHA.fullmatch(sha):
        return sha
    raise TestDriveError(_("Commit {sha} could not be found. Enter the full commit SHA.").format(sha=ref.name))


@dataclass
class Meta:
    """What is shown before building. Everything but ``url`` may stay empty (offline)."""

    title: str = ""
    author: str = ""
    state: str = ""  # "open", "draft", "merged", "closed" (pull requests)
    base: str = ""  # target branch of a pull request
    url: str = ""  # the pull request, branch or commit on GitHub
    diff_url: str = ""  # the changes
    head: str = ""  # current head SHA of a pull request (to notice new commits)


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def pr_state(data: dict) -> str:
    if data.get("merged_at") or data.get("merged") is True:
        return "merged"
    if data.get("state") == "closed":
        return "closed"
    return "draft" if data.get("draft") is True else "open"


def metadata(ref: Ref, sha: str, *, fetch: Fetch = fetch_json) -> Meta:
    """Title, author, state and links. Without network only the links."""
    if ref.kind == "pr":
        meta = Meta(url=f"{REPO_URL}/pull/{ref.name}", diff_url=f"{REPO_URL}/pull/{ref.name}/files")
        data = fetch(f"{API_URL}/pulls/{ref.name}")
        if isinstance(data, dict):
            meta.title = _text(data.get("title"))
            meta.author = _text((data.get("user") or {}).get("login") if isinstance(data.get("user"), dict) else "")
            meta.state = pr_state(data)
            base, head = data.get("base"), data.get("head")
            meta.base = _text(base.get("ref")) if isinstance(base, dict) else ""
            meta.head = _text(head.get("sha")) if isinstance(head, dict) else ""
        return meta
    meta = Meta(url=f"{REPO_URL}/tree/{ref.name}" if ref.kind == "branch" else f"{REPO_URL}/commit/{sha}",
                diff_url=f"{REPO_URL}/compare/main...{sha}" if ref.kind == "branch" else f"{REPO_URL}/commit/{sha}")
    data = fetch(f"{API_URL}/commits/{sha}")
    if isinstance(data, dict):
        commit = data.get("commit") if isinstance(data.get("commit"), dict) else {}
        meta.title = _text(commit.get("message")).split("\n", 1)[0]
        login = (data.get("author") or {}).get("login") if isinstance(data.get("author"), dict) else ""
        name = (commit.get("author") or {}).get("name") if isinstance(commit.get("author"), dict) else ""
        meta.author = _text(login) or _text(name)
    return meta


# --------------------------------------------------------------------------- builds


def builds_dir() -> Path:
    return paths.data_home() / "umbrielmod" / "builds"


def build_id(ref: Ref, sha: str) -> str:
    """``pr-753-<sha7>``, ``branch-<name>-<sha7>`` or ``commit-<sha7>``."""
    short = sha[:7]
    if ref.kind == "pr":
        return f"pr-{ref.name}-{short}"
    if ref.kind == "branch":
        name = _ID_UNSAFE.sub("-", ref.name).strip("-.")[:40] or "branch"
        return f"branch-{name}-{short}"
    return f"commit-{short}"


STATUSES = ("building", "ok", "failed", "cancelled")


@dataclass
class Build:
    id: str
    kind: str  # Ref.kind
    ref: str  # Ref.name
    sha: str
    title: str = ""
    author: str = ""
    state: str = ""  # pull request state when it was built
    base: str = ""
    url: str = ""
    diff_url: str = ""
    created: str = ""  # ISO 8601, when the build was started
    finished: str = ""
    status: str = "building"  # one of STATUSES
    pid: int = 0  # of the `nix build` process while building
    preparing: int = 0  # PID of the UmbrielMod that prepares it, until the build process starts
    store_path: str = ""  # what the out-link points to
    log: str = "build.log"  # relative to the build directory
    # autostart entries of the config copy started in the test session (all others are not)
    autostart: list = field(default_factory=list)
    # config keys that hold autostart commands (from the schema; string arrays)
    autostart_keys: list = field(default_factory=lambda: list(DEFAULT_AUTOSTART_KEYS))
    backend: str = "nix"  # one of BACKENDS; builds from before source builds are Nix builds
    session_entry: str = ""  # the login-screen entry written for it (source.SESSIONS_DIR)
    extra: dict = field(default_factory=dict)  # keys of a newer build.json, kept as they are
    # where it was loaded from (not stored): a test session may have another XDG_DATA_HOME
    location: Path | None = field(default=None, compare=False, repr=False)

    # ----------------------------------------------------------------- places

    @property
    def path(self) -> Path:
        return self.location or builds_dir() / self.id

    @property
    def result(self) -> Path:
        return self.path / "result"

    @property
    def prefix(self) -> Path:
        """Where a source build is installed (final: Umbriel must not be moved after installing)."""
        return self.path / "prefix"

    @property
    def source_dir(self) -> Path:
        return self.path / "source"

    @property
    def build_script(self) -> Path:
        return self.path / "build.sh"

    @property
    def binary(self) -> Path:
        if self.backend == "source":
            return self.prefix / "bin" / "umbriel"
        return self.result / "bin" / "umbriel"

    def built(self) -> bool:
        """What the backend leaves behind after a successful build is there:
        the store path of the out-link, or the installed Umbriel and the mark
        ``build.sh`` writes as its very last step."""
        if self.backend == "source":
            return (self.path / source.BUILT_MARK).is_file() and os.access(self.binary, os.X_OK)
        return _store_path(self.result) is not None

    @property
    def config_dir(self) -> Path:
        return self.path / "config"

    @property
    def config(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def session_config(self) -> Path:
        """The file the test session is started with: it includes the config copy
        and sets only the autostart entries chosen for the session."""
        return self.config_dir / SESSION_FILE

    @property
    def log_path(self) -> Path:
        return self.path / self.log

    @property
    def ref_obj(self) -> Ref:
        return Ref(self.kind, self.ref)

    def label(self) -> str:
        """``PR #753`` / ``main`` / ``1a2b3c4`` and the short SHA."""
        if self.kind == "pr":
            return _("PR #{number} ({sha})").format(number=self.ref, sha=self.sha[:7])
        if self.kind == "branch":
            return f"{self.ref} ({self.sha[:7]})"
        return self.sha[:7]

    # ----------------------------------------------------------------- json

    def to_json(self) -> dict:
        data = asdict(self)
        extra = data.pop("extra")
        data.pop("location")
        return {**extra, **data}

    @classmethod
    def from_json(cls, data: dict) -> Build:
        known = {f.name for f in fields(cls)} - {"extra", "location"}
        values = {k: v for k, v in data.items() if k in known}
        for key in list(values):  # a value of the wrong type: the default
            value = values[key]
            if key in ("autostart", "autostart_keys"):
                ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
            else:
                ok = isinstance(value, int if key in ("pid", "preparing") else str) and not isinstance(value, bool)
            if key == "backend":
                ok = value in BACKENDS
            if not ok:
                values.pop(key)
        if not all(isinstance(values.get(k), str) and values.get(k) for k in ("id", "kind", "ref", "sha")):
            raise ValueError("build.json without id, kind, ref or sha")
        return cls(**values, extra={k: v for k, v in data.items() if k not in known})

    def save(self) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".build.json.", dir=self.path)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.to_json(), fh, indent=2)
            os.replace(tmp, self.path / "build.json")
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    # ----------------------------------------------------------------- state

    def running(self) -> bool:
        """The `nix build` or ``build.sh`` of this build is still running (also one
        started by an earlier UmbrielMod: it goes on when the app is closed)."""
        if self.status != "building":
            return False
        if self.preparing and not self.pid:
            return self.is_preparing()
        if self.backend == "source":
            return _script_alive(self.pid, self.build_script)
        return _nix_build_alive(self.pid, self.sha)

    def is_preparing(self) -> bool:
        """An UmbrielMod still fetches its source and copies the configuration."""
        if self.preparing <= 0 or self.pid:  # with a build process it is past that
            return False
        return self.path in _PREPARING if self.preparing == os.getpid() else _umbrielmod_alive(self.preparing)

    def refresh(self) -> bool:
        """Settle the status of a build whose process is gone (it finished while
        UmbrielMod was closed, or the computer was restarted). True when it changed."""
        # builds made before the script (or this version of it) get it, and the link in
        # the home directory where its name is free (an existing link is never taken over)
        if self.status == "ok" and self.write_start_script() and not os.path.lexists(self.home_link):
            link_home(self)
        if self.status != "building" or self.running():
            return False
        self._finish(0 if self.built() else 1)
        return True

    def _finish(self, returncode: int, *, cancelled: bool = False) -> None:
        built = self.built()
        self.status = "cancelled" if cancelled and not built else ("ok" if returncode == 0 and built else "failed")
        self.store_path = (_store_path(self.result) or "") if self.backend == "nix" else ""
        self.pid = self.preparing = 0
        self.finished = now()
        self.save()
        if self.status == "ok" and self.write_start_script():
            link_home(self)

    @property
    def start_script(self) -> Path:
        return self.path / "start"

    @property
    def shim(self) -> Path:
        """``bin/umbrielmod``: the UmbrielMod that wrote the start script, first
        on the test session's ``PATH``."""
        return self.path / "bin" / "umbrielmod"

    def write_start_script(self) -> bool:
        """Write ``start`` (a short path to type on a TTY instead of the long
        command: no clipboard there), the session file it starts with and the
        ``bin/umbrielmod`` it puts first on ``PATH``, which runs this very
        UmbrielMod. Unchanged files are left alone. False when one cannot be
        written."""
        write_session_config(self)
        launch = umbrielmod_launch()
        shim = ("#!/bin/sh\n"
                "# Umbriel Test Drive: the UmbrielMod that wrote ../start, for its test session.\n"
                f'exec {launch.command()} "$@"\n')
        uid = os.getuid()
        foreign = _("This test build belongs to {user} (uid {uid}); only that user can start it.").format(
            user=user_name(uid), uid=uid)
        gone = _("The UmbrielMod that wrote this script is gone:")
        again = _("Open Test Drive (Danger Zone) in the UmbrielMod to use; it writes this script again.")
        text = (f"#!/bin/sh\n"
                f"# Umbriel Test Drive: starts build {self.id} (commit {self.sha}) on its configuration copy,\n"
                f"# with its own state, log and D-Bus session, the autostart entries chosen for it\n"
                f"# and UmbrielMod editing for it. Run it from a free text console.\n"
                f'if [ "$(id -u)" != "{uid}" ]; then  # its build, copy and state belong to that user\n'
                f"  printf '%s\\n' {shlex.quote(foreign)} >&2\n"
                f"  exit 1\n"
                f"fi\n"
                f"for need in {' '.join(shlex.quote(n) for n in (*launch.needs, str(self.shim)))}; do\n"
                f'  if [ ! -e "$need" ]; then\n'
                f"    printf '%s %s\\n%s\\n' {shlex.quote(gone)} \"$need\" {shlex.quote(again)} >&2\n"
                f"    exit 1\n"
                f"  fi\n"
                f"done\n"
                f"PATH={shlex.quote(str(self.shim.parent))}:$PATH\n"
                f"export PATH\n"
                f"exec {self.start_command()}\n")
        try:
            self.shim.parent.mkdir(exist_ok=True)
        except OSError:
            return False
        return _write_if_changed(self.shim, shim) and _write_if_changed(self.start_script, text)

    @property
    def home_link(self) -> Path:
        """``~/umbriel-pr-753.sh``, ``~/umbriel-<branch>.sh`` or ``~/umbriel-<sha7>.sh``:
        a link to the start script, short enough to type on a TTY."""
        return Path.home() / home_link_name(self)

    def tty_path(self) -> str:
        """What to type on a TTY: the link in the home directory when it is
        this build's, else the start script's own path."""
        if own_link_target(self.home_link) == self.start_script:
            return "~/" + shlex.quote(self.home_link.name)
        return self.start_path()

    def home_link_blocked(self) -> bool:
        """The link's name is taken by something UmbrielMod did not make (a
        file, a directory, a foreign link): it is never replaced."""
        return os.path.lexists(self.home_link) and own_link_target(self.home_link) is None

    def start_path(self) -> str:
        """The start script's path to type, with ``~`` for the home directory."""
        try:
            rel = self.start_script.relative_to(Path.home())
        except ValueError:
            return shlex.quote(str(self.start_script))
        return "~/" + shlex.quote(str(rel))

    def size(self) -> int:
        """Bytes of the built Umbriel (its own store path, not what it shares
        with the system; the prefix of a source build)."""
        if self.backend == "source":
            return _tree_size(self.prefix) if self.prefix.is_dir() else 0
        store = _store_path(self.result)
        return _tree_size(Path(store)) if store else 0

    def start_command(self) -> str:
        """The command to start this build from a TTY (see the module docstring)."""
        env = [f"{SESSION_ENV}={self.path}", f"XDG_STATE_HOME={self.path / 'state'}",
               f"XDG_CACHE_HOME={self.path / 'cache'}"]
        argv = ["env", *env, "dbus-run-session", str(self.binary), "-c", str(self.session_config),
                "-s", f"env {AUTOSTART_ENV}=1 {shlex.quote(str(self.shim))}"]
        return shlex.join(argv)

    def nixos_snippet(self) -> str:
        """A NixOS module for a permanent session entry of this pinned build."""
        name = _NIX_NAME_UNSAFE.sub("-", f"umbriel-test-{self.id}")
        return NIXOS_SNIPPET.format(
            sha=self.sha, name=name, input=_NIX_NAME_UNSAFE.sub("-", f"umbriel-{self.id}"),
            label=_nix_indented(self.label()), state=_nix_indented(str(self.path / "state")),
            cache=_nix_indented(str(self.path / "cache")), config=_nix_indented(str(self.session_config)),
            env=SESSION_ENV, build=_nix_indented(str(self.path)))


def _nix_indented(text: str) -> str:
    r"""``text`` as literal content of a Nix indented string (``''…''``).

    Every ``'`` becomes ``''\'`` and ``${`` becomes ``''${``, so a branch name can
    neither end the string nor interpolate. Escaping only ``''`` is not enough:
    ``'${`` would turn into ``'''${``, which still interpolates."""
    return text.replace("'", "''\\'").replace("${", "''${")


NIXOS_SNIPPET = """\
# flake.nix, inputs: the build pinned to its commit
#   {input}.url = "github:noctalia-dev/umbriel/{sha}";
# then, in a NixOS module that gets `inputs` (specialArgs):
{{ pkgs, inputs, ... }}:
let
  build = inputs.{input}.packages.${{pkgs.stdenv.hostPlatform.system}}.default;
  session = pkgs.writeTextDir "share/wayland-sessions/{name}.desktop" ''
    [Desktop Entry]
    Name=Umbriel Test Drive: {label}
    Comment=Umbriel {sha}
    Exec=${{pkgs.coreutils}}/bin/env {env}={build} XDG_STATE_HOME={state} XDG_CACHE_HOME={cache} ${{pkgs.dbus}}/bin/dbus-run-session ${{build}}/bin/umbriel -c {config}
    Type=Application
    DesktopNames=Umbriel
  '';
in
{{
  services.displayManager.sessionPackages = [ (session // {{ providedSessions = [ "{name}" ]; }}) ];
}}
"""


def now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _store_path(link: Path) -> str | None:
    """Where an out-link points, if that store path still exists."""
    try:
        if not link.is_symlink():
            return None
        target = os.path.realpath(link)
    except OSError:
        return None
    return target if os.path.isdir(target) else None


def _tree_size(root: Path) -> int:
    total = 0
    for directory, _dirs, names in os.walk(root):
        for name in names:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                pass
    return total


_PREPARING: set[Path] = set()  # builds a thread of this process prepares (see Build.is_preparing)


def _umbrielmod_alive(pid: int) -> bool:
    """``pid`` is an UmbrielMod of this user (not a recycled PID of something else)."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return b"umbrielmod" in fh.read().lower() and os.stat(f"/proc/{pid}").st_uid == os.getuid()
    except OSError:
        return False


def _nix_build_alive(pid: int, sha: str) -> bool:
    """``pid`` is a `nix build` of ``sha`` (not a recycled PID of something else)."""
    if pid <= 0:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return False
    except OSError:
        return False
    # argv[0] is nix, or an interpreter running a script called nix
    return any(os.path.basename(a) == "nix" for a in argv[:2]) and any(a.endswith(sha) for a in argv)


def _script_alive(pid: int, script: Path) -> bool:
    """``pid`` is the shell running ``script`` (a source build's ``build.sh``)."""
    if pid <= 0:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return False
    except OSError:
        return False
    return str(script) in argv[:2]


def load_build(build_dir: Path) -> Build | None:
    try:
        data = json.loads((build_dir / "build.json").read_text(encoding="utf-8"))
        build = Build.from_json(data) if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None
    if build is None or build.id != build_dir.name:
        return None
    build.location = build_dir
    return build


def list_builds() -> list[Build]:
    """All builds, newest first; builds that finished while nobody watched are settled."""
    try:
        dirs = [d for d in builds_dir().iterdir() if d.is_dir() and not d.is_symlink()]
    except OSError:
        return []
    builds = [b for b in (load_build(d) for d in dirs) if b is not None]
    for b in builds:
        b.refresh()
    return sorted(builds, key=lambda b: b.created, reverse=True)


def get_build(build_id_: str) -> Build | None:
    return load_build(builds_dir() / build_id_) if build_id_ and "/" not in build_id_ else None


def new_build(ref: Ref, sha: str, meta: Meta, backend: str = "nix", *, preparing: bool = False) -> Build:
    """build.json for a build that is about to start (``preparing``: once its
    preparation is done). Raises TestDriveError when this commit is already
    built or being built."""
    build = Build(id=build_id(ref, sha), kind=ref.kind, ref=ref.name, sha=sha, title=meta.title,
                  author=meta.author, state=meta.state, base=meta.base, url=meta.url, diff_url=meta.diff_url,
                  created=now(), backend=backend)
    old = load_build(build.path)
    if old is not None:
        old.refresh()
        if old.running() or old.status == "ok":
            raise TestDriveError(_("{build} is already built – remove it first to build it again.").format(
                build=old.label()) if old.status == "ok" else
                _("{build} is being built already.").format(build=old.label()))
        _remove_tree(build.path)  # a failed or cancelled attempt: start over
    elif build.path.exists() or build.path.is_symlink():
        _remove_tree(build.path)  # a leftover without a readable build.json
    build.path.mkdir(parents=True)
    if preparing:
        build.preparing = os.getpid()
        _PREPARING.add(build.path)
    build.save()
    return build


class MissingDependencies(TestDriveError):
    """A source build needs what is not installed (nothing was built)."""

    def __init__(self, problems: list[source.Problem], distro: source.Distro | None,
                 unavailable: list[source.Unavailable] | None = None):
        self.problems = problems
        self.distro = distro
        self.unavailable = unavailable or []  # apt: packages the package sources have in no fitting version
        super().__init__(_("Missing build dependencies:") + "\n" + "\n".join(p.text() for p in problems))

    def packages(self) -> tuple[list[str], list[str]]:
        """``(packages to install, names without a known package)``."""
        if self.distro is None:
            return [], [p.requirement.name for p in self.problems]
        return source.packages(self.distro, self.problems)


def missing_dependencies(problems: list[source.Problem]) -> MissingDependencies:
    """MissingDependencies for this system; with apt, also what its package
    sources cannot provide (asks ``apt-cache``, so run it in a thread)."""
    distro = source.detect_distro()
    unavailable: list[source.Unavailable] = []
    if distro is not None and distro.manager == "apt":
        distro, unavailable = source.apt_resolve(distro, problems)
    return MissingDependencies(problems, distro, unavailable)


def prepare_build(ref: Ref, sha: str, meta: Meta, config_path: Path, backend: str = "nix",
                  progress: Callable[[str], None] | None = None, stop: source.Stopper | None = None) -> Build:
    """``new_build`` with a copy of the configuration at ``config_path``: all
    that comes before ``nix build`` or ``build.sh`` (it may take a moment: run
    it in a thread). A source build fetches its commit first and checks the
    build dependencies; when some are missing it raises MissingDependencies
    before anything is compiled. ``progress`` gets a line for people at each
    step, ``stop`` ends it (source.Stopped). On failure nothing of the build is left behind."""
    from .config import Config  # tomlkit only; keeps this module light to import

    say = progress or (lambda _text: None)
    stop = stop or source.Stopper()
    build = new_build(ref, sha, meta, backend, preparing=True)
    try:
        if backend == "source":
            # git fetches the source: without it there is nothing to read the other dependencies from
            if missing := [p for p in source.check(source.TOOLS) if p.requirement.name == "git"]:
                raise missing_dependencies(missing)
            say(_("Fetching the source of {build}").format(build=build.label()))
            prepare_source(build, stop)
            say(_("Checking the build dependencies"))
            problems = source.check([*source.TOOLS, *source.meson_requirements(build.source_dir)])
            if problems:
                raise missing_dependencies(problems)
        say(_("Copying your configuration for {build}").format(build=build.label()))
        copy_config(build, Config(config_path))
        stop.check()
    except BaseException:
        _PREPARING.discard(build.path)
        _remove_tree(build.path)
        raise
    return build  # counts as being prepared until BuildProcess.start


def source_repo() -> Path:
    """The clone (without file contents) all source builds fetch their commit into."""
    return builds_dir() / "src"


def prepare_source(build: Build, stop: source.Stopper | None = None) -> None:
    """Unpack the build's commit into ``source/`` and write ``build.sh``.
    Raises TestDriveError, or source.Stopped after ``stop``."""
    with build.log_path.open("ab") as log:
        try:
            source.fetch_tree(source_repo(), build.sha, build.source_dir, log,
                              pr=build.ref if build.kind == "pr" else "", stop=stop)
        except source.Stopped:
            raise
        except source.SourceError as exc:  # the build directory goes: show the end of its log here
            tail = build.log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-15:]
            raise TestDriveError("\n\n".join([str(exc), "\n".join(tail)]).strip()) from exc
    text = source.build_script(build_dir=build.path, prefix=build.prefix, build_id=build.id, sha=build.sha,
                               tests_option=source.has_option(build.source_dir, "tests"))
    if not _write_file(build.build_script, text, 0o755):
        raise TestDriveError(_("Cannot write {path}.").format(path=build.build_script))


def copy_config(build: Build, cfg) -> Path:
    """Copy the whole configuration (``cfg``: config.Config, as saved) into the
    build's ``config/``; the real files are only read. Never the builds
    themselves (the data directory may lie in the config directory). Raises
    TestDriveError when the config directory holds far more than a
    configuration, removing the partial copy. Returns the copied main file."""
    from .config import CopyTooLarge

    if build.config_dir.exists():
        _remove_tree(build.config_dir)
    try:
        main = cfg.copy_to(build.config_dir, exclude=(builds_dir(), build.path))
    except CopyTooLarge as exc:
        if build.config_dir.exists() or build.config_dir.is_symlink():
            _remove_tree(build.config_dir)
        raise TestDriveError(str(exc)) from exc
    if main != build.config:  # the main file has another name (`umbrielmod -c other.toml`)
        build.config.write_text(main.read_text(encoding="utf-8"), encoding="utf-8")
        main.unlink()
    return build.config


def check_config(build: Build) -> umbriel.Validation:
    """`umbriel config validate`, with the build's own binary, of exactly what its
    test session starts with: the session file over the config copy."""
    if not os.access(build.binary, os.X_OK):
        return umbriel.Validation([umbriel.Diagnostic("error", _("{build} is not built.").format(
            build=build.label()))], failed=True)
    if not write_session_config(build):
        return umbriel.Validation([umbriel.Diagnostic("error", _("Cannot write {path}.").format(
            path=build.session_config))], failed=True)
    return umbriel.check(str(build.session_config), program=str(build.binary))


def remove_build(build: Build) -> None:
    """Delete the build's directory: the out-link (its garbage-collector root),
    the config copy, the start script, the log. The store path is freed by the
    next garbage collection. Refuses while it is being built or edited for."""
    if build.running():
        raise TestDriveError(_("{build} is being built – cancel the build first.").format(build=build.label()))
    if umbriel.using_build() and os.path.realpath(umbriel.binary()) == os.path.realpath(build.binary):
        if umbriel.in_test_session():
            raise TestDriveError(_("This test session runs {build}; remove it from your normal session.")
                                 .format(build=build.label()))
        raise TestDriveError(_("UmbrielMod is editing for {build} – switch back to the system Umbriel first.")
                             .format(build=build.label()))
    if has_session_entry(build):  # first: a login-screen entry must not outlive its build
        remove_session_entry(build)
    unlink_home(build)
    _remove_tree(build.path)


# --------------------------------------------------------------------------- links in the home directory


HOME_LINK_PREFIX = "umbriel-"
_HOME_LINK_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def home_link_name(build: Build) -> str:
    """``umbriel-pr-753.sh``, ``umbriel-<branch>.sh`` (only letters, digits,
    ``.``, ``_`` and ``-``; anything else becomes ``-``) or ``umbriel-<sha7>.sh``."""
    if build.kind == "pr":
        return f"{HOME_LINK_PREFIX}pr-{build.ref}.sh"
    if build.kind == "branch":
        name = _HOME_LINK_UNSAFE.sub("-", build.ref).strip("-.")[:60] or "branch"
        return f"{HOME_LINK_PREFIX}{name}.sh"
    return f"{HOME_LINK_PREFIX}{build.sha[:7]}.sh"


def own_link_target(path: Path) -> Path | None:
    """The start script a link UmbrielMod made points to (``<builds>/<id>/start``),
    None for anything else: a file, a directory, a link elsewhere, no link."""
    try:
        if not path.is_symlink():
            return None
        target = Path(os.readlink(path))
    except OSError:
        return None
    if (target.is_absolute() and target.name == "start" and target.parent.parent == builds_dir()
            and _BUILD_DIR_NAME.fullmatch(target.parent.name)):
        return target
    return None


_BUILD_DIR_NAME = re.compile(r"(pr-\d+|branch-[A-Za-z0-9._-]+|commit)-[0-9a-f]{7}")


def link_home(build: Build) -> Path | None:
    """Link the build's start script into the home directory (after a
    successful build). A link of another build with the same name (an older
    build of that pull request) is moved over; anything else there is never
    touched: None, and the page shows the long path."""
    path, target = build.home_link, build.start_script
    current = own_link_target(path)
    if current == target:
        return path
    try:
        if current is not None:  # UmbrielMod's own link of another build: replaced in one step
            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.unlink(missing_ok=True)
            os.symlink(target, tmp)
            os.replace(tmp, path)
        elif os.path.lexists(path):
            return None
        else:
            os.symlink(target, path)  # fails if something appeared meanwhile: never overwritten
    except OSError:
        return None
    return path


def unlink_home(build: Build) -> None:
    """Remove the build's link from the home directory, only when it points to
    this build's start script."""
    path = build.home_link
    if own_link_target(path) == build.start_script:
        try:
            path.unlink()
        except OSError:
            pass


def prune_home_links() -> list[Path]:
    """At start: remove links UmbrielMod made whose build is gone (removed by
    hand). Nothing else in the home directory is touched."""
    removed = []
    try:
        found = sorted(Path.home().glob(f"{HOME_LINK_PREFIX}*.sh"))
    except OSError:
        return removed
    for path in found:
        target = own_link_target(path)
        if target is not None and not target.parent.is_dir():
            try:
                path.unlink()
            except OSError:
                continue
            removed.append(path)
    return removed


# --------------------------------------------------------------------------- test session


@dataclass(frozen=True)
class Launch:
    """How to start this very UmbrielMod again: the command, and the files it
    needs (a store path can be collected, a checkout moved)."""
    argv: tuple[str, ...]
    needs: tuple[str, ...]

    def command(self) -> str:
        return shlex.join(self.argv)


def umbrielmod_launch() -> Launch:
    """The command that starts the UmbrielMod running now, by absolute paths:

    1. ``$UMBRIELMOD_EXE``, set by its launcher (the Nix wrapper, install.sh);
    2. ``$UMBRIELMOD_LAUNCHER`` (install.sh before ``UMBRIELMOD_EXE``) or the
       program it was started as, when that is an ``umbrielmod`` (pip, uv, AUR);
    3. started with ``python -m umbrielmod`` (a source checkout): this Python
       with this package;
    4. ``umbrielmod`` on ``PATH``;
    5. this Python with this package.

    Never one in a build's ``bin`` (it runs the one that wrote its script)."""
    own = sys.argv[0] if sys.argv and os.path.basename(sys.argv[0]) == "umbrielmod" else None
    for candidate in (os.environ.get(EXE_ENV), os.environ.get("UMBRIELMOD_LAUNCHER"), own):
        if exe := _usable_program(candidate):
            return Launch((exe,), (exe,))
    module = _module_launch()
    if sys.argv and os.path.realpath(sys.argv[0]) == module.needs[1]:
        return module
    path = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not _in_builds(d))
    if exe := _usable_program(shutil.which("umbrielmod", path=path)):
        return Launch((exe,), (exe,))
    return module


def umbrielmod_command() -> str:
    """The shell command of ``umbrielmod_launch()``."""
    return umbrielmod_launch().command()


def _module_launch() -> Launch:
    root = Path(__file__).resolve().parent.parent
    return Launch(("env", f"PYTHONPATH={root}", sys.executable, "-m", "umbrielmod"),
                  (sys.executable, str(root / "umbrielmod" / "__main__.py")))


def _usable_program(path: str | None) -> str | None:
    """``path`` made absolute, if it is an executable file outside the builds."""
    if not path:
        return None
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path) or not os.access(path, os.X_OK) or _in_builds(path):
        return None
    return path


def _in_builds(path: str) -> bool:
    """``path`` lies in a build directory (its ``bin/umbrielmod`` runs another
    UmbrielMod; taking it would make the next one run itself)."""
    real = os.path.realpath(path)
    dirs = [builds_dir()]
    if value := os.environ.get(SESSION_ENV):  # the session's builds may live under another XDG_DATA_HOME
        dirs.append(Path(value).parent)
    return any(os.path.commonpath([real, os.path.realpath(d)]) == os.path.realpath(d) for d in dirs if d.is_absolute())


def own_window(app_id: str, pid: int) -> dict | None:
    """This process's window in the compositor (by app ID and process ID; the
    newest if there are several), None while it is not mapped yet."""
    mine = [w for w in umbriel.windows() if w.get("app_id") == app_id and w.get("id")]
    pick = [w for w in mine if w.get("pid") == pid] or [w for w in mine if "pid" not in w]
    return pick[-1] if pick else None


def _has_focus(window: dict) -> bool:
    focused = umbriel.focused_window()
    return focused is not None and focused.get("id") == window.get("id")


def focus_after_autostart(app_id: str, pid: int, *, sleep: Callable[[float], None] = time.sleep,
                          clock: Callable[[], float] = time.monotonic) -> bool:
    """Make the window of UmbrielMod, started by its test session, the focused
    one: wait until the compositor has mapped it, focus it with
    ``msg window-focus <id>`` (which also switches to its workspace), and look
    once more a little later, in case an autostart program took the focus. Never
    more than that: whatever the user focuses afterwards stays. Blocks; run it
    in a thread. True if the window has the focus in the end."""
    deadline = clock() + FOCUS_WAIT
    while (window := own_window(app_id, pid)) is None:
        if clock() >= deadline:
            return False
        sleep(FOCUS_POLL)
    if not _has_focus(window):
        umbriel.msg("window-focus", str(window["id"]))
    sleep(FOCUS_FOLLOW_UP)
    if (window := own_window(app_id, pid)) is None:  # closed meanwhile
        return False
    if _has_focus(window):
        return True
    umbriel.msg("window-focus", str(window["id"]))  # the one follow-up
    return _has_focus(window)


def autostart_keys(schema) -> list[str]:
    """Config keys holding commands started with the session: string arrays
    named ``autostart`` (``general.autostart``)."""
    return sorted(p for p, opt in schema.options.items()
                  if p.rsplit(".", 1)[-1] == "autostart" and opt.type == "string_array"
                  and "<" not in p and "[]" not in p)


def autostart_entries(build: Build) -> list[tuple[str, str]]:
    """``(key, command)`` of every autostart entry in the config copy, as Umbriel
    merges it (includes first, the main file last)."""
    from .config import Config  # tomlkit only; keeps this module light to import

    if not build.config.is_file():
        return []
    cfg = Config(build.config)
    out = []
    for key in build.autostart_keys:
        value = cfg.effective(tuple(key.split(".")))
        if isinstance(value, list):
            out += [(key, v) for v in value if isinstance(v, str)]
    return out


def autostart_label(command: str) -> tuple[str, str]:
    """``(program, arguments)`` to show for an autostart command: the program's
    name without its directory (a Nix store path says nothing), leading
    ``env``/``VAR=value`` skipped."""
    try:
        words, join = shlex.split(command), shlex.join
    except ValueError:  # unbalanced quotes: as written
        words, join = command.split(), " ".join
    i = 0
    while i < len(words) and (words[i] == "env" or ("=" in words[i] and not words[i].startswith("-"))):
        i += 1
    if i >= len(words):
        return command, ""
    return os.path.basename(words[i]) or words[i], join(words[i + 1:])


def set_autostart(build: Build, commands: list[str]) -> None:
    """Start ``commands`` (of the copy's autostart entries) in the test session,
    no others. The copy keeps its full list, so an entry switched off can be
    switched on again."""
    build.autostart = list(dict.fromkeys(commands))
    build.save()
    write_session_config(build)


def set_autostart_keys(build: Build, keys: list[str]) -> None:
    """Remember which keys hold autostart commands (from the schema of the
    Umbriel UmbrielMod runs with)."""
    if keys and list(keys) != build.autostart_keys:
        build.autostart_keys = list(keys)
        build.save()
        write_session_config(build)


def session_config_text(build: Build) -> str:
    """The session file: the config copy as include (the including file wins,
    and a string array replaces what the include sets) with only the chosen
    autostart entries."""
    doc = tomlkit.document()
    doc.add(tomlkit.comment(f"Written by UmbrielMod for the test session of {build.id}: the configuration copy"))
    doc.add(tomlkit.comment("with only the autostart entries chosen for the session. Edit config.toml instead."))
    doc.add(tomlkit.nl())
    include = tomlkit.table()
    include["files"] = [build.config.name]
    doc["include"] = include
    chosen = set(build.autostart)
    for key in build.autostart_keys:
        *parents, last = key.split(".")
        table = doc
        for name in parents:
            if name not in table:
                table[name] = tomlkit.table()
            table = table[name]
        started = []
        cfg_value = _effective_list(build, key)
        for command in cfg_value:
            if command in chosen:
                started.append(command)
        table[last] = started
    return tomlkit.dumps(doc)


def _effective_list(build: Build, key: str) -> list[str]:
    return [c for k, c in autostart_entries(build) if k == key]


def write_session_config(build: Build) -> bool:
    """Write the session file (when the config copy exists). False when it
    cannot be written."""
    if not build.config_dir.is_dir():
        return False
    text = session_config_text(build)
    try:
        if build.session_config.read_text(encoding="utf-8") == text:
            return True
    except (OSError, UnicodeDecodeError):
        pass
    return _write_file(build.session_config, text, 0o644)


def _write_if_changed(path: Path, text: str, mode: int = 0o755) -> bool:
    """Write ``path`` unless it already holds ``text`` with ``mode``'s execute bit."""
    try:
        if path.read_text(encoding="utf-8") == text and (not mode & 0o111 or os.access(path, os.X_OK)):
            return True
    except (OSError, UnicodeDecodeError):
        pass
    return _write_file(path, text, mode)


def _write_file(path: Path, text: str, mode: int) -> bool:
    """Write ``path`` atomically (a link there is replaced, never followed)."""
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.unlink(missing_ok=True)
        tmp.write_text(text, encoding="utf-8")
        tmp.chmod(mode)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def session_build() -> Build | None:
    """The build whose test session this process runs in ($UMBRIELMOD_TEST_BUILD,
    set by its start script), None outside one. Raises TestDriveError when the
    variable names no build that can be edited for: UmbrielMod must then not
    fall back to the real configuration, which the running build does not use."""
    # started in the session but without the variable (by a program that dropped
    # it): the compositor this process talks to says whether it is a test build
    value = os.environ.get(SESSION_ENV) or umbriel.compositor_env(SESSION_ENV)
    if not value:
        return None
    path = Path(value)
    build = load_build(path) if path.is_absolute() and not path.is_symlink() else None
    if build is None:
        raise TestDriveError(_("This test session's build cannot be read: {path}").format(path=value))
    if build.status != "ok" or not os.access(build.binary, os.X_OK) or not build.config.is_file():
        raise TestDriveError(_("{build} is not built or its configuration copy is missing: {path}").format(
            build=build.label(), path=value))
    return build


def _remove_tree(path: Path) -> None:
    """Remove a build directory; links (the out-link) are removed, never followed."""
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    if not path.exists():
        return
    for directory, dirs, _names in os.walk(path):
        for d in dirs:  # copies of read-only directories
            p = os.path.join(directory, d)
            if not os.path.islink(p):
                os.chmod(p, 0o700)
    shutil.rmtree(path)


# --------------------------------------------------------------------------- the build process


def build_command(build: Build, nix: str = "nix") -> list[str]:
    if build.backend == "source":
        return ["sh", str(build.build_script)]
    # the nixConfig of an untrusted upstream commit must not add substituters or
    # keys, also where the user set accept-flake-config = true
    return [nix, "--extra-experimental-features", "nix-command flakes", "build",
            "--option", "accept-flake-config", "false", f"{FLAKE}/{build.sha}",
            "--out-link", str(build.result), "--print-build-logs"]


class BuildProcess:
    """`nix build` of one build in the background, its output in ``build.log``.

    It runs in a process group of its own: cancelling interrupts the whole
    group (nix, and the daemon's build of it for this client, stops; partial
    store paths are garbage), and nothing keeps running. It also keeps running
    when UmbrielMod is closed; ``Build.running()`` finds it again."""

    def __init__(self, build: Build, *, nix: str = "nix"):
        self.build = build
        self.nix = nix
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def start(self) -> None:
        try:
            self._start()
        finally:
            _PREPARING.discard(self.build.path)

    def _start(self) -> None:
        b = self.build
        b.path.mkdir(parents=True, exist_ok=True)
        with b.log_path.open("ab") as log:
            log.write(f"$ {shlex.join(build_command(b, self.nix))}\n".encode())
            log.flush()
            try:
                self.proc = subprocess.Popen(build_command(b, self.nix), stdin=subprocess.DEVNULL, stdout=log,
                                             stderr=subprocess.STDOUT, cwd=b.path, start_new_session=True,
                                             env=dict(os.environ, TERM="dumb"))
            except OSError as exc:
                log.write(f"{exc}\n".encode())
                b._finish(1)
                if b.backend == "source":
                    raise TestDriveError(_("Could not start the build: {error}").format(error=exc)) from exc
                raise TestDriveError(_("Could not start nix: {error}").format(error=exc)) from exc
        b.status, b.pid, b.preparing = "building", self.proc.pid, 0
        b.save()

    def poll(self) -> str | None:
        """The final status once the build is over, else None."""
        if self.proc is None:
            return self.build.status if self.build.status != "building" else None
        code = self.proc.poll()
        if code is None:
            return None
        if self.build.status == "building":
            self.build._finish(code, cancelled=self.cancelled)
        return self.build.status

    def wait(self, timeout: float | None = None) -> str | None:
        if self.proc is not None:
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                return None
        return self.poll()

    def cancel(self, grace: float = 10.0) -> None:
        """Interrupt the build (SIGINT to its process group, as Ctrl+C does), and
        kill the group when it has not stopped after ``grace`` seconds."""
        if self.build.is_preparing():
            return  # nothing runs yet that could be interrupted
        if self.proc is None and not self.build.running():  # over already, the page just had not noticed
            self.build.refresh()
            return
        self.cancelled = True
        if self.proc is not None:
            cancel_pid(self.proc.pid, grace, proc=self.proc)
        else:  # started by an earlier UmbrielMod
            cancel_pid(self.build.pid, grace)
        with self.build.log_path.open("ab") as log:
            log.write(("\n" + _("Cancelled.") + "\n").encode())
        if self.proc is not None:
            self.poll()
        elif self.build.status == "building":
            self.build._finish(0 if self.build.built() else 1, cancelled=True)


def cancel_pid(pid: int, grace: float = 10.0, *, proc: subprocess.Popen | None = None) -> None:
    """SIGINT to the process group ``pid`` leads, SIGKILL after ``grace`` seconds."""
    if pid <= 0:
        return

    def alive() -> bool:
        if proc is not None:
            return proc.poll() is None
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    for sig, wait in ((signal.SIGINT, grace), (signal.SIGKILL, 5.0)):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        deadline = time.monotonic() + wait
        while alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not alive():
            return


def attach(build: Build, *, nix: str = "nix") -> BuildProcess:
    """A BuildProcess for a build started by an earlier UmbrielMod (only cancel and status)."""
    return BuildProcess(build, nix=nix)


def nix_available() -> bool:
    return shutil.which("nix") is not None


def is_nixos() -> bool:
    return os.path.exists("/etc/NIXOS")


def source_distro() -> source.Distro | None:
    """The distribution source builds are supported on, None elsewhere (and on
    NixOS, which builds with Nix)."""
    return None if is_nixos() else source.detect_distro()


def backends() -> list[str]:
    """How builds can be made here: Nix where it is installed, from source on a
    supported distribution; both, one or none."""
    found = ["nix"] if nix_available() else []
    if source_distro() is not None:
        found.append("source")
    return found


# --------------------------------------------------------------------------- login-screen entries


def session_entries_supported() -> bool:
    """Outside NixOS (whose session list comes from the system configuration)."""
    return not is_nixos()


def user_name(uid: int | None = None) -> str:
    """The login name of ``uid`` (this user by default); the number when the
    system does not know it."""
    uid = os.getuid() if uid is None else uid
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def session_entry_name(build: Build) -> str:
    """What the login screen lists: ``Umbriel (test: PR #753 1a2b3c4, alex)``;
    the user's name, since every user's entries appear on the shared login screen."""
    if build.kind == "pr":
        what = f"PR #{build.ref} {build.sha[:7]}"
    elif build.kind == "branch":
        what = f"{build.ref} {build.sha[:7]}"
    else:
        what = build.sha[:7]
    return _("Umbriel (test: {build}, {user})").format(build=what, user=user_name())


def session_entry_text(build: Build) -> str:
    return source.entry_text(
        name=session_entry_name(build), start_script=build.start_script, build_dir=build.path,
        comment=_("Umbriel Test Drive build {id} (commit {sha}), written by UmbrielMod").format(
            id=build.id, sha=build.sha))


def has_session_entry(build: Build) -> bool:
    path = source.entry_path(build.id)
    return path.is_file() and source.entry_build(path) == str(build.path)


def add_session_entry(build: Build, *, run=None) -> Path:
    """Add the build to the login screen (``umbriel-test-<uid>-<id>.desktop``, written
    as root with pkexec). It runs the build's start script. Raises
    TestDriveError (also when the password prompt was dismissed)."""
    if build.status != "ok" or not (build.start_script.is_file() or build.write_start_script()):
        raise TestDriveError(_("{build} is not built.").format(build=build.label()))
    path = source.entry_path(build.id)
    try:
        source.write_entry(path, session_entry_text(build), build.path / ".session-entry.desktop", run=run)
    except (source.SourceError, OSError) as exc:
        raise TestDriveError(str(exc)) from exc
    build.session_entry = str(path)
    build.save()
    return path


def remove_session_entry(build: Build, *, run=None) -> None:
    """Take the build off the login screen. Raises TestDriveError."""
    path = source.entry_path(build.id)
    try:
        if has_session_entry(build):
            source.remove_entries([path], run=run)
    except (source.SourceError, OSError) as exc:
        raise TestDriveError(str(exc)) from exc
    if build.session_entry:
        build.session_entry = ""
        if (build.path / "build.json").is_file():
            build.save()


def orphaned_entries() -> list[Path]:
    """Login-screen entries UmbrielMod wrote for builds of this user that are
    gone (removed by hand, or the data directory was cleared). Entries of other
    users' builds are left alone."""
    out = []
    root = os.path.realpath(builds_dir())
    for path in source.listed_entries():
        build_dir = source.entry_build(path)
        if not os.path.isabs(build_dir) or os.path.commonpath([os.path.realpath(build_dir), root]) != root:
            continue
        build = load_build(Path(build_dir))
        if build is None or build.status != "ok" or source.entry_path(build.id) != path:
            out.append(path)
    return out


def remove_orphaned_entries(entries: list[Path], *, run=None) -> None:
    """Remove these orphaned entries (one password prompt). Raises TestDriveError."""
    try:
        source.remove_entries(entries, run=run)
    except (source.SourceError, OSError) as exc:
        raise TestDriveError(str(exc)) from exc


# --------------------------------------------------------------------------- news


@dataclass
class News:
    """What changed upstream since a build (empty when nothing or offline)."""

    new_head: str = ""  # the pull request or branch has commits after the build
    state: str = ""  # current pull request state, when it differs ("merged", "closed")
    base: str = ""  # the branch a pull request was merged into

    def __bool__(self) -> bool:
        return bool(self.new_head or self.state)

    def message(self, build: Build) -> str:
        parts = []
        if self.new_head:
            parts.append(_("The pull request has new commits (now {sha}).").format(sha=self.new_head[:7])
                         if build.kind == "pr" else
                         _("The branch has new commits (now {sha}).").format(sha=self.new_head[:7]))
        if self.state == "merged":
            parts.append(_("The pull request was merged into {branch}; its changes are in {branch} now.").format(
                branch=self.base) if self.base else _("The pull request was merged."))
        elif self.state == "closed":
            parts.append(_("The pull request was closed without merging."))
        return " ".join(parts)


def news(build: Build, *, ls: LsRemote = ls_remote, fetch: Fetch = fetch_json) -> News:
    """Ask upstream whether the pull request or branch of ``build`` moved on or was merged."""
    found = News()
    if build.kind == "commit":
        return found
    try:
        sha = resolve(build.ref_obj, ls=ls, fetch=fetch)
    except TestDriveError:
        sha = ""
    if sha and sha != build.sha:
        found.new_head = sha
    if build.kind == "pr":
        data = fetch(f"{API_URL}/pulls/{build.ref}")
        if isinstance(data, dict):
            state = pr_state(data)
            if state in ("merged", "closed") and state != build.state:
                found.state = state
                base = data.get("base")
                found.base = _text(base.get("ref")) if isinstance(base, dict) and state == "merged" else ""
    return found


def older_builds(build: Build) -> list[Build]:
    """The other builds of the same pull request or branch (not running), to
    offer removing once ``build`` is built."""
    if build.kind == "commit":
        return []
    return [b for b in list_builds() if b.id != build.id and b.kind == build.kind and b.ref == build.ref
            and not b.running()]


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
