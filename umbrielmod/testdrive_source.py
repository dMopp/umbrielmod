"""Umbriel Test Drive, source builds: for distributions without Nix (Arch,
Fedora, openSUSE Tumbleweed and Slowroll, Debian 13 and newer, Ubuntu 26.04
and newer). No GTK in this module.

The upstream repository is cloned once, without file contents
(``git clone --bare --filter=blob:none``), into ``<builds>/src``. A build
fetches its commit there and unpacks exactly that tree with ``git archive``
into ``<build>/source`` (no ``.git``, nothing left over from another commit).
The build dependencies are read from that tree's ``meson.build`` files, not
hard-coded, and checked with ``pkg-config`` before anything is compiled;
missing ones are installed only when the user asks (``pkexec`` and the
distribution's package manager). ``<build>/build.sh`` then runs ``meson
setup``, ``compile`` and ``install`` into the build's private prefix
``<build>/prefix`` without root. The prefix is final from the start (Umbriel's
``PACKAGING.md``: never relocate after installing). After success the object
and source directories are removed.

A display-manager entry ``umbriel-test-<uid>-<id>.desktop`` in
``/usr/share/wayland-sessions`` (written with pkexec) runs the build's start
script, so the login screen starts it as a TTY would. Only these entries are
ever written or removed; the system's own ``umbriel.desktop`` and the default
session are never touched.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import tarfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .i18n import _

REPO_URL = "https://github.com/noctalia-dev/umbriel"
OS_RELEASE = (Path("/etc/os-release"), Path("/usr/lib/os-release"))
# where display managers look for Wayland sessions; a module setting so tests
# (and nothing else) can point it elsewhere
SESSIONS_DIR = Path("/usr/share/wayland-sessions")
ENTRY_PREFIX = "umbriel-test-"
ENTRY_KEY = "X-UmbrielMod-Build"  # the build directory an entry belongs to
BUILT_MARK = ".built"  # written by build.sh as its very last step
_ENTRY_NAME = re.compile(re.escape(ENTRY_PREFIX) + r"[A-Za-z0-9._-]+\.desktop")
_GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")


class SourceError(RuntimeError):
    """Fetching, checking or installing failed (message for people)."""


class Stopped(SourceError):
    """The user cancelled before there was a build."""


class Stopper:
    """Lets another thread end the preparation of a build, with the git command that runs."""

    def __init__(self) -> None:
        self.stopped = False
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def check(self) -> None:
        if self.stopped:
            raise Stopped(_("Build cancelled"))

    def popen(self, args: list[str], **kwargs) -> subprocess.Popen:
        """Start ``args`` in a process group of its own: git's helpers end with it."""
        with self._lock:
            self.check()
            self._proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, start_new_session=True, **kwargs)
            return self._proc

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            if self._proc is not None and self._proc.poll() is None:
                try:
                    os.killpg(self._proc.pid, signal.SIGTERM)  # git removes a clone it has not finished
                except ProcessLookupError:
                    pass


# --------------------------------------------------------------------------- distribution


@dataclass(frozen=True)
class Distro:
    id: str  # "arch", "fedora", "opensuse", "debian" or "ubuntu"
    name: str  # PRETTY_NAME, for people
    manager: str  # "pacman", "dnf", "zypper" or "apt"
    codename: str = ""  # VERSION_CODENAME (apt only: its backports suite)
    target: str = ""  # apt only: the release to install from (``apt-get -t``), see apt_resolve


def read_os_release(files: Iterable[Path] = OS_RELEASE) -> dict[str, str]:
    """``/etc/os-release`` as a dict ({} when there is none)."""
    for path in files:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out = {}
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            if not sep or not key.strip() or key.lstrip().startswith("#"):
                continue
            try:
                words = shlex.split(value)
            except ValueError:
                words = [value.strip("\"'")]
            out[key.strip()] = words[0] if words else ""
        return out
    return {}


def _release_at_least(version: str, minimum: tuple[int, ...]) -> bool:
    parts = re.findall(r"\d+", version)
    return bool(parts) and tuple(map(int, parts[:len(minimum)])) >= minimum


_CODENAME = re.compile(r"[a-z][a-z0-9]*")


def detect_distro(release: dict[str, str] | None = None) -> Distro | None:
    """The supported distribution this is, None for any other (NixOS builds
    with Nix). Debian from 13 (and testing/unstable, which have no
    ``VERSION_ID``) and Ubuntu from 26.04, as Umbriel's own installation guide
    lists them; older releases lack wlroots 0.20 and much else."""
    release = read_os_release() if release is None else release
    ident = release.get("ID", "").lower()
    like = release.get("ID_LIKE", "").lower().split()
    name = release.get("PRETTY_NAME") or release.get("NAME") or ident
    codename = release.get("VERSION_CODENAME", "").lower()
    codename = codename if _CODENAME.fullmatch(codename) else ""
    version = release.get("VERSION_ID", "")
    if ident == "debian" and (not version or _release_at_least(version, (13,))):
        return Distro("debian", name, "apt", codename)
    if ident == "ubuntu" and _release_at_least(version, (26, 4)):
        return Distro("ubuntu", name, "apt", codename)
    if ident == "arch" or "arch" in like:
        return Distro("arch", name, "pacman")
    if ident == "fedora" or ("fedora" in like and "rhel" not in like):  # RHEL clones lack wlroots 0.20
        return Distro("fedora", name, "dnf")
    if ident in ("opensuse-tumbleweed", "opensuse-slowroll") or (
            {"opensuse-tumbleweed", "opensuse-slowroll"} & set(like)):
        return Distro("opensuse", name, "zypper")
    return None


SUPPORTED = "Arch Linux, Fedora, openSUSE Tumbleweed, openSUSE Slowroll, Debian 13 or newer, Ubuntu 26.04 or newer"
# where Umbriel says how to get its dependencies on Debian and Ubuntu
INSTALL_GUIDE = "https://docs.noctalia.dev/umbriel/installation/"


# --------------------------------------------------------------------------- requirements from meson.build


@dataclass(frozen=True)
class Requirement:
    names: tuple[str, ...]  # a pkg-config module, or a program and its alternatives
    kind: str  # "module", "program", or "invalid" (a name that is no package or program name)
    versions: tuple[str, ...] = ()  # meson constraints such as ">=1.29"

    @property
    def name(self) -> str:
        return self.names[0]

    def text(self) -> str:
        return f"{self.name} ({', '.join(self.versions)})" if self.versions else self.name


# what a pkg-config module or program may be called: meson.build is foreign
# code, and these names end up in a package manager's command line
_VALID_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")


def valid_name(name: str) -> bool:
    """``name`` may be a module or program name (no option such as ``-x``, no
    pattern such as ``*``, no blank, no shell character)."""
    return _VALID_NAME.fullmatch(name) is not None


# always needed, whatever meson.build says: the tools around it
TOOLS = (
    Requirement(("git",), "program"),
    Requirement(("pkg-config", "pkgconf"), "program"),
    Requirement(("ninja", "ninja-build", "samu"), "program"),
    Requirement(("cc", "gcc", "clang"), "program"),
    Requirement(("c++", "g++", "clang++"), "program"),
    # not for building: the start script runs the session in a D-Bus session of its own
    Requirement(("dbus-run-session",), "program"),
)


# dependencies meson finds without pkg-config (compiler checks, config tools)
SPECIAL_DEPENDENCIES = frozenset({
    "threads", "dl", "intl", "iconv", "openmp", "blocks", "appleframeworks", "boost", "gtest", "gmock",
    "python3", "llvm", "curses", "cuda", "mpi", "hdf5", "netcdf", "coarray", "jni", "atomic", "",
})


def _strip_comments(text: str) -> str:
    """``text`` without ``#`` comments (a ``#`` inside a string stays)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        if text.startswith("'''", i):
            end = text.find("'''", i + 3)
            end = n if end < 0 else end + 3
            out.append(text[i:end])
            i = end
        elif text[i] == "'":
            j = i + 1
            while j < n and text[j] not in "'\n":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text[i] == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _call_args(text: str, start: int) -> str:
    """The text between the ``(`` at ``start`` and its closing parenthesis."""
    depth, i, n = 0, start, len(text)
    while i < n:
        if text.startswith("'''", i):
            end = text.find("'''", i + 3)
            i = n if end < 0 else end + 3
            continue
        c = text[i]
        if c == "'":
            i += 1
            while i < n and text[i] != "'":
                i += 2 if text[i] == "\\" else 1
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return text[start + 1:]


_STRING = r"'((?:[^'\\]|\\.)*)'"


def _split_top(args: str) -> list[str]:
    """Split call arguments at top-level commas."""
    parts, depth, cur, i = [], 0, [], 0
    while i < len(args):
        c = args[i]
        if c == "'":
            m = re.match(_STRING, args[i:])
            if m:
                cur.append(m.group(0))
                i += len(m.group(0))
                continue
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


def _strings(value: str) -> tuple[str, ...]:
    """The string literals of a value (``'x'`` or ``['a', 'b']``)."""
    return tuple(m.group(1) for m in re.finditer(_STRING, value))


def _parse_call(args: str) -> tuple[tuple[str | None, ...], dict[str, str]]:
    """Positional arguments (a string literal, else None: a variable or
    expression, not knowable here) and keyword arguments (raw text) of a call."""
    positional: list[str | None] = []
    keywords = {}
    for part in _split_top(args):
        m = re.match(r"([A-Za-z_]\w*)\s*:\s*(.*)\Z", part, re.S)
        if m:
            keywords[m.group(1)] = m.group(2).strip()
        else:
            lit = re.fullmatch(_STRING, part)
            positional.append(lit.group(1) if lit else None)
    return tuple(positional), keywords


def _optional(keywords: dict[str, str]) -> bool:
    """``required:`` anything but true (false, a feature option, a variable)."""
    return "required" in keywords and keywords["required"] != "true"


def _skipped(conditions: list[str]) -> bool:
    """Inside an ``if`` that only holds for tests or profiling."""
    return any(re.search(r"test|tracy|sanitize", c) for c in conditions)


def _blocks(text: str) -> list[tuple[int, list[str]]]:
    """``(line start offset, enclosing if-conditions)`` for every line."""
    out, stack, offset = [], [], 0
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if m := re.match(r"if\s+(.*)", s):
            out.append((offset, list(stack)))
            stack.append(m.group(1))
        elif m := re.match(r"elif\s+(.*)", s):
            if stack:
                stack[-1] += " " + m.group(1)
            out.append((offset, list(stack)))
        elif re.match(r"endif\b", s):
            if stack:
                stack.pop()
            out.append((offset, list(stack)))
        else:
            out.append((offset, list(stack)))
        offset += len(line)
    return out


def _conditions_at(blocks: list[tuple[int, list[str]]], pos: int) -> list[str]:
    found: list[str] = []
    for start, conds in blocks:
        if start > pos:
            break
        found = conds
    return found


def meson_requirements(tree: Path) -> list[Requirement]:
    """What the ``meson.build`` files of ``tree`` require: ``dependency()`` with
    their version constraints, ``find_program()`` of programs on ``PATH``, and
    meson itself (``meson_version:``), following ``subdir()``. Optional ones
    (``required:`` other than true) and those only used for tests are left out.
    A name that cannot be a module or program (:func:`valid_name`) comes back
    as an ``"invalid"`` requirement: never checked, never installed, but shown."""
    found: dict[tuple[str, str], Requirement] = {}
    seen: set[Path] = set()

    def add(req: Requirement) -> None:
        if req.kind != "invalid" and not valid_name(req.name):
            req = Requirement(req.names[:1], "invalid")
        key = (req.kind, req.name)
        old = found.get(key)
        found[key] = req if old is None else Requirement(old.names, old.kind,
                                                         tuple(dict.fromkeys(old.versions + req.versions)))

    def visit(directory: Path) -> None:
        build = directory / "meson.build"
        try:
            real = build.resolve()
            if real in seen or not real.is_relative_to(tree.resolve()):
                return
            seen.add(real)
            text = _strip_comments(build.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return
        blocks = _blocks(text)
        for m in re.finditer(r"\b(project|dependency|find_program|subdir)\s*\(", text):
            if _skipped(_conditions_at(blocks, m.start())):
                continue
            positional, kw = _parse_call(_call_args(text, m.end() - 1))
            what = m.group(1)
            if what == "project":
                if "meson_version" in kw:
                    add(Requirement(("meson",), "program", _strings(kw["meson_version"])))
            elif what == "subdir":
                sub = positional[0] if positional else None
                if sub and "/" not in sub.strip("/") and sub not in (".", ".."):
                    visit(directory / sub)
            elif not positional or positional[0] is None or _optional(kw):
                continue
            elif what == "dependency":
                if (kw.get("method", "'pkg-config'").strip("'") not in ("pkg-config", "pkgconfig", "auto")
                        or positional[0] in SPECIAL_DEPENDENCIES):
                    continue
                add(Requirement((positional[0],), "module", _strings(kw.get("version", ""))))
            else:  # find_program: programs on PATH, not scripts of the tree
                names = tuple(p for p in positional if p and "/" not in p and not p.endswith((".sh", ".py")))
                if names and len(names) == len(positional):
                    valid = tuple(n for n in names if valid_name(n))  # an invalid alternative is dropped
                    add(Requirement(valid, "program", _strings(kw.get("version", ""))) if valid
                        else Requirement(names[:1], "invalid"))

    visit(tree)
    if ("program", "meson") not in found:
        add(Requirement(("meson",), "program"))
    return list(found.values())


def has_option(tree: Path, name: str) -> bool:
    """The tree's ``meson.options`` / ``meson_options.txt`` define ``name``
    (older commits may not know ``-Dtests``)."""
    for fname in ("meson.options", "meson_options.txt"):
        try:
            text = _strip_comments((tree / fname).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if re.search(r"\boption\s*\(\s*'" + re.escape(name) + "'", text):
            return True
    return False


# --------------------------------------------------------------------------- versions


def _parts(version: str) -> list[int | str]:
    return [int(p) if p.isdigit() else p for p in re.findall(r"\d+|[A-Za-z]+", version)]


def _cmp(a: str, b: str) -> int:
    """Compare versions as meson does: numbers numerically, a number above letters."""
    pa, pb = _parts(a), _parts(b)
    for x, y in zip(pa, pb, strict=False):
        if isinstance(x, int) != isinstance(y, int):
            return 1 if isinstance(x, int) else -1
        if x != y:
            return 1 if x > y else -1  # type: ignore[operator]
    return (len(pa) > len(pb)) - (len(pa) < len(pb))


def version_ok(have: str, constraint: str) -> bool:
    """``have`` satisfies a meson constraint such as ``>=1.29`` or ``<0.21.0``."""
    m = re.fullmatch(r"\s*(>=|<=|!=|==|=|>|<)?\s*(\S+)\s*", constraint)
    if not m:
        return True  # not understood: let meson decide
    op, want = m.group(1) or "==", m.group(2)
    c = _cmp(have, want)
    return {">=": c >= 0, "<=": c <= 0, "!=": c != 0, "==": c == 0, "=": c == 0, ">": c > 0, "<": c < 0}[op]


# --------------------------------------------------------------------------- checking


@dataclass(frozen=True)
class Problem:
    requirement: Requirement
    found: str = ""  # the installed version when it is too old or too new, "" when missing

    def text(self) -> str:
        req = self.requirement
        if req.kind == "invalid" or not valid_name(req.name):
            return _("{name}: unknown name, not installed").format(name=repr(req.name))
        if self.found:
            return _("{name}: {found} installed, needs {versions}").format(
                name=req.name, found=self.found, versions=", ".join(req.versions))
        if req.versions:
            return _("{name} ({versions}): not installed").format(name=req.name, versions=", ".join(req.versions))
        return _("{name}: not installed").format(name=req.name)


Run = Callable[..., subprocess.CompletedProcess]


def _program_version(path: str, run: Run) -> str:
    try:
        proc = run([path, "--version"], capture_output=True, text=True, timeout=20, env=_GIT_ENV)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.search(r"\d+(?:\.\d+)+", proc.stdout or "")
    return m.group(0) if m else ""


def check(requirements: Iterable[Requirement], *, run: Run | None = None,
          which: Callable[[str], str | None] = shutil.which) -> list[Problem]:
    """What is missing or has the wrong version, checked with ``pkg-config``
    (modules) and ``PATH`` (programs). Empty when everything is there."""
    run = run or subprocess.run
    problems = []
    pkg_config = which("pkg-config") or which("pkgconf")
    for req in requirements:
        if req.kind == "invalid" or not valid_name(req.name):
            problems.append(Problem(req))  # never passed to which or pkg-config
            continue
        if req.kind == "program":
            path = next((p for p in map(which, req.names) if p), None)
            if path is None:
                problems.append(Problem(req))
            elif req.versions:
                have = _program_version(path, run)
                if have and not all(version_ok(have, v) for v in req.versions):
                    problems.append(Problem(req, have))
            continue
        if pkg_config is None:
            problems.append(Problem(req))
            continue
        try:
            proc = run([pkg_config, "--modversion", req.name], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            problems.append(Problem(req))
            continue
        have = (proc.stdout or "").strip().splitlines()[0].strip() if proc.returncode == 0 and proc.stdout else ""
        if proc.returncode != 0:
            problems.append(Problem(req))
        elif have and not all(version_ok(have, v) for v in req.versions):
            problems.append(Problem(req, have))
    return problems


# --------------------------------------------------------------------------- packages

# pacman has no pkg-config provides: the Arch package of each module
PACMAN_MODULES = {
    "wayland-server": "wayland", "wayland-client": "wayland", "wayland-cursor": "wayland",
    "wayland-egl": "wayland", "wayland-protocols": "wayland-protocols", "wlroots-0.20": "wlroots0.20",
    "wlroots-0.19": "wlroots0.19", "wlroots-0.18": "wlroots0.18", "xkbcommon": "libxkbcommon",
    "libinput": "libinput", "pixman-1": "pixman", "tomlplusplus": "tomlplusplus",
    "nlohmann_json": "nlohmann-json", "cairo": "cairo", "pangocairo": "pango", "pango": "pango",
    "libdrm": "libdrm", "libdisplay-info": "libdisplay-info", "libudev": "systemd-libs",
    "libeis-1.0": "libei", "libei-1.0": "libei", "xcb": "libxcb", "xcb-icccm": "xcb-util-wm",
    "xcb-ewmh": "xcb-util-wm", "xcb-render": "libxcb", "xcb-xfixes": "libxcb", "xcb-res": "libxcb",
    "xcb-composite": "libxcb", "xcb-renderutil": "xcb-util-renderutil", "egl": "libglvnd",
    "glesv2": "libglvnd", "gbm": "mesa", "lcms2": "lcms2", "jemalloc": "jemalloc", "libseat": "seatd",
    "libliftoff": "libliftoff", "xwayland": "xorg-xwayland", "hwdata": "hwdata", "vulkan": "vulkan-icd-loader",
    "libsystemd": "systemd-libs", "glib-2.0": "glib2", "libpng": "libpng", "freetype2": "freetype2",
    "fontconfig": "fontconfig", "libevdev": "libevdev", "libffi": "libffi", "libcap": "libcap",
    "xcb-util": "xcb-util", "xcb-image": "xcb-util-image", "xcb-keysyms": "xcb-util-keysyms",
    "xcb-cursor": "xcb-util-cursor", "xcb-errors": "xcb-util-errors",
}


def _pacman_package(module: str) -> str | None:
    """The Arch package of a pkg-config module: the table, else every other
    ``xcb-*`` module is an X extension of libxcb (xcb-shape, xcb-randr …)."""
    if module in PACMAN_MODULES:
        return PACMAN_MODULES[module]
    return "libxcb" if module.startswith("xcb-") else None


# Debian and Ubuntu have no pkg-config provides either: the -dev package of
# each module, the same name on both (checked in Debian 13/testing and Ubuntu
# 26.04/26.10 containers). Only names from this table ever reach apt-get, never
# a name from meson.build: apt reads ``foo-`` as "remove foo", ``foo+``,
# ``foo=1`` and ``foo/suite`` as other actions.
APT_MODULES = {
    "wayland-server": "libwayland-dev", "wayland-client": "libwayland-dev", "wayland-cursor": "libwayland-dev",
    "wayland-egl": "libwayland-dev", "wayland-protocols": "wayland-protocols",
    "wlroots-0.20": "libwlroots-0.20-dev", "wlroots-0.19": "libwlroots-0.19-dev",
    "wlroots-0.18": "libwlroots-0.18-dev", "xkbcommon": "libxkbcommon-dev", "libinput": "libinput-dev",
    "pixman-1": "libpixman-1-dev", "tomlplusplus": "libtomlplusplus-dev", "nlohmann_json": "nlohmann-json3-dev",
    "cairo": "libcairo2-dev", "pangocairo": "libpango1.0-dev", "pango": "libpango1.0-dev",
    "libpng": "libpng-dev", "libdrm": "libdrm-dev", "libdisplay-info": "libdisplay-info-dev",
    "libudev": "libudev-dev", "libeis-1.0": "libeis-dev", "libei-1.0": "libei-dev", "xcb": "libxcb1-dev",
    "xcb-icccm": "libxcb-icccm4-dev", "xcb-ewmh": "libxcb-ewmh-dev", "xcb-shape": "libxcb-shape0-dev",
    "xcb-randr": "libxcb-randr0-dev", "xcb-render": "libxcb-render0-dev", "xcb-xfixes": "libxcb-xfixes0-dev",
    "xcb-xinput": "libxcb-xinput-dev", "xcb-xtest": "libxcb-xtest0-dev", "xcb-res": "libxcb-res0-dev",
    "xcb-composite": "libxcb-composite0-dev", "xcb-renderutil": "libxcb-render-util0-dev",
    "xcb-util": "libxcb-util-dev", "xcb-image": "libxcb-image0-dev", "xcb-keysyms": "libxcb-keysyms1-dev",
    "xcb-cursor": "libxcb-cursor-dev", "xcb-errors": "libxcb-errors-dev", "xcb-dri3": "libxcb-dri3-dev",
    "xcb-present": "libxcb-present-dev", "egl": "libegl-dev", "glesv2": "libgles-dev", "gbm": "libgbm-dev",
    "lcms2": "liblcms2-dev", "jemalloc": "libjemalloc-dev", "libseat": "libseat-dev",
    "libliftoff": "libliftoff-dev", "xwayland": "xwayland", "hwdata": "hwdata", "vulkan": "libvulkan-dev",
    "libsystemd": "libsystemd-dev", "glib-2.0": "libglib2.0-dev", "freetype2": "libfreetype-dev",
    "fontconfig": "libfontconfig-dev", "libevdev": "libevdev-dev", "libffi": "libffi-dev", "libcap": "libcap-dev",
}


# packages of the programs, by package manager
PROGRAMS = {
    "pacman": {"git": "git", "pkg-config": "pkgconf", "ninja": "ninja", "cc": "gcc", "c++": "gcc",
               "meson": "meson", "wayland-scanner": "wayland", "dbus-run-session": "dbus",
               "glslangValidator": "glslang", "python3": "python"},
    "dnf": {"git": "git", "pkg-config": "pkgconf-pkg-config", "ninja": "ninja-build", "cc": "gcc",
            "c++": "gcc-c++", "meson": "meson", "wayland-scanner": "wayland-devel",
            "dbus-run-session": "dbus-daemon", "glslangValidator": "glslang", "python3": "python3"},
    "zypper": {"git": "git", "pkg-config": "pkgconf-pkg-config", "ninja": "ninja", "cc": "gcc",
               "c++": "gcc-c++", "meson": "meson", "wayland-scanner": "wayland-devel",
               "dbus-run-session": "dbus-1-daemon", "glslangValidator": "glslang-devel", "python3": "python3"},
    "apt": {"git": "git", "pkg-config": "pkgconf", "ninja": "ninja-build", "cc": "gcc", "c++": "g++",
            "meson": "meson", "wayland-scanner": "libwayland-bin", "dbus-run-session": "dbus-daemon",
            "glslangValidator": "glslang-tools", "python3": "python3"},
}


def package(distro: Distro, req: Requirement) -> str | None:
    """The package that provides ``req`` on ``distro``, None when none is known.
    dnf and zypper install pkg-config modules by what they provide
    (``pkgconfig(name)``), so nothing has to be mapped there; pacman and apt
    need the tables above. A name that is no valid module or program name gets
    no package."""
    if req.kind == "invalid" or not valid_name(req.name):
        return None
    if req.kind == "module":
        if distro.manager == "pacman":
            return _pacman_package(req.name)
        if distro.manager == "apt":
            return APT_MODULES.get(req.name)
        return f"pkgconfig({req.name})"
    return PROGRAMS[distro.manager].get(req.name)


def packages(distro: Distro, problems: Iterable[Problem]) -> tuple[list[str], list[str]]:
    """``(packages to install, names without a known package)``. A name that is
    no valid module or program name is never installed: it goes to the unknown
    ones."""
    pkgs, unknown = [], []
    for problem in problems:
        pkg = package(distro, problem.requirement)
        if pkg:
            pkgs.append(pkg)
        else:
            unknown.append(problem.requirement.name)
    return list(dict.fromkeys(pkgs)), unknown


# --------------------------------------------------------------------------- apt: what the package sources offer


@dataclass(frozen=True)
class Unavailable:
    """A package apt would not install in a version the commit accepts."""
    package: str
    requirement: Requirement
    candidate: str = ""  # the version apt would install, "" when it has none

    def text(self) -> str:
        if self.candidate:
            return _("{package}: only {candidate} available, needs {versions}").format(
                package=self.package, candidate=self.candidate, versions=", ".join(self.requirement.versions))
        return _("{package}: not available from your package sources").format(package=self.package)


_APT_ENV = dict(os.environ, LC_ALL="C")


def _apt_cache(args: list[str], run: Run) -> str:
    try:
        proc = run(["apt-cache", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=60, env=_APT_ENV, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout or ""


def apt_target(distro: Distro, *, run: Run | None = None) -> str:
    """``<codename>-backports`` when the package sources have such a suite,
    else "". Backports suites are ``NotAutomatic``: apt installs from them only
    with ``-t``. On Debian 13 and Ubuntu 26.04 that is where wlroots 0.20 and
    the newer libraries come from (the NickH repository Umbriel's installation
    guide sets up; Debian's own trixie-backports matches as well, which only
    adds newer versions of the same packages)."""
    if distro.manager != "apt" or not distro.codename:
        return ""
    suite = f"{distro.codename}-backports"
    out = _apt_cache(["policy"], run or subprocess.run)
    found = re.search(r"\brelease\b[^\n]*\b[an]=" + re.escape(suite) + r"(,|\s|$)", out, re.M)
    return suite if found else ""


def apt_candidates(pkgs: Iterable[str], target: str = "", *, run: Run | None = None) -> dict[str, str]:
    """The version apt would install of each package (``apt-cache policy``,
    with ``-t target`` like the install will use); "" for none."""
    pkgs = list(dict.fromkeys(pkgs))
    if not pkgs:
        return {}
    out = _apt_cache([*(["-t", target] if target else []), "policy", "--", *pkgs], run or subprocess.run)
    found: dict[str, str] = {}
    current = None
    for line in out.splitlines():
        if m := re.match(r"(\S+?)(?::\S+)?:$", line):
            current = m.group(1)
        elif current and (m := re.match(r"\s+Candidate:\s*(\S+)", line)):
            found[current] = "" if m.group(1) == "(none)" else m.group(1)
    return {p: found.get(p, "") for p in pkgs}


def upstream_version(version: str) -> str:
    """The upstream part of a Debian version: no epoch, no Debian revision
    (``1:0.20.1-1~bpo13+1`` → ``0.20.1``)."""
    version = version.split(":", 1)[1] if re.match(r"\d+:", version) else version
    return version.rsplit("-", 1)[0] if "-" in version else version


def apt_resolve(distro: Distro, problems: Iterable[Problem], *,
                run: Run | None = None) -> tuple[Distro, list[Unavailable]]:
    """Before anything is installed: ``distro`` with its install target set
    (:func:`apt_target`), and the packages apt has in no version the commit
    accepts. apt would install an older version without complaint and the
    build would fail after the password was given, so these are reported
    instead. The meson constraint is compared with the package's upstream
    version; where the two count differently, meson still has the last word."""
    if distro.manager != "apt":
        return distro, []
    target = apt_target(distro, run=run)
    distro = Distro(distro.id, distro.name, distro.manager, distro.codename, target)
    wanted = [(package(distro, p.requirement), p) for p in problems]
    wanted = [(pkg, p) for pkg, p in wanted if pkg]
    candidates = apt_candidates([pkg for pkg, _p in wanted], target, run=run)
    unavailable = []
    for pkg, problem in wanted:
        candidate = candidates.get(pkg, "")
        req = problem.requirement
        if not candidate:
            unavailable.append(Unavailable(pkg, req))
        elif not all(version_ok(upstream_version(candidate), v) for v in req.versions):
            unavailable.append(Unavailable(pkg, req, candidate))
    return distro, list({u.package: u for u in unavailable}.values())


def install_argv(distro: Distro, pkgs: list[str], *, interactive: bool = False) -> list[str]:
    """The package manager's install command (without sudo or pkexec)."""
    if distro.manager == "pacman":
        return ["pacman", "-S", "--needed", *([] if interactive else ["--noconfirm"]), *pkgs]
    if distro.manager == "dnf":
        return ["dnf", "install", *([] if interactive else ["-y"]), *pkgs]
    if distro.manager == "apt":
        # no DEBIAN_FRONTEND through env: the password prompt would name env, not
        # apt-get; with stdin closed debconf takes its defaults (none of these
        # packages asks anything)
        target = ["-t", distro.target] if distro.target else []
        return ["apt-get", "install", *([] if interactive else ["-y"]), *target, *pkgs]
    return ["zypper", *([] if interactive else ["--non-interactive"]), "install", *pkgs]


def install_command(distro: Distro, pkgs: list[str]) -> str:
    """The command to run in a terminal instead, to copy."""
    return "sudo " + shlex.join(install_argv(distro, pkgs, interactive=True))


def install(distro: Distro, pkgs: list[str], *, run: Run | None = None) -> str:
    """Install ``pkgs`` with pkexec (the system asks for the password). Only
    after the user asked for it. Returns the output; raises SourceError."""
    if not pkgs:
        return ""
    argv = ["pkexec", *install_argv(distro, pkgs)]
    try:
        proc = (run or subprocess.run)(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                   stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise SourceError(_("Could not run {command}: {error}").format(command=argv[0], error=exc)) from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode in (126, 127):  # pkexec: the password dialog was dismissed or failed
        raise SourceError(_("Not authorized – nothing was installed.") + "\n\n" + output.strip())
    if proc.returncode != 0:
        raise SourceError(_("Installing the packages failed:") + "\n\n" + output.strip())
    return output


# --------------------------------------------------------------------------- the source tree


def _git(args: list[str], log, stop: Stopper, *, check: bool = True) -> int:
    """Run git; its exit code. Raises SourceError when it fails (with ``check``), Stopped after ``stop``."""
    log.write(f"$ git {shlex.join(args)}\n".encode())
    log.flush()
    try:
        code = stop.popen(["git", *args], stdout=log, stderr=subprocess.STDOUT, env=_GIT_ENV).wait()
    except OSError as exc:
        raise SourceError(_("Could not run git: {error}").format(error=exc)) from exc
    stop.check()
    if check and code != 0:
        raise SourceError(_("git {command} failed.").format(command=args[0]))
    return code


def fetch_tree(repo: Path, sha: str, dest: Path, log, *, pr: str = "", stop: Stopper | None = None) -> None:
    """Unpack the tree of commit ``sha`` into ``dest``. ``repo`` is the shared
    clone without file contents, made on first use; the commit is fetched into
    it when it is not there yet (``pr``: the pull request number, whose head
    ref is fetched when the commit alone cannot be). ``stop`` ends it (Stopped)."""
    stop = stop or Stopper()
    if not (repo / "HEAD").is_file():  # first use, or a clone that broke off
        if repo.is_symlink() or repo.is_file():
            repo.unlink()
        elif repo.exists():
            shutil.rmtree(repo)
        repo.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--bare", "--quiet", "--filter=blob:none", REPO_URL, str(repo)], log, stop)
    have = stop.popen(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, env=_GIT_ENV).wait() == 0  # may ask the server, too
    if not have:
        fetch = ["-C", str(repo), "fetch", "--quiet", "--filter=blob:none", "origin"]
        if _git([*fetch, sha], log, stop, check=not pr) != 0:
            _git([*fetch, f"refs/pull/{pr}/head"], log, stop)
    dest.mkdir(parents=True)
    log.write(f"$ git -C {shlex.quote(str(repo))} archive {sha} | tar -x -C {shlex.quote(str(dest))}\n".encode())
    log.flush()
    proc = stop.popen(["git", "-C", str(repo), "archive", "--format=tar", sha], stdout=subprocess.PIPE,
                      stderr=log, env=_GIT_ENV)  # fetches the file contents
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            tar.extractall(dest, filter="data")  # an untrusted archive: nothing outside dest
    except (tarfile.TarError, OSError) as exc:
        proc.kill()
        proc.wait()
        stop.check()
        raise SourceError(_("Could not unpack commit {sha}: {error}").format(sha=sha[:12], error=exc)) from exc
    finally:
        if proc.stdout:
            proc.stdout.close()
    code = proc.wait()
    stop.check()
    if code != 0:
        raise SourceError(_("git archive failed."))


def build_script(*, build_dir: Path, prefix: Path, build_id: str, sha: str, tests_option: bool) -> str:
    """``build.sh``: meson setup, compile and install into ``prefix`` (no root),
    then the object and source directories are removed and ``BUILT_MARK`` is
    written as the very last step."""
    q = shlex.quote
    setup = ["meson", "setup", "obj", "source", "--buildtype=release", f"--prefix={prefix}"]
    if tests_option:
        setup.append("-Dtests=disabled")
    return (f"#!/bin/sh\n"
            f"# Umbriel Test Drive: builds {build_id} (commit {sha}) from source into its own prefix,\n"
            f"# without root. Written by UmbrielMod; its output goes to build.log.\n"
            f"set -eu\n"
            f"cd {q(str(build_dir))}\n"
            f"rm -f {BUILT_MARK}\n"
            f'run() {{ printf \'$ %s\\n\' "$*"; "$@"; }}\n'
            f"run {shlex.join(setup)}\n"
            f"run meson compile -C obj\n"
            f"run meson install -C obj --no-rebuild\n"
            f"run rm -rf obj source\n"
            f": > {BUILT_MARK}\n")


# --------------------------------------------------------------------------- display-manager entries


def desktop_escape(value: str) -> str:
    """A string value of a desktop entry (``\\``, newlines, tabs escaped)."""
    return (value.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r"))


_EXEC_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def exec_quote(arg: str) -> str:
    """One argument of an ``Exec`` key: double-quoted when it holds a reserved
    character, with ``"``, `````, ``$`` and ``\\`` escaped inside, and ``%`` doubled
    (the field-code rule). ``desktop_escape`` is applied on top."""
    arg = arg.replace("%", "%%")
    if not any(c in _EXEC_RESERVED for c in arg):
        return arg
    return '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'


def entry_path(build_id: str) -> Path:
    """``umbriel-test-<uid>-<build id>.desktop``: the directory is shared by all
    users, whose builds may have the same id."""
    return SESSIONS_DIR / f"{ENTRY_PREFIX}{os.getuid()}-{build_id}.desktop"


def entry_text(*, name: str, comment: str, start_script: Path, build_dir: Path) -> str:
    """The session entry: it runs the build's start script, so the session
    file, the autostart choice and UmbrielMod come along as from a TTY."""
    return ("[Desktop Entry]\n"
            f"Name={desktop_escape(name)}\n"
            f"Comment={desktop_escape(comment)}\n"
            f"Exec={desktop_escape(exec_quote(str(start_script)))}\n"
            "Type=Application\n"
            "DesktopNames=Umbriel\n"
            f"{ENTRY_KEY}={desktop_escape(str(build_dir))}\n")


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": "\r", "s": " "}.get(m.group(1), m.group(1)), value)


def entry_build(path: Path) -> str:
    """The build directory an entry written by UmbrielMod belongs to ("" for
    any other file)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == ENTRY_KEY:
            return _unescape(value.strip())
    return ""


def own_entry(path: Path) -> bool:
    """A file UmbrielMod may remove: ``umbriel-test-*.desktop`` right in
    ``SESSIONS_DIR`` (never ``umbriel.desktop`` or another session)."""
    return (path.parent == SESSIONS_DIR and _ENTRY_NAME.fullmatch(path.name) is not None
            and not path.is_symlink())


def _privileged(argv: list[str], run: Run | None) -> None:
    try:
        proc = (run or subprocess.run)(["pkexec", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace",
                   stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise SourceError(_("Could not run {command}: {error}").format(command="pkexec", error=exc)) from exc
    if proc.returncode in (126, 127):
        raise SourceError(_("Not authorized – the login screen was not changed."))
    if proc.returncode != 0:
        raise SourceError(((proc.stderr or "") + (proc.stdout or "")).strip() or
                          _("{command} failed ({code}).").format(command=argv[0], code=proc.returncode))


def write_entry(path: Path, text: str, staging: Path, *, run: Run | None = None) -> None:
    """Write a session entry: directly when ``SESSIONS_DIR`` is writable (tests),
    else as root with pkexec (``install -D -m 0644``) from ``staging``."""
    if not own_entry(path):
        raise SourceError(f"not a test session entry: {path}")
    if os.access(SESSIONS_DIR, os.W_OK):
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.chmod(0o644)
        os.replace(tmp, path)
        return
    staging.write_text(text, encoding="utf-8")
    try:
        _privileged(["install", "-D", "-m", "0644", "-T", str(staging), str(path)], run)
    finally:
        staging.unlink(missing_ok=True)


def remove_entries(entries: Iterable[Path], *, run: Run | None = None) -> None:
    """Remove session entries written by UmbrielMod (one password prompt for
    all). Anything else is refused."""
    entries = [Path(p) for p in entries]
    for p in entries:
        if not own_entry(p):
            raise SourceError(f"not a test session entry: {p}")
    entries = [p for p in entries if p.exists()]
    if not entries:
        return
    if os.access(SESSIONS_DIR, os.W_OK):
        for p in entries:
            p.unlink(missing_ok=True)
        return
    _privileged(["rm", "-f", "--", *map(str, entries)], run)


def listed_entries() -> list[Path]:
    """The ``umbriel-test-*.desktop`` entries in ``SESSIONS_DIR`` that UmbrielMod wrote."""
    try:
        found = sorted(SESSIONS_DIR.glob(f"{ENTRY_PREFIX}*.desktop"))
    except OSError:
        return []
    return [p for p in found if own_entry(p) and entry_build(p)]
