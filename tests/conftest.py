"""Shared test setup.

Most tests only need the backend (tomlkit, the standard library). Tests that
import GTK code are marked ``gtk``; without PyGObject, GTK 4 or libadwaita they
are skipped instead of failing, so the backend can be tested anywhere.

Tests never reach the compositor of the session they run in: the ``umbriel``
command finds it through ``UMBRIEL_SOCKET``, else through
``$XDG_RUNTIME_DIR/umbriel-$WAYLAND_DISPLAY.sock``. Both are removed here, before
any test or child process starts, so even a test that forgets to replace an
``umbriel msg``/``config set``/``config-replace`` call cannot change the running
session. Tests that need a compositor start their own. Variables of an
UmbrielMod launcher or test session (``UMBRIELMOD_EXE``,
``UMBRIELMOD_TEST_BUILD`` …) are removed too.

Nor do they write to the home directory: every test gets its own
``XDG_CONFIG_HOME``, ``XDG_STATE_HOME``, ``XDG_CACHE_HOME`` and
``XDG_DATA_HOME`` below its ``tmp_path``, so a save that makes a backup or a
changed setting never lands in ``~/.local/state/umbrielmod`` or
``~/.config/umbrielmod``; ``HOME`` itself is a directory below ``tmp_path``
too (the Test Drive links each build's start script into it). In the Nix build the home directory is not even
writable (``/homeless-shelter``). Modules that need these directories at a
known place still set them themselves.

Nothing runs as root either: ``pkexec``, ``sudo``, ``doas`` and ``run0`` are
stand-ins that fail the test (the Umbriel Test Drive installs packages and
writes login-screen entries with pkexec; its tests pass stand-ins instead).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

SESSION_VARIABLES = ("UMBRIEL_SOCKET", "WAYLAND_DISPLAY", "WAYLAND_SOCKET",
                     # what a launcher or an Umbriel Test Drive session sets for UmbrielMod
                     "UMBRIELMOD_EXE", "UMBRIELMOD_LAUNCHER", "UMBRIELMOD_TEST_BUILD", "UMBRIELMOD_AUTOSTARTED")
for _name in SESSION_VARIABLES:
    os.environ.pop(_name, None)


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
    except (ImportError, ValueError):
        return False
    return True


HAS_GTK = _gtk_available()

XDG_DIRECTORIES = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")


@pytest.fixture(autouse=True)
def _own_xdg_directories(tmp_path, monkeypatch):
    """Point the XDG base directories and the home directory of each test (and
    its child processes) into ``tmp_path``."""
    for name in XDG_DIRECTORIES:
        monkeypatch.setenv(name, str(tmp_path / "xdg" / name.lower()))
    home = tmp_path / "home"  # the Test Drive links start scripts into it
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))


PRIVILEGED = ("pkexec", "sudo", "doas", "run0")


@pytest.fixture(autouse=True)
def _never_root(tmp_path, monkeypatch):
    """No test may run anything as root (installing packages, writing a
    login-screen entry): stand-ins for pkexec, sudo, doas and run0 come first
    on ``PATH`` (also for child processes), fail and leave a mark that fails the test."""
    bindir = tmp_path / "never-root"
    bindir.mkdir()
    mark = tmp_path / "never-root.called"
    for name in PRIVILEGED:
        path = bindir / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{mark}"\necho "{name} must not run in tests" >&2\nexit 99\n')
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    yield
    assert not mark.exists(), f"a test ran a privileged command: {mark.read_text()}"


def pytest_collection_modifyitems(config, items):
    if HAS_GTK:
        return
    skip = pytest.mark.skip(reason="needs PyGObject with GTK 4 and libadwaita")
    for item in items:
        if "gtk" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def isolated_umbriel(tmp_path, monkeypatch):
    """The installed Umbriel, headless, with its own runtime directory, config and
    socket; nothing of the desktop session is passed on (as Umbriel's own tests do)."""
    binary = shutil.which("umbriel")
    if binary is None:
        pytest.skip("needs the umbriel binary")
    # short: the socket path must fit into sockaddr_un (108 bytes), pytest's tmp_path may not
    runtime = Path(tempfile.mkdtemp(prefix="umb-"))
    config = tmp_path / "config" / "umbriel" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[general]\nxwayland = false\nshow_cheatsheet = false\nautostart = []\n\n'
                      '[animation]\nenabled = false\n\n[layout]\ngap = 4\n')
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "XDG_RUNTIME_DIR": str(runtime), "XDG_CONFIG_HOME": str(tmp_path / "config"),
           "XDG_STATE_HOME": str(tmp_path / "state"), "XDG_CACHE_HOME": str(tmp_path / "cache"),
           "WLR_BACKENDS": "headless", "WLR_HEADLESS_OUTPUTS": "1", "WLR_RENDERER": "pixman",
           "LIBSEAT_BACKEND": "noop",
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/no-session-bus",
           "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={runtime}/no-system-bus"}
    log = tmp_path / "umbriel.log"
    with log.open("wb") as out:
        proc = subprocess.Popen([binary, "-c", str(config)], env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 15
        while not (socks := list(runtime.glob("umbriel-*.sock"))):
            assert proc.poll() is None and time.monotonic() < deadline, log.read_text(errors="replace")[-2000:]
            time.sleep(0.05)
        sock = str(socks[0])
        while True:  # listening, not only bound
            try:
                with socket.socket(socket.AF_UNIX) as s:
                    s.connect(sock)
                break
            except OSError:
                assert time.monotonic() < deadline, log.read_text(errors="replace")[-2000:]
                time.sleep(0.05)
        monkeypatch.setenv("UMBRIEL_SOCKET", sock)
        yield sock
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        shutil.rmtree(runtime, ignore_errors=True)
