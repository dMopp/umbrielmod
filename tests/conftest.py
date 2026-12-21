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
