"""Shared test setup.

Most tests only need the backend (tomlkit, the standard library). Tests that
import GTK code are marked ``gtk``; without PyGObject, GTK 4 or libadwaita they
are skipped instead of failing, so the backend can be tested anywhere.
"""

from __future__ import annotations

import pytest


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


@pytest.fixture(autouse=True)
def _no_session_compositor(monkeypatch):
    """No test reaches the IPC socket of the compositor running the desktop session
    (``umbriel.socket_path()`` finds it through these variables)."""
    for var in ("UMBRIEL_SOCKET", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(var, raising=False)


def pytest_collection_modifyitems(config, items):
    if HAS_GTK:
        return
    skip = pytest.mark.skip(reason="needs PyGObject with GTK 4 and libadwaita")
    for item in items:
        if "gtk" in item.keywords:
            item.add_marker(skip)
