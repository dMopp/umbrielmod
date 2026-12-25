"""Umbriel Test Drive, source builds: meson.build parsing, version checks, the
distribution and package mapping, the build script with a fake meson, the
login-screen entries (escaping, adding, removing, orphans) – without root,
pkexec or /usr/share (the entry directory is a temporary one, pkexec a stand-in)."""

from __future__ import annotations

import os
import shlex
import shutil
import socket
import subprocess
import textwrap
import threading
import time
from pathlib import Path

import pytest

from umbrielmod import testdrive, umbriel
from umbrielmod import testdrive_source as source
from umbrielmod.testdrive import Meta, Ref, TestDriveError
from umbrielmod.testdrive_source import Distro, Problem, Requirement

SHA = "0123456789abcdef0123456789abcdef01234567"
ARCH = Distro("arch", "Arch Linux", "pacman")
FEDORA = Distro("fedora", "Fedora Linux 45", "dnf")
SUSE = Distro("opensuse", "openSUSE Tumbleweed", "zypper")
TRIXIE = Distro("debian", "Debian GNU/Linux 13 (trixie)", "apt", "trixie")


@pytest.fixture(autouse=True)
def _system_binary():
    umbriel.leave_test_session()
    yield
    umbriel.leave_test_session()


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    """A writable stand-in for /usr/share/wayland-sessions, with the system's own entry."""
    d = tmp_path / "wayland-sessions"
    d.mkdir()
    (d / "umbriel.desktop").write_text("[Desktop Entry]\nName=Umbriel\nExec=start-umbriel\n")
    monkeypatch.setattr(source, "SESSIONS_DIR", d)
    return d


# --------------------------------------------------------------------------- meson.build


def tree(tmp_path: Path, **files: str) -> Path:
    root = tmp_path / "tree"
    for name, text in files.items():
        path = root / name.replace("__", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))
    return root


MESON = """\
project(
  'umbriel',
  ['c', 'cpp'],
  version: files('VERSION'),
  meson_version: '>=1.3',  # a comment with 'quotes' and dependency('nope')
  default_options: ['cpp_std=c++23'],
)
cpp = meson.get_compiler('cpp')
if cpp.get_define('WLR_HAS_SESSION', prefix: '#include <wlr/config.h>') != '1'
  error('needs a session')
endif
wayland_server_dep = dependency('wayland-server', version: '>=1.24')
wlroots_dep = dependency('wlroots-0.20', version: ['>=0.20.1', '<0.21.0'])
libdrm_dep = dependency(
  'libdrm',
  version: '>=2.4.129',
)
nlohmann = dependency('nlohmann_json')
threads = dependency('threads')
libudev_dep = dependency('libudev', required: false)
jemalloc_dep = dependency('jemalloc', required: get_option('jemalloc'))
named = dependency(get_option('name'))
git = find_program('git', required: false)
wayland_scanner = find_program('wayland-scanner')
embed = find_program('render/embed.sh', native: true)
build_tests = get_option('tests').enabled()
if build_tests
  xcb_render_dep = dependency('xcb-render')
  subdir('tests')
endif
subdir('umbrielfx')
dependency('libdrm', version: '<3')
"""


def test_meson_requirements(tmp_path):
    root = tree(tmp_path, **{"meson.build": MESON,
                             "umbrielfx__meson.build": "egl = dependency('egl')\nlcms = dependency('lcms2', required: false)\n",
                             "tests__meson.build": "gbm = dependency('gbm')\n"})
    reqs = {(r.kind, r.name): r for r in source.meson_requirements(root)}
    assert reqs[("program", "meson")].versions == (">=1.3",)
    assert reqs[("module", "wayland-server")].versions == (">=1.24",)
    assert reqs[("module", "wlroots-0.20")].versions == (">=0.20.1", "<0.21.0")
    assert reqs[("module", "libdrm")].versions == (">=2.4.129", "<3")  # several calls: all constraints
    assert reqs[("module", "nlohmann_json")].versions == ()
    assert ("module", "egl") in reqs  # subdir() followed
    assert ("program", "wayland-scanner") in reqs
    # optional, tests only, found without pkg-config, scripts of the tree, not knowable: left out
    for kind, name in [("module", "libudev"), ("module", "jemalloc"), ("module", "lcms2"), ("module", "xcb-render"),
                       ("module", "gbm"), ("module", "threads"), ("program", "git"), ("module", "nope"),
                       ("program", "render/embed.sh")]:
        assert (kind, name) not in reqs, name
    assert len([r for r in reqs.values() if r.kind == "module"]) == 5


def test_meson_requirements_without_meson_version(tmp_path):
    root = tree(tmp_path, **{"meson.build": "project('x', 'c')\ndependency('foo')\nsubdir('../escape')\n"})
    (tmp_path / "escape").mkdir()
    (tmp_path / "escape" / "meson.build").write_text("dependency('outside')\n")
    assert {r.name for r in source.meson_requirements(root)} == {"foo", "meson"}


def test_meson_requirements_of_the_real_upstream_layout():
    """The fixture is meson.build and umbrielfx/meson.build of upstream main (trimmed to the calls)."""
    root = Path(__file__).parent / "fixtures" / "umbriel-meson"
    names = {r.name: r.versions for r in source.meson_requirements(root)}
    assert names["wlroots-0.20"] == (">=0.20.1", "<0.21.0")
    assert names["libinput"] == (">=1.29",) and names["libeis-1.0"] == (">=1.3",)
    assert {"egl", "gbm", "glesv2", "xcb-shape", "xcb-randr", "tomlplusplus", "meson", "wayland-scanner"} <= set(names)
    assert not {"jemalloc", "libudev", "lcms2", "xcb-render", "xcb-xfixes", "tracy", "git"} & set(names)


BAD_NAMES = ["*", "-x", "a b", "foo)"]


def test_meson_requirements_with_names_that_are_no_names(tmp_path):
    """meson.build is foreign code: a name that is no module or program name is
    kept (to be shown) but marked, never checked and never installed."""
    calls = "".join(f"dependency({n!r})\nfind_program({n!r})\n" for n in BAD_NAMES)
    root = tree(tmp_path, **{"meson.build": "project('x', 'c')\n" + calls
                             + "dependency('ok-1.0+x_y')\nfind_program('-y', 'good')\n"})
    reqs = source.meson_requirements(root)
    assert sorted(r.name for r in reqs if r.kind == "invalid") == sorted(BAD_NAMES)
    by_name = {(r.kind, r.name): r for r in reqs}
    assert ("module", "ok-1.0+x_y") in by_name
    assert by_name[("program", "good")].names == ("good",)  # the invalid alternative is dropped
    assert not any(r.kind in ("module", "program") and not source.valid_name(r.name) for r in reqs)


@pytest.mark.parametrize("name, ok", [(n, False) for n in BAD_NAMES] + [
    ("", False), (".hidden", False), ("a;b", False), ("$(x)", False), ("a\nb", False),
    ("wlroots-0.20", True), ("libeis-1.0", True), ("c++", True), ("nlohmann_json", True), ("Qt6Core", True)])
def test_valid_name(name, ok):
    assert source.valid_name(name) is ok


def test_names_that_are_no_names_are_never_checked_or_installed():
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "1.0\n", "")

    reqs = [Requirement((n,), kind) for n in BAD_NAMES for kind in ("module", "program", "invalid")]
    problems = source.check(reqs, run=run, which=lambda n: f"/usr/bin/{n}")
    assert problems == [Problem(r) for r in reqs] and calls == []
    for distro in (ARCH, FEDORA, SUSE, TRIXIE):
        pkgs, unknown = source.packages(distro, problems + [Problem(Requirement(("wlroots-0.20",), "module"))])
        assert len(pkgs) == 1 and not any(n in p for p in pkgs for n in BAD_NAMES), pkgs
        assert unknown == [r.name for r in reqs]
    assert Problem(Requirement(("a b",), "invalid")).text() == "'a b': unknown name, not installed"
    assert Problem(Requirement(("foo)",), "module")).text() == "'foo)': unknown name, not installed"


def test_has_option(tmp_path):
    root = tree(tmp_path, **{"meson_options.txt": "option('tests', type: 'feature')\n# option('gone', ...)\n"})
    assert source.has_option(root, "tests") and not source.has_option(root, "gone")
    assert not source.has_option(tmp_path, "tests")
    (tmp_path / "meson.options").write_text("option(\n  'tests',\n  type: 'feature')\n")
    assert source.has_option(tmp_path, "tests")


@pytest.mark.parametrize("have, constraint, ok", [
    ("1.29.0", ">=1.29", True), ("1.28.1", ">=1.29", False), ("0.20.2", "<0.21.0", True),
    ("0.21.0", "<0.21.0", False), ("2.4.134", ">=2.4.129", True), ("2.4.99", ">=2.4.129", False),
    ("1.47", ">=1.47", True), ("1.10.0", "==1.10.0", True), ("1.10.0", "!=1.10.0", False),
    ("0.3.0", ">0.3", True), ("1.0", "<=1.0.0", True), ("1.2rc1", ">=1.2", True), ("3", "=3", True),
    ("1.0", "~1.0", True),  # not understood: meson decides
])
def test_version_ok(have, constraint, ok):
    assert source.version_ok(have, constraint) is ok


def test_check(tmp_path):
    installed = {"wlroots-0.20": "0.20.2", "libdrm": "2.4.120", "cairo": "1.18.4"}
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if argv[0].endswith("meson"):
            return subprocess.CompletedProcess(argv, 0, "1.2.3\n", "")
        name = argv[-1]
        return subprocess.CompletedProcess(argv, 0 if name in installed else 1, installed.get(name, "") + "\n", "")

    which = {"pkg-config": "/usr/bin/pkg-config", "meson": "/usr/bin/meson", "g++": "/usr/bin/g++"}.get
    reqs = [Requirement(("wlroots-0.20",), "module", (">=0.20.1", "<0.21.0")),
            Requirement(("libdrm",), "module", (">=2.4.129",)), Requirement(("cairo",), "module"),
            Requirement(("libinput",), "module", (">=1.29",)), Requirement(("meson",), "program", (">=1.3",)),
            Requirement(("c++", "g++", "clang++"), "program"), Requirement(("ninja", "ninja-build"), "program")]
    problems = source.check(reqs, run=run, which=which)
    assert [(p.requirement.name, p.found) for p in problems] == [
        ("libdrm", "2.4.120"), ("libinput", ""), ("meson", "1.2.3"), ("ninja", "")]
    assert [p.text() for p in problems] == [
        "libdrm: 2.4.120 installed, needs >=2.4.129", "libinput (>=1.29): not installed",
        "meson: 1.2.3 installed, needs >=1.3", "ninja: not installed"]
    assert ["/usr/bin/pkg-config", "--modversion", "wlroots-0.20"] in calls
    # without pkg-config no module can be checked: all of them are reported
    nothing = source.check(reqs[:3], run=run, which=lambda name: None)
    assert [p.requirement.name for p in nothing] == ["wlroots-0.20", "libdrm", "cairo"]


# --------------------------------------------------------------------------- distributions and packages


@pytest.mark.parametrize("release, expected", [
    ({"ID": "arch"}, "pacman"), ({"ID": "endeavouros", "ID_LIKE": "arch"}, "pacman"),
    ({"ID": "manjaro", "ID_LIKE": "arch"}, "pacman"), ({"ID": "cachyos", "ID_LIKE": "arch"}, "pacman"),
    ({"ID": "fedora"}, "dnf"), ({"ID": "nobara", "ID_LIKE": "fedora"}, "dnf"),
    ({"ID": "rocky", "ID_LIKE": "rhel centos fedora"}, None),
    ({"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"}, "zypper"),
    ({"ID": "opensuse-slowroll", "ID_LIKE": "suse opensuse opensuse-tumbleweed"}, "zypper"),
    ({"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"}, None),
    ({"ID": "nixos"}, None), ({}, None),
    ({"ID": "debian", "VERSION_ID": "13", "VERSION_CODENAME": "trixie"}, "apt"),
    ({"ID": "debian", "VERSION_CODENAME": "forky"}, "apt"),  # testing and unstable have no VERSION_ID
    ({"ID": "debian", "VERSION_ID": "14", "VERSION_CODENAME": "forky"}, "apt"),
    ({"ID": "debian", "VERSION_ID": "12", "VERSION_CODENAME": "bookworm"}, None),
    ({"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "26.04", "VERSION_CODENAME": "resolute"}, "apt"),
    ({"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "26.10", "VERSION_CODENAME": "stonking"}, "apt"),
    ({"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "24.04", "VERSION_CODENAME": "noble"}, None),
    ({"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "25.10"}, None), ({"ID": "ubuntu"}, None),
    ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "23"}, None),  # derivatives: not offered
])
def test_detect_distro(release, expected):
    found = source.detect_distro(release)
    assert (found.manager if found else None) == expected


def test_read_os_release(tmp_path):
    path = tmp_path / "os-release"
    path.write_text('# comment\nNAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n'
                    "PRETTY_NAME='openSUSE Tumbleweed'\nBROKEN\n")
    release = source.read_os_release([tmp_path / "missing", path])
    assert release == {"NAME": "openSUSE Tumbleweed", "ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse",
                       "PRETTY_NAME": "openSUSE Tumbleweed"}
    assert source.detect_distro(release).name == "openSUSE Tumbleweed"
    assert source.read_os_release([tmp_path / "missing"]) == {}


PROBLEMS = [Problem(Requirement(("wlroots-0.20",), "module", (">=0.20.1",))),
            Problem(Requirement(("libeis-1.0",), "module")), Problem(Requirement(("xcb-randr",), "module")),
            Problem(Requirement(("xcb-icccm",), "module")), Problem(Requirement(("xcb-ewmh",), "module")),
            Problem(Requirement(("ninja", "ninja-build"), "program")),
            Problem(Requirement(("c++", "g++"), "program")), Problem(Requirement(("cc", "gcc"), "program")),
            Problem(Requirement(("dbus-run-session",), "program")),
            Problem(Requirement(("libfoo-9",), "module")), Problem(Requirement(("frobnicate",), "program"))]


def test_packages():
    assert source.packages(ARCH, PROBLEMS) == (
        ["wlroots0.20", "libei", "libxcb", "xcb-util-wm", "ninja", "gcc", "dbus"], ["libfoo-9", "frobnicate"])
    assert source.packages(FEDORA, PROBLEMS) == (
        ["pkgconfig(wlroots-0.20)", "pkgconfig(libeis-1.0)", "pkgconfig(xcb-randr)", "pkgconfig(xcb-icccm)",
         "pkgconfig(xcb-ewmh)", "ninja-build", "gcc-c++", "gcc", "dbus-daemon", "pkgconfig(libfoo-9)"], ["frobnicate"])
    pkgs, unknown = source.packages(SUSE, PROBLEMS)
    assert pkgs[-4:] == ["gcc-c++", "gcc", "dbus-1-daemon", "pkgconfig(libfoo-9)"] and "ninja" in pkgs
    assert unknown == ["frobnicate"]


def test_every_tool_has_a_package():
    for manager in ("pacman", "dnf", "zypper", "apt"):
        for req in source.TOOLS:
            assert req.name in source.PROGRAMS[manager], (manager, req.name)


def test_install_commands():
    assert source.install_argv(ARCH, ["a", "b"]) == ["pacman", "-S", "--needed", "--noconfirm", "a", "b"]
    assert source.install_argv(FEDORA, ["a"]) == ["dnf", "install", "-y", "a"]
    assert source.install_argv(SUSE, ["a"]) == ["zypper", "--non-interactive", "install", "a"]
    assert source.install_command(ARCH, ["a"]) == "sudo pacman -S --needed a"
    assert source.install_command(FEDORA, ["pkgconfig(x)"]) == "sudo dnf install 'pkgconfig(x)'"
    assert source.install_command(SUSE, ["pkgconfig(x)"]) == "sudo zypper install 'pkgconfig(x)'"


def test_detect_distro_codename():
    assert source.detect_distro({"ID": "debian", "VERSION_ID": "13", "VERSION_CODENAME": "trixie",
                                 "PRETTY_NAME": "Debian GNU/Linux 13 (trixie)"}) == TRIXIE
    # a codename that is no codename never reaches apt
    assert source.detect_distro({"ID": "debian", "VERSION_ID": "13", "VERSION_CODENAME": "-x y"}).codename == ""


def test_packages_apt():
    """Debian and Ubuntu: the table, never a name from meson.build."""
    assert source.packages(TRIXIE, PROBLEMS) == (
        ["libwlroots-0.20-dev", "libeis-dev", "libxcb-randr0-dev", "libxcb-icccm4-dev", "libxcb-ewmh-dev",
         "ninja-build", "g++", "gcc", "dbus-daemon"], ["libfoo-9", "frobnicate"])
    # what upstream's meson.build asks for has a package
    root = Path(__file__).parent / "fixtures" / "umbriel-meson"
    reqs = source.meson_requirements(root) + list(source.TOOLS)
    assert source.packages(TRIXIE, [Problem(r) for r in reqs])[1] == []


@pytest.mark.parametrize("name", ["foo-", "foo+", "foo=1", "foo/sid", "libinput-dev-", "-x", "*", "a b"])
def test_apt_never_gets_a_name_from_meson_build(name):
    """apt-get reads ``foo-`` as "remove foo", ``foo+``, ``=`` and ``/`` as other
    actions: names from meson.build that are not in the table never reach it."""
    for kind in ("module", "program"):
        pkgs, unknown = source.packages(TRIXIE, [Problem(Requirement((name,), kind))])
        assert pkgs == [] and unknown == [name]
    # the table's own names: none ends in "-" (remove); "g++" is a real package,
    # and apt looks for the exact name before it reads a "+" as "install"
    table = [*source.APT_MODULES.values(), *source.PROGRAMS["apt"].values()]
    assert all(source.valid_name(p) and not p.endswith("-") and "=" not in p and "/" not in p for p in table)
    assert [p for p in table if p.endswith("+")] == ["g++"]


POLICY = """\
Package files:
 100 /var/lib/dpkg/status
     release a=now
 1 https://pkg.noctalia.dev/deb trixie-backports/ Packages
     release o=Noctalia,a=trixie-backports,n=trixie-backports,l=Noctalia,c=,b=amd64
     origin pkg.noctalia.dev
 500 https://pkg.noctalia.dev/deb trixie/ Packages
     release o=Noctalia,a=trixie,n=trixie,l=Noctalia,c=,b=amd64
 500 http://deb.debian.org/debian trixie/main amd64 Packages
     release v=13.2,o=Debian,a=stable,n=trixie,l=Debian,c=main,b=amd64
Pinned packages:
"""


def apt_cache(policy=POLICY, candidates=None):
    """A stand-in for ``apt-cache``: ``policy`` alone lists the sources,
    ``policy -- pkgs`` the candidates (``-t`` picks the backports ones)."""
    calls = []
    candidates = candidates or {}

    def run(argv, **kw):
        calls.append(argv)
        assert argv[0] == "apt-cache" and kw.get("env", {}).get("LC_ALL") == "C"
        args = argv[1:]
        if args == ["policy"]:
            return subprocess.CompletedProcess(argv, 0, policy, "")
        target = args[1] if args[0] == "-t" else ""
        pkgs = args[args.index("--") + 1:]
        out = "".join(f"{p}:\n  Installed: (none)\n  Candidate: {candidates.get((p, target), '(none)')}\n"
                      f"  Version table:\n     1.0-1 500\n        500 http://x trixie/main amd64 Packages\n"
                      for p in pkgs if (p, target) in candidates or (p, "*") in candidates)
        return subprocess.CompletedProcess(argv, 0, out, "")
    return run, calls


def test_apt_target():
    run, calls = apt_cache()
    assert source.apt_target(TRIXIE, run=run) == "trixie-backports"
    assert calls == [["apt-cache", "policy"]]
    # no backports suite (or only another release's, or one that merely starts alike)
    other = POLICY.replace("trixie-backports", "bookworm-backports")
    assert source.apt_target(TRIXIE, run=apt_cache(other)[0]) == ""
    sloppy = POLICY.replace("trixie-backports,", "trixie-backports-sloppy,").replace(
        "trixie-backports/", "trixie-backports-sloppy/")
    assert source.apt_target(TRIXIE, run=apt_cache(sloppy)[0]) == ""
    # nothing to ask without a codename, and never for other package managers
    assert source.apt_target(Distro("debian", "Debian", "apt"), run=run) == ""
    assert source.apt_target(ARCH, run=run) == "" and len(calls) == 1


@pytest.mark.parametrize("version, upstream", [
    ("0.20.1-1~bpo13+1", "0.20.1"), ("1:2.4.134-3", "2.4.134"), ("1.47-1ubuntu1~bpo26.04.01", "1.47"),
    ("3.4.0+ds-0.2build2", "3.4.0+ds"), ("1.3.901", "1.3.901"), ("2:1.2-3-4", "1.2-3")])
def test_upstream_version(version, upstream):
    assert source.upstream_version(version) == upstream


WLROOTS = Problem(Requirement(("wlroots-0.20",), "module", (">=0.20.1", "<0.21.0")))
LIBINPUT = Problem(Requirement(("libinput",), "module", (">=1.29",)), "1.28.1")
XCB = Problem(Requirement(("xcb-shape",), "module"))


def test_apt_resolve_with_backports():
    """Debian 13 with the NickH repository: everything from trixie-backports,
    installed with ``-t trixie-backports``."""
    run, calls = apt_cache(candidates={
        ("libwlroots-0.20-dev", "trixie-backports"): "0.20.1-1~bpo13+1",
        ("libinput-dev", "trixie-backports"): "1.31.3-1~bpo13+1",
        ("libxcb-shape0-dev", "trixie-backports"): "1.17.0-2"})
    distro, unavailable = source.apt_resolve(TRIXIE, [WLROOTS, LIBINPUT, XCB], run=run)
    assert unavailable == [] and distro.target == "trixie-backports" and distro.codename == "trixie"
    assert calls[-1] == ["apt-cache", "-t", "trixie-backports", "policy", "--",
                         "libwlroots-0.20-dev", "libinput-dev", "libxcb-shape0-dev"]
    assert source.install_argv(distro, ["libinput-dev"]) == [
        "apt-get", "install", "-y", "-t", "trixie-backports", "libinput-dev"]
    assert source.install_command(distro, ["a", "b"]) == "sudo apt-get install -t trixie-backports a b"


def test_apt_resolve_without_the_repository():
    """Debian 13 without it: apt would install wlroots 0.18 and libinput 1.28
    and the build would fail after the password; reported instead."""
    run, _calls = apt_cache(POLICY.replace("trixie-backports", "bookworm-backports"), candidates={
        ("libinput-dev", ""): "1.28.1-1+deb13u1", ("libxcb-shape0-dev", ""): "1.17.0-2"})
    distro, unavailable = source.apt_resolve(TRIXIE, [WLROOTS, LIBINPUT, XCB], run=run)
    assert distro.target == ""
    assert unavailable == [source.Unavailable("libwlroots-0.20-dev", WLROOTS.requirement),
                           source.Unavailable("libinput-dev", LIBINPUT.requirement, "1.28.1-1+deb13u1")]
    assert unavailable[0].text() == "libwlroots-0.20-dev: not available from your package sources"
    assert unavailable[1].text() == "libinput-dev: only 1.28.1-1+deb13u1 available, needs >=1.29"
    assert source.install_argv(distro, ["x"]) == ["apt-get", "install", "-y", "x"]
    assert source.install_command(distro, ["x"]) == "sudo apt-get install x"


def test_apt_resolve_upper_bound_and_unknown():
    """``<0.21.0`` counts as well; names without a package are left to the
    unknown ones; other package managers are not asked."""
    run, calls = apt_cache(candidates={("libwlroots-0.20-dev", "trixie-backports"): "0.21.0-1"})
    unknown = Problem(Requirement(("libfoo-9",), "module"))
    distro, unavailable = source.apt_resolve(TRIXIE, [WLROOTS, unknown], run=run)
    assert [(u.package, u.candidate) for u in unavailable] == [("libwlroots-0.20-dev", "0.21.0-1")]
    assert "libfoo-9" not in calls[-1]
    assert source.apt_resolve(FEDORA, [WLROOTS], run=run) == (FEDORA, [])
    assert len(calls) == 2


def test_apt_cache_that_cannot_run():
    def run(argv, **kw):
        raise FileNotFoundError(argv[0])
    distro, unavailable = source.apt_resolve(TRIXIE, [XCB], run=run)
    assert distro.target == "" and unavailable == [source.Unavailable("libxcb-shape0-dev", XCB.requirement)]


def test_missing_dependencies_asks_apt(monkeypatch):
    monkeypatch.setattr(source, "detect_distro", lambda release=None: TRIXIE)
    monkeypatch.setattr(source, "apt_resolve", lambda distro, problems, run=None: (
        Distro(TRIXIE.id, TRIXIE.name, "apt", "trixie", "trixie-backports"), []))
    missing = testdrive.missing_dependencies([XCB])
    assert missing.distro.target == "trixie-backports" and missing.unavailable == []
    assert missing.packages() == (["libxcb-shape0-dev"], [])
    monkeypatch.setattr(source, "detect_distro", lambda release=None: ARCH)
    monkeypatch.setattr(source, "apt_resolve", lambda *a, **k: pytest.fail("apt asked on Arch"))
    assert testdrive.missing_dependencies([XCB]).distro == ARCH


def test_install_apt_runs_apt_get_under_pkexec():
    """The password prompt names apt-get itself (no env in between)."""
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw.get("stdin")))
        return subprocess.CompletedProcess(argv, 0, "", "")
    distro = Distro("ubuntu", "Ubuntu 26.04", "apt", "resolute", "resolute-backports")
    source.install(distro, ["libwlroots-0.20-dev"], run=run)
    assert calls == [(["pkexec", "apt-get", "install", "-y", "-t", "resolute-backports", "libwlroots-0.20-dev"],
                      subprocess.DEVNULL)]


def test_install_runs_pkexec_only_when_asked():
    calls = []

    def run(code, out=""):
        def fake(argv, **kw):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, code, out, "")
        return fake

    assert source.install(FEDORA, [], run=run(0)) == "" and calls == []
    assert source.install(FEDORA, ["pkgconfig(x)"], run=run(0, "done")) == "done"
    assert calls == [["pkexec", "dnf", "install", "-y", "pkgconfig(x)"]]
    with pytest.raises(source.SourceError, match="Not authorized"):
        source.install(ARCH, ["x"], run=run(126))
    with pytest.raises(source.SourceError, match="failed"):
        source.install(ARCH, ["x"], run=run(1, "error: target not found: x"))


def test_backends(monkeypatch):
    monkeypatch.setattr(testdrive, "nix_available", lambda: True)
    monkeypatch.setattr(testdrive, "is_nixos", lambda: True)
    monkeypatch.setattr(source, "detect_distro", lambda release=None: ARCH)
    assert testdrive.backends() == ["nix"]  # NixOS builds with Nix only
    monkeypatch.setattr(testdrive, "is_nixos", lambda: False)
    assert testdrive.backends() == ["nix", "source"]  # both: the page offers the choice
    monkeypatch.setattr(testdrive, "nix_available", lambda: False)
    assert testdrive.backends() == ["source"]
    monkeypatch.setattr(source, "detect_distro", lambda release=None: None)
    assert testdrive.backends() == []


# --------------------------------------------------------------------------- fetching and building


def git(*args, cwd=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    """A local repository standing in for GitHub: two commits."""
    repo = tmp_path / "upstream"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    (repo / "meson.build").write_text("project('umbriel', 'cpp')\ndependency('old')\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "one", cwd=repo)
    first = git("rev-parse", "HEAD", cwd=repo)
    (repo / "meson.build").write_text("project('umbriel', 'cpp')\ndependency('new')\n")
    (repo / "meson_options.txt").write_text("option('tests', type: 'feature')\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "two", cwd=repo)
    monkeypatch.setattr(source, "REPO_URL", f"file://{repo}")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    return repo, first, git("rev-parse", "HEAD", cwd=repo)


def test_fetch_tree(tmp_path, upstream):
    repo, first, second = upstream
    clone = tmp_path / "builds" / "src"
    with (tmp_path / "log").open("wb") as log:
        source.fetch_tree(clone, first, tmp_path / "a", log)
        source.fetch_tree(clone, second, tmp_path / "b", log)  # the clone is reused
    assert (clone / "HEAD").is_file() and git("config", "remote.origin.promisor", cwd=clone) == "true"
    assert "dependency('old')" in (tmp_path / "a" / "meson.build").read_text()
    assert "dependency('new')" in (tmp_path / "b" / "meson.build").read_text()
    assert not (tmp_path / "a" / ".git").exists()  # exactly the tree, nothing of the repository
    assert "clone --bare --quiet --filter=blob:none" in (tmp_path / "log").read_text()
    with (tmp_path / "log").open("wb") as log, pytest.raises(source.SourceError):
        source.fetch_tree(clone, "f" * 40, tmp_path / "c", log)


FAKE_MESON = """\
#!/bin/sh
# stand-in for meson: setup makes obj, install puts an umbriel into --prefix
case $1 in
  setup) mkdir -p "$2"; for a; do case $a in --prefix=*) echo "${a#--prefix=}" > "$2/prefix";; esac; done
         printf '%s\\n' "$@" > "$2/setup-args" ;;
  compile) [ -n "${FAKE_MESON_FAIL:-}" ] && { echo "error: compile failed" >&2; exit 1; }
           [ -n "${FAKE_MESON_SLOW:-}" ] && sleep 30 ; echo "[1/1] compiling" ;;
  install) p=$(cat "$3/prefix"); mkdir -p "$p/bin" "$p/share/umbriel"
           printf '#!/bin/sh\\necho umbriel 0.1.0\\n' > "$p/bin/umbriel"; chmod +x "$p/bin/umbriel" ;;
esac
"""


@pytest.fixture
def fake_meson(tmp_path, monkeypatch):
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    (bindir / "meson").write_text(FAKE_MESON)
    (bindir / "meson").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return bindir


def source_build(tmp_path, monkeypatch, *, problems=(), name="753") -> testdrive.Build:
    """prepare_build of a source build with a local tree instead of GitHub."""
    def fetch(repo, sha, dest, log, *, pr="", **_kw):
        dest.mkdir(parents=True)
        (dest / "meson.build").write_text("project('umbriel', 'cpp')\ndependency('wlroots-0.20')\n")
        (dest / "meson_options.txt").write_text("option('tests', type: 'feature')\n")
        log.write(b"$ git archive\n")

    monkeypatch.setattr(source, "fetch_tree", fetch)
    monkeypatch.setattr(source, "check", lambda reqs: list(problems))
    monkeypatch.setattr(source, "detect_distro", lambda release=None: ARCH)
    cfg = tmp_path / "cfg" / "config.toml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text('[general]\nautostart = ["mako"]\n')
    return testdrive.prepare_build(Ref("pr", name), SHA, Meta(title="t"), cfg, "source")


def test_missing_dependencies_before_anything_is_built(tmp_path, monkeypatch):
    missing = [Problem(Requirement(("wlroots-0.20",), "module", (">=0.20.1",))),
               Problem(Requirement(("libdrm",), "module", (">=2.4.129",)), "2.4.120")]
    with pytest.raises(testdrive.MissingDependencies) as info:
        source_build(tmp_path, monkeypatch, problems=missing)
    assert info.value.distro == ARCH and info.value.packages() == (["wlroots0.20", "libdrm"], [])
    assert "wlroots-0.20 (>=0.20.1): not installed" in str(info.value)
    assert not (testdrive.builds_dir() / f"pr-753-{SHA[:7]}").exists()  # nothing left behind
    info.value.distro = None  # an unsupported system: only the names
    assert info.value.packages() == ([], ["wlroots-0.20", "libdrm"])


def test_git_is_checked_before_fetching(tmp_path, monkeypatch):
    monkeypatch.setattr(source, "detect_distro", lambda release=None: FEDORA)
    monkeypatch.setattr(source, "check", lambda reqs: [Problem(r) for r in reqs if r.name in ("git", "ninja")])
    monkeypatch.setattr(source, "fetch_tree", lambda *a, **k: pytest.fail("fetched without git"))
    with pytest.raises(testdrive.MissingDependencies) as info:
        testdrive.prepare_build(Ref("branch", "main"), SHA, Meta(), tmp_path / "config.toml", "source")
    assert [p.requirement.name for p in info.value.problems] == ["git"]


def test_build_script(tmp_path):
    text = source.build_script(build_dir=tmp_path / "my builds" / "pr-1", prefix=tmp_path / "my builds" / "pr-1" /
                               "prefix", build_id="pr-1", sha=SHA, tests_option=True)
    assert text.startswith("#!/bin/sh\n") and "set -eu\n" in text
    quoted = shlex.quote(f"--prefix={tmp_path / 'my builds' / 'pr-1' / 'prefix'}")
    assert f"run meson setup obj source --buildtype=release {quoted} -Dtests=disabled\n" in text
    assert "run meson install -C obj --no-rebuild\nrun rm -rf obj source\n: > .built\n" in text
    old = source.build_script(build_dir=tmp_path, prefix=tmp_path / "p", build_id="x", sha=SHA, tests_option=False)
    assert "-Dtests" not in old  # an older commit without the option


def test_source_build_succeeds(tmp_path, monkeypatch, fake_meson):
    build = source_build(tmp_path, monkeypatch)
    assert build.backend == "source" and build.build_script.is_file() and build.source_dir.is_dir()
    assert build.config.is_file()
    proc = testdrive.BuildProcess(build)
    proc.start()
    assert build.running()
    assert proc.wait(30) == "ok"
    again = testdrive.get_build(build.id)
    assert again.status == "ok" and again.backend == "source" and again.store_path == ""
    assert again.binary == build.path / "prefix" / "bin" / "umbriel" and os.access(again.binary, os.X_OK)
    assert again.size() > 0
    assert not (build.path / "obj").exists() and not build.source_dir.exists()  # removed after success
    args = (build.path / "prefix" / "share").parent
    assert args == build.prefix  # meson got the build's own, final prefix
    log = build.log_path.read_text()
    assert "$ git archive" in log and "$ meson setup obj source --buildtype=release" in log
    assert "-Dtests=disabled" in log and "$ meson install -C obj --no-rebuild" in log
    # the start script runs the Umbriel of the prefix (there is no result/bin/umbriel)
    assert f" {shlex.quote(str(build.prefix / 'bin' / 'umbriel'))} -c " in build.start_command()
    assert build.start_script.is_file()
    # its test session: UmbrielMod edits for it as for a Nix build
    monkeypatch.setenv(testdrive.SESSION_ENV, str(build.path))
    assert testdrive.session_build().id == build.id


def test_source_build_fails_and_keeps_its_log(tmp_path, monkeypatch, fake_meson):
    monkeypatch.setenv("FAKE_MESON_FAIL", "1")
    build = source_build(tmp_path, monkeypatch)
    proc = testdrive.BuildProcess(build)
    proc.start()
    assert proc.wait(30) == "failed"
    assert "error: compile failed" in build.log_path.read_text()
    assert (build.path / "obj").is_dir() and not build.start_script.exists()
    # building again starts over
    monkeypatch.delenv("FAKE_MESON_FAIL")
    again = source_build(tmp_path, monkeypatch)
    assert again.status == "building" and not (again.path / "obj").exists()


def test_source_build_cancel_and_refresh(tmp_path, monkeypatch, fake_meson):
    monkeypatch.setenv("FAKE_MESON_SLOW", "1")
    build = source_build(tmp_path, monkeypatch)
    proc = testdrive.BuildProcess(build)
    proc.start()
    # another UmbrielMod finds it running by its process
    other = testdrive.get_build(build.id)
    assert other.running() and not other.refresh()
    proc.cancel(grace=2)
    assert build.status == "cancelled" and not build.running()
    # a build whose shell is gone (closed app, restart) is settled by its mark
    stale = source_build(tmp_path, monkeypatch, name="754")
    stale.pid = 999_999_999
    stale.save()
    assert testdrive.get_build(stale.id).refresh() and testdrive.get_build(stale.id).status == "failed"


def test_old_build_json_is_a_nix_build(tmp_path):
    build = testdrive.Build.from_json({"id": "pr-1-abc", "kind": "pr", "ref": "1", "sha": SHA})
    assert build.backend == "nix" and build.binary == build.result / "bin" / "umbriel"
    bad = testdrive.Build.from_json({"id": "pr-1-abc", "kind": "pr", "ref": "1", "sha": SHA, "backend": "apt"})
    assert bad.backend == "nix"


# --------------------------------------------------------------------------- login-screen entries


@pytest.mark.parametrize("arg, quoted", [
    ("/home/me/.local/share/umbrielmod/builds/pr-1/start", "/home/me/.local/share/umbrielmod/builds/pr-1/start"),
    ("/home/my name/start", '"/home/my name/start"'),
    ('/a"b/$x`y`\\z', '"/a\\"b/\\$x\\`y\\`\\\\z"'),
    ("/100%/start", "/100%%/start"),
])
def test_exec_quote(arg, quoted):
    assert source.exec_quote(arg) == quoted


def test_entry_text_parses_back(tmp_path):
    """GLib, as display managers do, reads exactly the path and the name back."""
    gi = pytest.importorskip("gi")
    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    script = tmp_path / 'my "odd" $HOME\\dir 100%' / "start"
    name = "Umbriel (test: feat\nx 1a2b3c4)"
    text = source.entry_text(name=name, comment="c", start_script=script, build_dir=script.parent)
    kf = GLib.KeyFile()
    kf.load_from_data(text, len(text.encode()), GLib.KeyFileFlags.NONE)
    assert kf.get_string("Desktop Entry", "Name") == name
    exec_ = kf.get_string("Desktop Entry", "Exec")
    ok, argv = GLib.shell_parse_argv(exec_.replace("%%", "%"))
    assert ok and argv == [str(script)]
    assert kf.get_string("Desktop Entry", source.ENTRY_KEY) == str(script.parent)
    assert kf.get_string("Desktop Entry", "Type") == "Application"
    path = tmp_path / "e.desktop"
    path.write_text(text)
    assert source.entry_build(path) == str(script.parent)


def built_source(tmp_path, monkeypatch, fake_meson, name="753") -> testdrive.Build:
    build = source_build(tmp_path, monkeypatch, name=name)
    proc = testdrive.BuildProcess(build)
    proc.start()
    assert proc.wait(30) == "ok"
    return testdrive.get_build(build.id)


def test_session_entry_add_and_remove(tmp_path, monkeypatch, fake_meson, sessions):
    build = built_source(tmp_path, monkeypatch, fake_meson)
    system = (sessions / "umbriel.desktop").read_text()
    path = testdrive.add_session_entry(build)
    assert path == sessions / f"umbriel-test-{os.getuid()}-{build.id}.desktop"
    text = path.read_text()
    assert f"Name=Umbriel (test: PR #753 0123456, {testdrive.user_name()})\n" in text
    assert f"Exec={build.start_script}\n" in text and "DesktopNames=Umbriel\n" in text
    assert oct(path.stat().st_mode & 0o777) == "0o644"
    assert testdrive.has_session_entry(build) and testdrive.get_build(build.id).session_entry == str(path)
    assert testdrive.orphaned_entries() == []
    testdrive.remove_session_entry(build)
    assert not path.exists() and testdrive.get_build(build.id).session_entry == ""
    # removing a build removes its entry; the system's own entry is never touched
    testdrive.add_session_entry(build)
    testdrive.remove_build(build)
    assert not path.exists() and not build.path.exists()
    assert sorted(p.name for p in sessions.iterdir()) == ["umbriel.desktop"]
    assert (sessions / "umbriel.desktop").read_text() == system


def test_session_entry_with_pkexec(tmp_path, monkeypatch, fake_meson, sessions):
    """Where the directory is not writable (as /usr/share): pkexec, with
    exactly install for writing and rm for removing."""
    build = built_source(tmp_path, monkeypatch, fake_meson)
    calls = []

    def fake_pkexec(argv, **kw):
        calls.append(argv)
        if argv[1] == "install":  # what root would do
            Path(argv[-1]).write_text(Path(argv[-2]).read_text())
        elif argv[1] == "rm":
            for p in argv[4:]:
                Path(p).unlink()
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(source.os, "access", lambda p, mode: False if Path(p) == sessions else os.path.exists(p))
    path = testdrive.add_session_entry(build, run=fake_pkexec)
    staging = build.path / ".session-entry.desktop"
    assert calls == [["pkexec", "install", "-D", "-m", "0644", "-T", str(staging), str(path)]]
    assert path.is_file() and not staging.exists()
    testdrive.remove_session_entry(build, run=fake_pkexec)
    assert calls[-1] == ["pkexec", "rm", "-f", "--", str(path)] and not path.exists()


def test_session_entry_not_authorized_keeps_the_build(tmp_path, monkeypatch, fake_meson, sessions):
    build = built_source(tmp_path, monkeypatch, fake_meson)
    testdrive.add_session_entry(build)
    monkeypatch.setattr(source.os, "access", lambda p, mode: False if Path(p) == sessions else os.path.exists(p))

    def dismissed(argv, **kw):
        return subprocess.CompletedProcess(argv, 126, "", "Error executing command as another user: Not authorized")

    with pytest.raises(TestDriveError, match="Not authorized"):
        testdrive.remove_session_entry(build, run=dismissed)
    monkeypatch.setattr(source.subprocess, "run", dismissed)
    with pytest.raises(TestDriveError, match="Not authorized"):
        testdrive.remove_build(build)
    assert build.path.is_dir() and testdrive.has_session_entry(build)  # nothing half done


def test_only_own_entries_are_removed(sessions):
    for name in ("umbriel.desktop", "sway.desktop", "umbriel-test-x.desktop.bak", "umbriel-test-../x.desktop"):
        with pytest.raises(source.SourceError):
            source.remove_entries([sessions / name])
    with pytest.raises(source.SourceError):
        source.remove_entries([sessions.parent / "umbriel-test-x.desktop"])
    assert (sessions / "umbriel.desktop").is_file()


def test_orphaned_entries(tmp_path, monkeypatch, fake_meson, sessions):
    kept = built_source(tmp_path, monkeypatch, fake_meson)
    gone = built_source(tmp_path, monkeypatch, fake_meson, name="754")
    testdrive.add_session_entry(kept)
    orphan = testdrive.add_session_entry(gone)
    testdrive._remove_tree(gone.path)  # removed by hand, entry left
    # another user's entry and a foreign file are no business of this user
    other = sessions / f"umbriel-test-{os.getuid() + 1}-{kept.id}.desktop"  # same build id, another user
    other.write_text(source.entry_text(name="n", comment="c", start_script=Path("/home/other/start"),
                                       build_dir=Path(f"/home/other/.local/share/umbrielmod/builds/{kept.id}")))
    (sessions / "umbriel-test-foreign.desktop").write_text("[Desktop Entry]\nName=x\nExec=x\n")
    assert testdrive.orphaned_entries() == [orphan]
    testdrive.remove_orphaned_entries([orphan])
    assert not orphan.exists() and other.exists() and testdrive.has_session_entry(kept)
    assert testdrive.orphaned_entries() == []


def test_a_hanging_fetch_can_be_stopped(tmp_path, monkeypatch):
    """The server accepts the connection and never answers."""
    clone = tmp_path / "builds" / "src"
    with socket.create_server(("127.0.0.1", 0)) as server, (tmp_path / "log").open("wb") as log:
        monkeypatch.setattr(source, "REPO_URL", f"git://127.0.0.1:{server.getsockname()[1]}/umbriel")
        stop = source.Stopper()
        threading.Timer(0.5, stop.stop).start()
        began = time.monotonic()
        with pytest.raises(source.Stopped):
            source.fetch_tree(clone, SHA, tmp_path / "a", log, stop=stop)
        assert 0.4 < time.monotonic() - began < 10
        with pytest.raises(source.Stopped):  # stopped before the next command starts
            source.fetch_tree(clone, SHA, tmp_path / "a", log, stop=stop)
    assert not (clone / "HEAD").exists()  # no half a clone that the next build takes for a whole one


def test_stopping_while_the_source_is_unpacked(tmp_path, monkeypatch, upstream):
    _repo, first, _second = upstream
    clone = tmp_path / "builds" / "src"
    with (tmp_path / "log").open("wb") as log:
        source.fetch_tree(clone, first, tmp_path / "a", log)
        real = shutil.which("git")
        slow = tmp_path / "slow" / "git"
        slow.parent.mkdir()
        slow.write_text(f'#!/bin/sh\ncase "$*" in *archive*) sleep 60;; esac\nexec {real} "$@"\n')
        slow.chmod(0o755)
        monkeypatch.setitem(source._GIT_ENV, "PATH", f"{slow.parent}:{os.environ['PATH']}")
        monkeypatch.setenv("PATH", f"{slow.parent}:{os.environ['PATH']}")
        stop = source.Stopper()
        threading.Timer(0.5, stop.stop).start()
        began = time.monotonic()
        with pytest.raises(source.Stopped):
            source.fetch_tree(clone, first, tmp_path / "b", log, stop=stop)
        assert time.monotonic() - began < 10


def test_a_stopped_preparation_leaves_nothing(tmp_path, monkeypatch):
    stop = source.Stopper()
    monkeypatch.setattr(testdrive, "copy_config", lambda *_a: stop.stop())
    with pytest.raises(source.Stopped):
        testdrive.prepare_build(Ref("pr", "753"), SHA, Meta(), tmp_path / "config.toml", "nix", stop=stop)
    assert testdrive.list_builds() == []
