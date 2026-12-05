"""Self-update for installations made by install.sh.

The launcher written by the installer exports ``UMBRIELMOD_MANAGED=1`` plus the
update channel and its own path. Only then does UmbrielMod look for updates
with one ``git ls-remote`` against the install's origin:

* ``release`` channel (default): the newest ``vX.Y.Z`` tag is compared with
  the installed version;
* ``branch`` channel (``install.sh --branch main``): the branch head is
  compared with the installed commit.

A check only reports what it found; nothing is installed without the user
clicking "Install". ``apply()`` then fetches the release tag, verifies its SSH
signature against ``data/allowed_signers`` of the *installed* version (the
trust anchor, never the file from the new tag) and only then runs the new
version's ``install.sh --install --skip-deps``. Development builds from the
branch channel are not signed; they are only installed on an explicit request
(``allow_unsigned``) after a warning. The running app keeps working (all
modules are already imported); a restart picks up the new version.
"""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .i18n import _

ROOT = Path(__file__).resolve().parent.parent
_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
RELEASE_TAG = re.compile(r"v\d+(\.\d+)*")
SIGNERS = Path("data") / "allowed_signers"  # release signing keys, relative to the install


@dataclass
class UpdateInfo:
    channel: str  # "release" or "branch"
    ref: str  # tag (vX.Y.Z) or branch name to install
    local: str  # installed version or commit
    remote: str  # newest version or commit

    @property
    def available(self) -> bool:
        if not self.remote:
            return False
        if self.channel == "release":
            return parse_version(self.remote) > parse_version(self.local)
        return self.remote != self.local

    @property
    def branch(self) -> str:  # backwards compatible name
        return self.ref


def parse_version(text: str) -> tuple[int, ...]:
    parts = []
    for p in text.lstrip("v").split("."):
        m = re.match(r"\d+", p)
        parts.append(int(m.group()) if m else 0)
    return tuple(parts)


def channel() -> str:
    """Launchers from before releases existed set only a branch (always main by
    default); they move to the release channel."""
    value = os.environ.get("UMBRIELMOD_CHANNEL", "")
    return value if value in ("release", "branch") else "release"


def is_managed(root: Path = ROOT) -> bool:
    return os.environ.get("UMBRIELMOD_MANAGED") == "1" and (root / ".git").exists()


def _git(root: Path, *args: str, timeout: float = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=_ENV, timeout=timeout)


def branch(root: Path = ROOT) -> str:
    env_branch = os.environ.get("UMBRIELMOD_BRANCH", "")
    if env_branch:
        return env_branch
    out = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    return out if out and out != "HEAD" else "main"


def latest_release(root: Path = ROOT, timeout: float = 10) -> str | None:
    """Newest ``X.Y.Z`` from the origin's ``vX.Y.Z`` tags ("" when none)."""
    proc = _git(root, "ls-remote", "--tags", "--refs", "origin", "v*", timeout=timeout)
    if proc.returncode != 0:
        return None
    versions = []
    for line in proc.stdout.splitlines():
        tag = line.rsplit("refs/tags/", 1)[-1]
        if RELEASE_TAG.fullmatch(tag):  # same rule as install.sh: no pre-releases
            versions.append(tag[1:])
    return max(versions, key=parse_version) if versions else ""


@contextmanager
def update_lock():
    """Yields False while another window or instance is updating."""
    path = paths.state_home() / "umbrielmod" / "update.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "w", encoding="utf-8")
    except OSError:
        yield True
        return
    with fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def check(root: Path = ROOT, timeout: float = 10) -> UpdateInfo | None:
    """One network call: is a newer release (or branch commit) available?
    Returns None when the check could not be done (offline, no git …)."""
    try:
        if channel() == "release":
            from . import __version__

            latest = latest_release(root, timeout)
            if latest is None:
                return None
            return UpdateInfo("release", f"v{latest}" if latest else "", __version__, latest)
        br = branch(root)
        local = _git(root, "rev-parse", "HEAD").stdout.strip()
        proc = _git(root, "ls-remote", "origin", f"refs/heads/{br}", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not local:
        return None
    remote = proc.stdout.split()[0] if proc.stdout.strip() else ""
    return UpdateInfo("branch", br, local, remote)


class VerificationError(Exception):
    """A release tag without a valid signature from a trusted key."""


def verify_tag(root: Path, tag: str, signers: Path) -> str:
    """Check that the local tag ``tag`` is an annotated tag named ``tag``,
    points to a commit and carries a valid SSH signature by a key listed in
    ``signers``. Returns git's verification output; raises VerificationError."""
    proc = _git(root, "-c", f"gpg.ssh.allowedSignersFile={signers}", "-c", "gpg.minTrustLevel=fully",
                "verify-tag", f"refs/tags/{tag}")
    output = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0 or 'Good "git" signature for ' not in output:
        raise VerificationError(output or "verify-tag failed")
    # the tag name is part of the signed object: an old, validly signed tag
    # pushed under a newer name must not pass as that newer release
    header = _git(root, "cat-file", "tag", f"refs/tags/{tag}").stdout.split("\n\n", 1)[0].splitlines()
    if f"tag {tag}" not in header or "type commit" not in header:
        raise VerificationError(f"the signed tag object is not {tag}")
    return output


def apply(info: UpdateInfo, root: Path = ROOT, *, allow_unsigned: bool = False) -> tuple[bool, str]:
    """Fetch the new version and run its installer. Blocking; returns (ok, log).

    A release is installed only if its tag verifies against the signing keys
    of the installed version. The unsigned branch channel needs
    ``allow_unsigned=True`` (an explicit user decision after a warning)."""
    log: list[str] = []
    try:
        if info.channel == "release":
            if not RELEASE_TAG.fullmatch(info.ref):
                return False, _("Not a release tag: {tag}").format(tag=info.ref)
            # the trust anchor comes from the running installation, read
            # before anything of the new version is on disk
            try:
                anchor = (root / SIGNERS).read_bytes()
            except OSError:
                return False, _("This installation has no list of release signing keys ({file}), so updates "
                                "cannot be verified. Reinstall UmbrielMod with install.sh.").format(file=SIGNERS)
            # no --force: a tag that already exists locally is never replaced
            # silently; if the remote tag was changed the fetch fails
            fetch = _git(root, "fetch", "--depth", "1", "origin", "tag", info.ref, timeout=300)
            log.append(fetch.stdout + fetch.stderr)
            if fetch.returncode != 0:
                return False, "".join(log).strip()
            with tempfile.NamedTemporaryFile(prefix="umbrielmod-signers-") as signers:
                signers.write(anchor)
                signers.flush()
                try:
                    log.append(verify_tag(root, info.ref, Path(signers.name)) + "\n")
                except VerificationError as exc:
                    return False, _("The release {tag} is not signed by a trusted key. The update was not "
                                    "installed.").format(tag=info.ref) + "\n\n" + str(exc)
            script_ref = f"refs/tags/{info.ref}^{{commit}}"
        else:
            if not allow_unsigned:
                return False, _("Development builds are not signed and are only installed on request.")
            fetch = _git(root, "fetch", "--depth", "1", "origin", info.ref, timeout=300)
            log.append(fetch.stdout + fetch.stderr)
            if fetch.returncode != 0:
                return False, "".join(log).strip()
            script_ref = "FETCH_HEAD"
        script = _git(root, "show", f"{script_ref}:install.sh").stdout
        if not script.startswith("#!"):
            return False, _("install.sh not found in the new version")
        url = _git(root, "remote", "get-url", "origin").stdout.strip()
        with tempfile.NamedTemporaryFile("w", suffix=".sh", prefix="umbrielmod-install-", delete=False) as fh:
            fh.write(script)
            path = fh.name
        try:
            env = dict(_ENV, UMBRIELMOD_REPO=url, LC_ALL=os.environ.get("LC_ALL", ""))
            target = ["--version", info.ref] if info.channel == "release" else ["--branch", info.ref]
            proc = subprocess.run(
                ["bash", path, "--install", "--skip-deps", *target],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=900,
            )
        finally:
            os.unlink(path)
        log.append(proc.stdout + proc.stderr)
        return proc.returncode == 0, "".join(log).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.append(str(exc))
        return False, "".join(log).strip()


def summary(root: Path = ROOT) -> str:
    """The installed version: release tag if HEAD is one, else the commit."""
    try:
        tag = _git(root, "describe", "--tags", "--exact-match").stdout.strip()
        return tag or _git(root, "log", "-1", "--format=%h %s").stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def launcher() -> str | None:
    path = os.environ.get("UMBRIELMOD_LAUNCHER", "")
    return path if path and os.access(path, os.X_OK) else None


def restart(argv: list[str]) -> None:
    """Replace the running process with the (updated) launcher."""
    exe = launcher()
    if exe:
        os.execv(exe, [exe, *argv[1:]])
    import sys

    os.execv(sys.executable, [sys.executable, "-m", "umbrielmod", *argv[1:]])
