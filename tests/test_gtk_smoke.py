"""Real GTK widgets, never shown: the raw editor keeps typed text until it is applied.

Needs a display. Without one (CI) the module is skipped; headless it runs on
Broadway::

    gtk4-broadwayd :7 &
    env -u WAYLAND_DISPLAY -u DISPLAY GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 python -m pytest tests/test_gtk_smoke.py
"""

from pathlib import Path

import pytest
from gi.repository import Adw, Gdk, Gtk

# init_check() can report success without a display; widgets would then crash
if not Gtk.init_check() or Gdk.Display.get_default() is None:
    pytest.skip("no display for GTK", allow_module_level=True)
Adw.init()

from umbrielmod.config import Config  # noqa: E402
from umbrielmod.context import AppContext  # noqa: E402
from umbrielmod.pages.raw import RawPage  # noqa: E402

MAIN = '[general]\nautostart = ["kitty"]\n\n[include]\nfiles = ["extra.toml"]\n'
EXTRA = '[colors]\nbackground = "#282828FF"\n'


@pytest.fixture
def page(tmp_path: Path):
    (tmp_path / "config.toml").write_text(MAIN)
    (tmp_path / "extra.toml").write_text(EXTRA)
    ctx = AppContext(Config(tmp_path / "config.toml"), None, None)
    ctx.toast = lambda message: None
    notified = []
    page = RawPage(ctx, lambda: notified.append(page.pending))
    page.notified = notified
    return page


def test_typed_text_is_pending_until_applied(page):
    cfg = page.ctx.cfg
    page.buffer.set_text(MAIN.replace("kitty", "foot"))
    assert page.pending and page.notified == [True]
    assert page.pending_file() is cfg.main and not cfg.dirty

    page.refresh()  # e.g. after undo elsewhere: the typed text stays
    assert page.pending and '"foot"' in page._text()

    page.buffer.set_text("[general\n")
    ok, message = page.apply()
    assert not ok and "TOML" in message and page.pending

    page.buffer.set_text(MAIN.replace("kitty", "foot"))
    assert page.apply() == (True, "")
    assert not page.pending and cfg.dirty and cfg.main.get(("general", "autostart")) == ["foot"]


def test_switching_the_file_asks_before_dropping_text(page):
    asked = []
    page.confirm_pending = lambda go, cancel=None: asked.append(go)
    page.buffer.set_text("typed")
    page.files.set_selected(1)
    # still the edited file with the typed text, until the user decided
    assert asked and page.files.get_selected() == 0 and page._text() == "typed"
    page.discard()
    asked[0]()
    assert page.files.get_selected() == 1 and page._text() == EXTRA and not page.pending
    assert page.notified == [True, False]


def test_discard_shows_the_file_again(page):
    page.buffer.set_text("typed")
    page.discard()
    assert not page.pending and page._text() == MAIN
