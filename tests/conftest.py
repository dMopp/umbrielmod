"""Shared test setup.

Most tests only need the backend (tomlkit, the standard library). Tests that
import GTK code are marked ``gtk``; without PyGObject, GTK 4 or libadwaita they
are skipped instead of failing, so the backend can be tested anywhere.

Tests never reach the compositor of the session they run in: the ``umbriel``
command finds it through ``UMBRIEL_SOCKET``, else through
``$XDG_RUNTIME_DIR/umbriel-$WAYLAND_DISPLAY.sock``. Both are removed here, before
any test or child process starts, so even a test that forgets to replace an
``umbriel msg``/``config set``/``config-replace`` call cannot change the running
session. Tests that need a compositor start their own.
"""

from __future__ import annotations

import os

import pytest

SESSION_VARIABLES = ("UMBRIEL_SOCKET", "WAYLAND_DISPLAY", "WAYLAND_SOCKET")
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


def pytest_collection_modifyitems(config, items):
    if HAS_GTK:
        return
    skip = pytest.mark.skip(reason="needs PyGObject with GTK 4 and libadwaita")
    for item in items:
        if "gtk" in item.keywords:
            item.add_marker(skip)
