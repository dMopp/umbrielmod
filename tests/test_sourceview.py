"""GtkSourceView is optional: without it the raw editor falls back to Gtk.TextView.

The widgets themselves are checked on a private Broadway display
(``raw_sourceview`` and ``raw_fallback`` in tests/test_gtk_smoke.py); these
tests need no display.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.gtk

ROOT = Path(__file__).resolve().parent.parent

# GtkSourceView 5 missing, the way PyGObject reports it: no typelib (ValueError) or no gi.repository module
MISSING = """
import gi
real = gi.require_version
def require_version(namespace, version):
    if namespace == "GtkSource":
        raise {error}("Namespace GtkSource not available")
    return real(namespace, version)
gi.require_version = require_version
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk
from umbrielmod import sourceview
assert not sourceview.available() and sourceview.GtkSource is None
buffer = sourceview.new_buffer()
assert type(buffer) is Gtk.TextBuffer and buffer.get_enable_undo()
print("fallback ok")
"""


def _run(code: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k not in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY", "BROADWAY_DISPLAY")}  # never the session's
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    return subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


@pytest.mark.parametrize("error", ["ValueError", "ImportError"])
def test_without_gtksourceview_the_plain_buffer(error):
    proc = _run(MISSING.format(error=error))
    assert proc.returncode == 0 and "fallback ok" in proc.stdout, proc.stderr[-2000:]


def test_gtksourceview_language_and_schemes():
    """The TOML language and the light and dark schemes the raw editor uses exist."""
    proc = _run("""
from umbrielmod import sourceview
if not sourceview.available():
    print("missing")
    raise SystemExit
sourceview._init()
language = sourceview.GtkSource.LanguageManager.get_default().get_language(sourceview.LANGUAGE)
assert language is not None and language.get_id() == "toml"
assert sourceview.scheme_for(False).get_id() == "Adwaita", sourceview.scheme_for(False).get_id()
assert sourceview.scheme_for(True).get_id() == "Adwaita-dark", sourceview.scheme_for(True).get_id()
print("ok")
""")
    assert proc.returncode == 0, proc.stderr[-2000:]
    if "missing" in proc.stdout:
        if os.environ.get("UMBRIELMOD_REQUIRE_GTK_SMOKE") == "1":  # CI installs it
            pytest.fail("GtkSourceView 5 is not installed (UMBRIELMOD_REQUIRE_GTK_SMOKE=1)")
        pytest.skip("needs GtkSourceView 5")
    assert "ok" in proc.stdout


def test_raw_editor_uses_only_the_helper():
    """The raw editor gets its buffer and view from umbrielmod.sourceview, so the fallback covers it."""
    source = (ROOT / "umbrielmod" / "pages" / "raw.py").read_text()
    assert "sourceview.new_buffer()" in source and "sourceview.new_view(" in source
    assert "Gtk.TextBuffer(" not in source and "Gtk.TextView(" not in source
