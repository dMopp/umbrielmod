"""GTK checks run by test_gtk_smoke.py in a child process on its own Broadway display.

Usage: python tests/_gtk_smoke_child.py <check> <work dir>
Exit codes: 0 passed, 1 failed (assertion), 3 not on an isolated Broadway
display, 77 skipped (a needed tool is missing).
"""

from __future__ import annotations

import faulthandler
import os
import re
import shutil
import sys
import time
import tomllib
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

SKIP = 77

MAIN = '[general]\nautostart = ["kitty"]\n\n[include]\nfiles = ["extra.toml"]\n'
EXTRA = '[colors]\nbackground = "#282828FF"\n'
BINDS = '[general]\nautostart = ["kitty"]\n\n[keybinds]\n"Mod+X" = { action = "spawn foot", release = "spawn notify-send up" }\n'


def spin(ms: int = 150) -> None:
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, lambda: loop.quit() or False)
    loop.run()


def raw_page(work: Path):
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.pages.raw import RawPage

    (work / "config.toml").write_text(MAIN)
    (work / "extra.toml").write_text(EXTRA)
    ctx = AppContext(Config(work / "config.toml"), None, None)
    ctx.toast = lambda message: None
    notified: list[bool] = []
    page = RawPage(ctx, lambda: notified.append(page.pending))
    return page, notified


def check_raw_pending(work: Path) -> None:
    page, notified = raw_page(work)
    cfg = page.ctx.cfg
    page.buffer.set_text(MAIN.replace("kitty", "foot"))
    assert page.pending and notified == [True]
    assert page.pending_file() is cfg.main and not cfg.dirty
    page.refresh()  # e.g. after undo elsewhere: the typed text stays
    assert page.pending and '"foot"' in page._text()
    page.buffer.set_text("[general\n")
    ok, message = page.apply()
    assert not ok and "TOML" in message and page.pending
    assert cfg.undo_stack == [] and cfg.redo_stack == []  # no undo step for text that did not apply
    page.buffer.set_text(MAIN.replace("kitty", "foot"))
    assert page.apply() == (True, "")
    assert not page.pending and cfg.dirty and cfg.main.get(("general", "autostart")) == ["foot"]


def check_raw_file_switch(work: Path) -> None:
    page, notified = raw_page(work)
    asked = []
    page.confirm_pending = lambda go, cancel=None: asked.append(go)
    page.buffer.set_text("typed")
    page.files.set_selected(1)
    # still the edited file with the typed text, until the user decided
    assert asked and page.files.get_selected() == 0 and page._text() == "typed"
    page.discard()
    asked[0]()
    assert page.files.get_selected() == 1 and page._text() == EXTRA and not page.pending
    assert notified == [True, False]


def check_raw_discard(work: Path) -> None:
    page, _notified = raw_page(work)
    page.buffer.set_text("typed")
    page.discard()
    assert not page.pending and page._text() == MAIN


def exercise_raw(page) -> None:
    """Search, Umbriel's findings, undo and “Apply”: the same with GtkSourceView and without."""
    from umbrielmod.diagnostics import Diagnostics, Located
    from umbrielmod.umbriel import Diagnostic

    buf = page.buffer
    text = '[general]\na = "x"\nb = "x"\nc = "X"\n'
    buf.set_text(text)
    assert page.pending
    buf.place_cursor(buf.get_start_iter())

    def tagged(offset: int, tag) -> bool:
        return buf.get_iter_at_offset(offset).has_tag(tag)

    # search: counter, next and previous (wrapping), highlights, match case, Escape
    page.open_search()
    page.search.set_text("x")
    spin(400)  # search-changed comes after a short delay
    assert page.match_label.get_label() == "1 of 3", page.match_label.get_label()
    first = text.index('"x"') + 1
    assert tagged(first, page.match_tag) and tagged(text.index('"X"') + 1, page.match_tag)
    sel = buf.get_selection_bounds()
    assert sel and sel[0].get_offset() == first
    page._step(1)
    assert page.match_label.get_label() == "2 of 3"
    page._step(-1)
    page._step(-1)
    assert page.match_label.get_label() == "3 of 3"
    page.case.set_active(True)
    assert page.match_label.get_label().endswith("of 2") and not tagged(text.index('"X"') + 1, page.match_tag)
    page.case.set_active(False)
    page.search.emit("stop-search")  # Escape
    assert not page.search_bar.get_search_mode() and page.match_label.get_label() == ""
    assert not tagged(first, page.match_tag)

    # Umbriel's findings: the line tinted, underlined from the column, listed, a click goes there
    path = str(page._shown.real_path)
    page.ctx.diagnostics = Diagnostics([Located(Diagnostic("warning", "unknown key general.a", path, 2, 5)),
                                        Located(Diagnostic("error", "bad value", path, 4, 1))])
    page.update_diagnostics()
    line2 = buf.get_iter_at_line(1)[1]
    assert line2.has_tag(page.diag_line_tags["warning"]) and not line2.has_tag(page.diag_tags["warning"])
    assert buf.get_iter_at_line_offset(1, 4)[1].has_tag(page.diag_tags["warning"])
    assert buf.get_iter_at_line(3)[1].has_tag(page.diag_tags["error"])
    assert page.diag_box.get_visible() and page.diag_list.get_row_at_index(1) is not None
    page.goto_item(page.diag_list.get_row_at_index(0).item)
    cursor = buf.get_iter_at_mark(buf.get_insert())
    assert (cursor.get_line(), cursor.get_line_offset()) == (1, 4)
    # syntax highlighting (if any) lies below the search and finding tags, so they stay visible
    if hasattr(buf, "ensure_highlight"):
        buf.ensure_highlight(buf.get_start_iter(), buf.get_end_iter())
    ours = {page.match_tag, *page.diag_tags.values(), *page.diag_line_tags.values()}
    styled: list = []
    buf.get_tag_table().foreach(lambda t: styled.append(t) if t not in ours and (
        t.props.foreground_set or t.props.background_set or t.props.underline_set) else None)
    lowest = min(t.get_priority() for t in ours)
    assert all(t.get_priority() < lowest for t in styled), [(t.props.name, t.get_priority()) for t in styled]
    page.ctx.diagnostics = Diagnostics()
    page.update_diagnostics()
    assert not page.diag_box.get_visible() and not line2.has_tag(page.diag_line_tags["warning"])

    # undo and redo of the buffer
    buf.insert(buf.get_end_iter(), "d = 1\n")
    assert page._text().endswith("d = 1\n") and buf.get_can_undo()
    buf.undo()
    assert page._text() == text and buf.get_can_redo()
    buf.redo()
    assert page._text() == text + "d = 1\n"

    # “Apply” loads the text, exactly as typed
    assert page.apply() == (True, "")
    assert not page.pending and page.ctx.cfg.main.as_string() == text + "d = 1\n"


def check_raw_sourceview(work: Path) -> None:
    """GtkSourceView: TOML highlighting, line numbers, indentation, the scheme follows light and dark."""
    import os

    from umbrielmod import sourceview

    if not sourceview.available():
        assert os.environ.get("UMBRIELMOD_REQUIRE_GTK_SMOKE") != "1", "GtkSourceView 5 is not installed"
        print("SKIP: needs GtkSourceView 5", file=sys.stderr)
        sys.exit(SKIP)
    from gi.repository import GtkSource

    page, _notified = raw_page(work)
    buf, view = page.buffer, page.view
    assert isinstance(buf, GtkSource.Buffer) and isinstance(view, GtkSource.View)
    assert buf.get_language().get_id() == "toml" and buf.get_highlight_syntax()
    assert buf.get_highlight_matching_brackets() and buf.get_enable_undo()
    assert view.get_show_line_numbers() and view.get_highlight_current_line() and view.get_monospace()
    assert view.get_auto_indent() and view.get_indent_on_tab() and view.get_insert_spaces_instead_of_tabs()
    assert view.get_tab_width() == 4 and view.get_indent_width() == 4
    assert page._text() == MAIN  # the file byte for byte, with its final newline
    styles = Adw.StyleManager.get_default()
    for scheme, name in ((Adw.ColorScheme.FORCE_DARK, "Adwaita-dark"), (Adw.ColorScheme.FORCE_LIGHT, "Adwaita"),
                         (Adw.ColorScheme.FORCE_DARK, "Adwaita-dark")):
        styles.set_color_scheme(scheme)
        spin()
        assert buf.get_style_scheme().get_id() == name, (name, buf.get_style_scheme().get_id())
    exercise_raw(page)


def check_raw_fallback(work: Path) -> None:
    """Without GtkSourceView the plain Gtk.TextView, with the same search, findings and undo."""
    from umbrielmod import sourceview

    sourceview.GtkSource = None  # as if GtkSourceView 5 were not installed
    page, _notified = raw_page(work)
    assert type(page.buffer) is Gtk.TextBuffer and type(page.view) is Gtk.TextView
    assert page.buffer.get_enable_undo() and page.view.get_monospace() and page._text() == MAIN
    exercise_raw(page)


def check_main_window(work: Path) -> None:
    """The real main window: stale pages, typed raw text, keybind options, preview lifecycle."""
    if shutil.which("umbriel") is None:  # the schema comes from the umbriel binary
        sys.exit(SKIP)
    from umbrielmod import shaders
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.pages.keybinds import KeybindDialog
    from umbrielmod.pages.preview_window import PreviewWindow
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    cfg_path = work / "cfg" / "config.toml"  # not Umbriel's default path: the preview must refuse it
    cfg_path.parent.mkdir()
    cfg_path.write_text(BINDS)
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    schema = Schema.load()
    ctx = AppContext(Config(cfg_path), schema, Docs.load(schema.revision))
    errors: list[str] = []

    def window(win: MainWindow) -> MainWindow:
        win.error_dialog = lambda heading, message, **_kw: errors.append(message)
        return win

    def go(win: MainWindow, pid: str) -> None:
        win.sidebar.select_row(win._row_of(pid))
        spin()

    def answer(win: MainWindow, response: str) -> None:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        dlg.emit("response", response)
        dlg.force_close()  # a click on the button closes it; emitting the signal does not
        spin()

    win = window(MainWindow(app, ctx))
    win.present()
    spin(400)

    # B1: a change elsewhere reaches the raw editor
    go(win, "raw")
    raw = win._pages["raw"]
    go(win, "layout")
    ctx.set(ctx.cfg.main, ("layout", "gap"), 9)
    assert "raw" in win._stale
    go(win, "raw")
    assert "gap = 9" in raw._text()

    # B2: typed text is unsaved; leaving asks; Save applies it first
    raw.buffer.set_text(raw._text() + "# typed\n")
    spin()
    assert win.act_save.get_enabled() and raw.pending
    go(win, "keybinds")
    assert win.current_page_id() == "raw"
    answer(win, "cancel")
    assert win.current_page_id() == "raw" and raw.pending
    raw.buffer.set_text("[general\n")
    assert not win.save() and errors and cfg_path.read_text() == BINDS
    raw.buffer.set_text(ctx.cfg.main.as_string() + "# typed\n")
    assert win.save() and "# typed" in cfg_path.read_text()
    raw.buffer.set_text(ctx.cfg.main.as_string() + "# applied\n")
    go(win, "keybinds")
    answer(win, "apply")
    assert win.current_page_id() == "keybinds" and "# applied" in ctx.cfg.main.as_string()

    # B2: a language switch rebuilds the window, so it asks first too
    go(win, "raw")
    raw.buffer.set_text(ctx.cfg.main.as_string() + "# language\n")
    win.lookup_action("language").activate(GLib.Variant("s", "en"))
    spin()
    assert MainWindow._current is win
    answer(win, "apply")
    assert MainWindow._current is not win and "# language" in ctx.cfg.main.as_string()
    win = window(MainWindow._current)

    # B3: the dialog keeps `release`
    dialog = KeybindDialog(ctx, "Mod+X", lambda: None)
    dialog.cooldown.set_value(200)
    dialog._save()
    bind = dict(ctx.cfg.main.get(("keybinds", "Mod+X")))
    assert bind.get("release") == "spawn notify-send up" and bind.get("cooldown_ms") == 200, bind
    assert win.save(), errors

    # B13: Umbriel only warns about an unknown key; saving asks, "Save anyway" saves
    ctx.set(ctx.cfg.main, ("general", "umbrielmod_unknown_key"), 1)
    outcome: list[bool] = []
    assert not win.save(outcome.append) and outcome == []
    answer(win, "save")
    assert outcome == [True] and "umbrielmod_unknown_key" in cfg_path.read_text(), (outcome, errors[1:])
    # B5: changed on disk meanwhile: saving asks, "Overwrite" saves
    ctx.delete(ctx.cfg.main, ("general", "umbrielmod_unknown_key"))
    cfg_path.write_text(cfg_path.read_text() + "# elsewhere\n")
    assert not win.save(outcome.append)
    answer(win, "overwrite")
    assert outcome == [True, True] and "umbrielmod_unknown_key" not in cfg_path.read_text(), errors

    # B4/B8: the preview belongs to the app and closes with the main window
    effect_dir = work / "repo" / "border" / "e"
    effect_dir.mkdir(parents=True)
    (effect_dir / "effect.toml").write_text('[effects.preset.e]\nkind = "border"\nshader = "x.glsl"\n')
    (effect_dir / "x.glsl").write_text("//\n")
    preview = PreviewWindow.show(ctx, shaders.load_effect(work / "repo", effect_dir), win)
    spin(400)
    assert preview.get_application() is app and preview.get_transient_for() is win
    assert not preview._start_result[0]  # refused: Umbriel does not run this config
    preview._later(5000, lambda: True)
    win.close()
    spin(300)
    assert preview.closed and PreviewWindow._open is None and preview._timers == set()
    assert app.get_windows() == []
    shown = cfg_path.parent / ".umbrielmod-preview.toml"
    assert not shown.exists()

    # a shown preview survives the new window of a language change, and ends with that one
    from umbrielmod import preview as live
    from umbrielmod import umbriel
    replaced: list[str] = []
    live.is_active = lambda cfg: True
    umbriel.validate = lambda path: (True, "")
    umbriel.config_replace = lambda path: (replaced.append(path), (True, ""))[1]
    umbriel.msg = lambda *words: (True, "")
    type(ctx).live = property(lambda self: True)
    win = window(MainWindow(app, ctx))
    win.present()
    spin()
    preview = PreviewWindow.show(ctx, shaders.load_effect(work / "repo", effect_dir), win)
    spin(400)
    assert preview._start_result[0] and replaced == [str(shown)], (preview._start_result, replaced)
    win.lookup_action("language").activate(GLib.Variant("s", ""))
    spin(300)
    new = window(MainWindow._current)
    assert new is not win and not preview.closed and PreviewWindow._open is preview
    assert replaced == [str(shown)] and shown.exists()
    new.close()
    spin(300)
    assert preview.closed and replaced[1:] == [str(cfg_path)] and not shown.exists(), replaced


OUTPUTS = '[general]\nautostart = ["kitty"]\n\n[output.HDMI-A-1]\nscale = 1.25\n'


def _display_window(work: Path):
    """A window on a configuration with display settings: (window, context, its file, answer)."""
    if shutil.which("umbriel") is None:  # the schema comes from the umbriel binary
        sys.exit(SKIP)
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    umbriel.outputs = lambda: []  # never the session's outputs
    umbriel.check = lambda path: umbriel.Validation([], "")
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text("[output.HDMI-A-1]\nscale = 1.0\n")
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    schema = Schema.load()
    ctx = AppContext(Config(cfg_path), schema, Docs.load(schema.revision))
    win = MainWindow(app, ctx)
    win.toast = ctx.toast = lambda text: None
    win.present()
    spin(400)

    def answer(response: str, heading: str) -> None:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog) and dlg.get_heading() == heading, dlg and dlg.get_heading()
        dlg.emit("response", response)
        dlg.force_close()
        spin(200)

    return win, ctx, cfg_path, answer


SCALE = ("output", "HDMI-A-1", "scale")
KEEP = "Keep these display settings?"


def check_outputs_close(work: Path) -> None:
    """Saving changed display settings while closing asks first; closing without an answer reverts."""
    win, ctx, cfg_path, answer = _display_window(work)
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    ctx.set(ctx.cfg.main, SCALE, 2.0)
    win.close()
    spin()
    dlg = win.get_visible_dialog()
    assert isinstance(dlg, Adw.AlertDialog), dlg
    answer("save", dlg.get_heading())
    assert win in Gtk.Window.list_toplevels() and "scale = 2.0" in cfg_path.read_text()
    win.close()  # the question is open: not answering means revert, then the window goes
    spin(400)
    assert "scale = 1.0" in cfg_path.read_text(), cfg_path.read_text()
    assert win not in Gtk.Window.list_toplevels()


def check_outputs_undo(work: Path) -> None:
    """Display settings changed by undo on another page are asked about after saving, too; an
    open preview ends first, as Umbriel does not read the saved settings meanwhile."""
    from umbrielmod.pages.preview_window import PreviewWindow

    win, ctx, cfg_path, answer = _display_window(work)
    ended: list[bool] = []
    PreviewWindow.close_open = classmethod(lambda cls: ended.append(True))
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    ctx.set(ctx.cfg.main, SCALE, 2.0)
    win.save()
    spin(200)
    assert ended
    answer("keep", KEEP)
    win.sidebar.select_row(win._row_of("general"))
    spin()
    win.lookup_action("undo").activate(None)
    spin()
    assert ctx.cfg.main.get(SCALE) == 1.0
    win.save()
    spin(200)
    assert "scale = 1.0" in cfg_path.read_text()
    answer("revert", KEEP)
    assert "scale = 2.0" in cfg_path.read_text(), cfg_path.read_text()


def check_outputs_profile(work: Path) -> None:
    """Loading a profile with other display settings asks as well, also before the outputs page was shown."""
    from umbrielmod import profiles
    from umbrielmod.profiles_dialog import ProfilesDialog

    win, ctx, cfg_path, answer = _display_window(work)
    profiles.save_current(ctx.cfg, "Base")
    now = "[output.HDMI-A-1]\nscale = 2.0\n"
    cfg_path.write_text(now)
    win.reload(force=True)
    win.lookup_action("profiles").activate(None)
    spin()
    dialog = win.get_visible_dialog()
    assert isinstance(dialog, ProfilesDialog), dialog
    dialog.load(next(p for p in dialog.profiles if p.name == "Base"))
    spin()
    win.get_visible_dialog().buttons["accept"].emit("clicked")
    spin(400)
    assert "scale = 1.0" in cfg_path.read_text()
    answer("revert", KEEP)
    assert cfg_path.read_text() == now, cfg_path.read_text()


def _rows(widget: Gtk.Widget, title: str) -> list:
    """Rows below ``widget`` with this title."""
    out = [widget] if isinstance(widget, Adw.PreferencesRow) and widget.get_title() == title else []
    child = widget.get_first_child()
    while child is not None:
        out += _rows(child, title)
        child = child.get_next_sibling()
    return out


def check_keybind_values(work: Path) -> None:
    """Recording keeps the submap and knows mod_key; a bind that only acts on release can be edited."""
    from umbrielmod.pages.keybinds import KeybindDialog

    win, ctx, _cfg_path, _answer = _display_window(work)
    main = ctx.cfg.main
    ctx.set(main, ("general", "mod_key"), "Alt")
    ctx.set(main, ("keybinds", "submap[resize],Mod+H"), {"release": "submap reset"})
    dlg = KeybindDialog(ctx, "submap[resize],Mod+H", lambda: None)
    dlg.present(win)
    spin()
    rec = dlg.recorder
    mask = Gdk.ModifierType

    def press(key: int, state) -> str:
        rec.button.set_active(True)
        rec.on_key(None, key, 0, state)
        rec.on_key_released(None, key, 0, state)
        spin()
        return dlg.combo.get_text()

    assert press(Gdk.KEY_j, mask.ALT_MASK | mask.SHIFT_MASK) == "submap[resize],Mod+Shift+J"
    assert press(Gdk.KEY_j, mask.SUPER_MASK) == "submap[resize],Super+J"
    assert press(Gdk.KEY_Alt_L, mask(0)) == "submap[resize],Mod"
    assert press(Gdk.KEY_k, mask.ALT_MASK) == "submap[resize],Mod+K"
    dlg.locked.set_active(True)
    dlg._save()
    assert main.get(("keybinds",)) == {
        "submap[resize],Mod+K": {"release": "submap reset", "allow_when_locked": True}}, main.as_string()


def check_option_values(work: Path) -> None:
    """The option picked is the one added, a list starts from its default, a mode written with a
    rounded rate is recognised, and refusals show their reason instead of failing."""
    from umbrielmod import umbriel, widgets
    from umbrielmod.pages.outputs import OutputsPage
    from umbrielmod.pages.schema_page import MapGroup
    from umbrielmod.schema import Option

    win, ctx, _cfg_path, _answer = _display_window(work)
    main = ctx.cfg.main
    toasts: list[str] = []
    ctx.toast = toasts.append

    picked: list[str] = []
    options = [Option(path=f"window_rule[].{name}", type="string") for name in ("home_output", "output")]
    button = widgets.add_option_button(ctx, options, lambda o: picked.append(o.path))
    button._on_pick("output")
    assert picked == ["window_rule[].output"], picked

    opt = Option(path="general.umbrielmod_list", type="string_array", default=["close", "maximize"], has_default=True)
    row = widgets.option_row(ctx, opt, ("general", "umbrielmod_list"))
    assert "close, maximize" in row.get_subtitle(), row.get_subtitle()
    _rows(row, "Add entry")[0].emit("activated")
    assert main.get(("general", "umbrielmod_list")) == ["close", "maximize", ""]

    out = umbriel.Output("HDMI-A-1", modes=[umbriel.Mode(1920, 1080, 59.94), umbriel.Mode(1920, 1080, 50.0)])
    umbriel.outputs = lambda: [out]
    ctx.set(main, ("output", "HDMI-A-1", "mode"), "1920x1080@60")
    page = OutputsPage(ctx)
    modes = page._mode_row(out, "HDMI-A-1")
    assert "59.940" in modes.get_selected_item().get_string(), modes.get_selected_item().get_string()
    ctx.cfg.winner = lambda path: main
    ctx.delete(main, ("output", "HDMI-A-1", "mode"))
    modes.set_selected(0)
    assert toasts and toasts[-1].startswith("Set in "), toasts

    group = MapGroup(ctx, "environment", ("environment",))
    button = group._add_button()
    box = button.get_popover().get_child()
    entry = box.get_first_child()
    entry.set_text("1 not valid")
    entry.emit("activate")
    assert entry.has_css_class("error") and entry.get_tooltip_text()


def check_narrow_window(work: Path) -> None:
    """The window fits a third of a Full HD screen (tiled windows), also with long translations and
    a value locked by an include, and no page makes the others wider."""
    from umbrielmod import i18n
    from umbrielmod.widgets import find_option_row

    i18n.load("de")
    win, ctx, cfg_path, _answer = _display_window(work)
    (cfg_path.parent / "colors.toml").write_text('[colors]\nbackground = "#282828FF"\n')
    cfg_path.write_text('[include]\nfiles = ["colors.toml"]\n\n[[window_rule]]\nmatch = { app_id = "^foot$" }\n')
    ctx.cfg.reload()
    win.refresh_all()

    def width(widget: Gtk.Widget) -> int:
        return widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]

    i = 0
    while (row := win.sidebar.get_row_at_index(i)) is not None:
        i += 1
        if row.get_visible():
            win.sidebar.select_row(row)
            spin(60)
            content = win.content_page.get_child()  # with the header bar
            assert width(content) <= 640, (row.page_id, width(content))
    locked = find_option_row(win._pages["appearance"], ("colors", "background"))
    assert locked.locked  # the widest kind of row was among them
    win.sidebar.select_row(win._row_of("backups"))
    spin(60)
    assert width(win.stack) == width(win._pages["backups"])


def check_unset_values(work: Path) -> None:
    """A number or switch without a known default shows no made-up value while it is not set, and every
    value can be set, the smallest one too."""
    from umbrielmod import widgets
    from umbrielmod.schema import Option

    _win, ctx, _cfg_path, _answer = _display_window(work)
    main = ctx.cfg.main
    path = ("animation", "border", "duration_ms")
    opt = Option(path=".".join(path), type="int", min=1, max=5000)
    group = Adw.PreferencesGroup()
    group.add(widgets.option_row(ctx, opt, path))

    def row() -> Gtk.Widget:
        return widgets.find_option_row(group, path)

    assert not isinstance(row(), Adw.SpinRow) and "Not set" in row().get_subtitle(), row().get_subtitle()
    button = next(w for w in descendants(row()) if isinstance(w, Gtk.Button) and w.get_label() == "Set")
    button.emit("clicked")
    spin()
    assert main.get(path) == 1 and isinstance(row(), Adw.SpinRow) and row().get_value() == 1
    row().set_value(250)
    assert main.get(path) == 250
    reset = next(w for w in descendants(row()) if isinstance(w, Gtk.Button)
                 and w.get_icon_name() == "edit-undo-symbolic")
    reset.emit("clicked")
    spin()
    assert not main.has(path) and not isinstance(row(), Adw.SpinRow)

    known = Option(path="animation.duration_ms", type="int", min=1, max=5000, default=250, has_default=True)
    spinner = widgets.option_row(ctx, known, ("animation", "duration_ms"))
    assert isinstance(spinner, Adw.SpinRow) and spinner.get_value() == 250  # Umbriel's default is no made-up value

    # the same for a switch: "off" would be made up, too
    path = ("input", "touchpad", "drag_lock")
    group.add(widgets.option_row(ctx, Option(path=".".join(path), type="bool"), path))
    assert not isinstance(row(), Adw.SwitchRow) and "Not set" in row().get_subtitle(), row().get_subtitle()
    next(w for w in descendants(row()) if isinstance(w, Gtk.Button) and w.get_label() == "Set").emit("clicked")
    spin()
    assert main.get(path) is True and isinstance(row(), Adw.SwitchRow) and row().get_active()
    row().set_active(False)
    assert main.get(path) is False
    known = Option(path="layout.umbrielmod_switch", type="bool", default=False, has_default=True)
    assert isinstance(widgets.option_row(ctx, known, ("layout", "umbrielmod_switch")), Adw.SwitchRow)


def check_outputs_confirm(work: Path) -> None:
    """5f: symbolic modes in the mode menu; saved display settings are kept only when confirmed."""
    if shutil.which("umbriel") is None:  # the schema comes from the umbriel binary
        sys.exit(SKIP)
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    fixture = Path(__file__).resolve().parent / "fixtures" / "umbriel-outputs.json"
    connected = umbriel.parse_outputs_json(fixture.read_text())
    umbriel.outputs = lambda: connected  # never the session's outputs
    umbriel._mode_keywords = umbriel.MODE_KEYWORDS
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(OUTPUTS)
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    schema = Schema.load()
    ctx = AppContext(Config(cfg_path), schema, Docs.load(schema.revision))
    toasts: list[str] = []
    win = MainWindow(app, ctx)
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    spin(400)
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    page = win._pages["outputs"]
    saves: list = []
    ctx.on_saved(saves.append)  # the window reports each successful save once

    def mode_row() -> Adw.ComboRow:
        stack = [page._groups[1]]  # the group of the connected output; its mode row comes first
        while stack:
            w = stack.pop(0)
            if isinstance(w, Adw.ComboRow):
                return w
            child = w.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        raise AssertionError("no mode row")

    def save() -> None:
        win.lookup_action("save").activate(None)
        spin()

    def asked() -> Adw.AlertDialog:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        return dlg

    def answer(response: str) -> None:
        dlg = asked()
        dlg.emit("response", response)
        dlg.force_close()
        spin()

    row = mode_row()
    labels = [row.get_model().get_string(i) for i in range(row.get_model().get_n_items())]
    assert labels[:3] == ["Automatic (preferred mode)", "Highest refresh rate", "Highest resolution"], labels
    assert labels[3].startswith("3440×1440 @ 84.964 Hz") and len(labels) == 3 + 24, labels

    # a saved mode change asks, "Keep" keeps it
    row.set_selected(1)
    save()
    assert 'mode = "highest_refresh"' in cfg_path.read_text() and len(saves) == 1 and saves[0].ok
    dlg = asked()
    assert dlg.get_heading() == "Keep these display settings?" and "15 s" in dlg.get_body(), dlg.get_body()
    assert page._timer
    answer("keep")
    assert page._timer == 0 and win.get_visible_dialog() is None and toasts[-1] == "Display settings kept"
    kept = cfg_path.read_text()
    assert 'mode = "highest_refresh"' in kept

    # saved while another page is shown: still asked
    win.sidebar.select_row(win._row_of("layout"))
    spin()
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "transform"), "180")
    save()
    assert len(saves) == 2 and asked().get_heading() == "Keep these display settings?"
    answer("revert")
    assert "transform" not in cfg_path.read_text() and len(saves) == 3
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    saves.clear()
    saves.append(None)

    # changes outside the display settings do not ask
    ctx.set(ctx.cfg.main, ("general", "autostart"), ["foot"])
    save()
    assert win.get_visible_dialog() is None and len(saves) == 2
    kept = cfg_path.read_text()
    save()  # nothing to save: no event
    assert len(saves) == 2

    # no answer in time: the previous file comes back and is saved
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "scale"), 2.0)
    save()
    assert "scale = 2.0" in cfg_path.read_text()
    page._countdown.deadline = 0  # the 15 seconds are over
    spin(600)
    assert win.get_visible_dialog() is None and page._timer == 0
    assert cfg_path.read_text() == kept, cfg_path.read_text()
    assert toasts[-1] == "Previous display settings restored" and not ctx.cfg.dirty
    assert len(saves) == 4  # the change and its revert; the revert asks nothing more
    # nor does it show the changes first (as is the default): nobody may see the screen
    from umbrielmod import diff_dialog, settings
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "scale"), 2.0)
    save()
    settings.set(diff_dialog.SETTING, True)
    page._countdown.deadline = 0
    spin(600)
    settings.set(diff_dialog.SETTING, False)
    assert win.get_visible_dialog() is None and cfg_path.read_text() == kept, cfg_path.read_text()
    # undo brings the reverted value back as an unsaved edit
    win.undo()
    assert ctx.cfg.main.get(("output", "HDMI-A-1", "scale")) == 2.0 and ctx.cfg.dirty
    win.redo()
    assert ctx.cfg.main.get(("output", "HDMI-A-1", "scale")) == 1.25 and not ctx.cfg.dirty

    # a question first (changed on disk): asked once it is answered; "Revert" reverts
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "transform"), "90")
    cfg_path.write_text(kept + "# elsewhere\n")
    save()
    assert asked().get_heading() == "Changed outside UmbrielMod"
    answer("overwrite")
    spin()
    assert 'transform = "90"' in cfg_path.read_text()
    answer("revert")
    assert "transform" not in cfg_path.read_text() and "# elsewhere" not in cfg_path.read_text()

    # "Reload" instead: nothing was saved, nothing to confirm
    count = len(saves)
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "scale"), 3.0)
    cfg_path.write_text(kept.replace("1.25", "1.5"))
    save()
    answer("reload")
    spin()
    assert win.get_visible_dialog() is None and "scale = 1.5" in cfg_path.read_text() and len(saves) == count

    # warnings ask (a cancelled save reports nothing); accept_warnings=True does not ask (the revert uses it)
    ctx.set(ctx.cfg.main, ("general", "umbrielmod_unknown_key"), 1)
    outcome: list[bool] = []
    assert not win.save(outcome.append)
    assert asked().get_heading() == "Umbriel reports warnings"
    answer("cancel")
    assert outcome == [False] and len(saves) == count
    assert win.save(outcome.append, accept_warnings=True) and outcome == [False, True]
    assert win.get_visible_dialog() is None and "umbrielmod_unknown_key" in cfg_path.read_text()
    assert len(saves) == count + 1
    ctx.delete(ctx.cfg.main, ("general", "umbrielmod_unknown_key"))
    save()
    assert win.get_visible_dialog() is None and len(saves) == count + 2

    # editing for a test build: the running Umbriel never reads the copy, nothing to confirm or revert
    using_build = umbriel.using_build
    umbriel.using_build = lambda: True
    try:
        ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "scale"), 1.75)
        save()
        assert "scale = 1.75" in cfg_path.read_text() and len(saves) == count + 3
        spin(400)
        assert win.get_visible_dialog() is None and page._timer == 0 and page._changes is None
        assert "scale = 1.75" in cfg_path.read_text()
    finally:
        umbriel.using_build = using_build

    # closing the window during the countdown removes the timer and the listeners
    ctx.set(ctx.cfg.main, ("output", "HDMI-A-1", "scale"), 1.0)
    save()
    assert page._timer and isinstance(win.get_visible_dialog(), Adw.AlertDialog)
    win.destroy()
    spin()
    assert page._timer == 0 and page._on_saved not in ctx._saved_listeners
    assert page._remember not in ctx._listeners


def check_broken_start(work: Path) -> None:
    """B14: a main config that is not valid TOML opens in the raw editor instead of a dead end."""
    if shutil.which("umbriel") is None:  # the schema comes from the umbriel binary
        sys.exit(SKIP)
    from umbrielmod.__main__ import App
    from umbrielmod.window import MainWindow

    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text("[general\nautostart = []\n")
    app = App(cfg_path)
    app.set_application_id("io.github.umbrielmod.smoketest")
    app._lang_set = True
    app.register(None)
    app.do_activate()
    spin(400)
    win = MainWindow._current
    assert win is not None and win.current_page_id() == "raw", win
    raw = win._pages["raw"]
    assert raw._text() == "[general\nautostart = []\n"
    dlg = win.get_visible_dialog()
    assert isinstance(dlg, Adw.AlertDialog) and "config.toml" in dlg.get_heading(), dlg
    details = dlg.get_extra_child().get_child()
    if isinstance(details, Gtk.Viewport):
        details = details.get_child()
    assert isinstance(details, Gtk.Label) and details.get_text(), details
    details.grab_focus()  # what the dialog does when the window is active; GTK then selects all
    spin()
    selected, _start, _end = details.get_selection_bounds()
    assert not selected, "the details must not open fully selected"
    details.select_region(0, 4)  # selecting by hand (to copy) still works afterwards
    spin()
    assert details.get_selection_bounds()[0]
    dlg.force_close()
    spin()
    raw.buffer.set_text("[general]\nautostart = []\n")
    assert win.save() and cfg_path.read_text() == "[general]\nautostart = []\n"
    assert not win.ctx.cfg.main.error


RESTART_SCHEMA = {"options": [
    {"path": "general", "type": "table"},
    {"path": "general.xwayland", "type": "bool", "default": True},
    {"path": "general.autostart", "type": "string_array", "default": []},
    {"path": "general.mod_key", "type": "enum", "default": "Super", "values": ["Super", "Alt"]},
    {"path": "layout", "type": "table"},
    {"path": "layout.gap", "type": "int", "default": 4},
]}


def descendants(widget: Gtk.Widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()


def hint_icons(row: Gtk.Widget) -> list[Gtk.Image]:
    return [w for w in descendants(row) if isinstance(w, Gtk.Image) and w.has_css_class("row-hint")]


def check_restart_hint(work: Path) -> None:
    """5b: rows of restart-only options say so; saving such a change says so in the toast."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import option_row
    from umbrielmod.window import MainWindow

    umbriel.check = lambda path: umbriel.Validation([], "")  # no umbriel binary needed to save
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(MAIN.replace("[include]", "[layout]\ngap = 4\n\n[include]"))
    (cfg_path.parent / "extra.toml").write_text(EXTRA)
    schema = Schema(RESTART_SCHEMA)
    ctx = AppContext(Config(cfg_path), schema, Docs.load())
    hint = "Takes effect after restarting Umbriel"

    rows = {p: option_row(ctx, schema.options[p], tuple(p.split("."))) for p in schema.options if "." in p}
    for path in ("general.xwayland", "general.autostart"):  # a switch row and a list (expander) row
        row = rows[path]
        assert hint in row.get_subtitle(), (path, row.get_subtitle())
        icons = hint_icons(row)
        assert len(icons) == 1 and icons[0].get_tooltip_text() == hint, path
        assert icons[0].get_icon_name() == "view-refresh-symbolic", icons[0].get_icon_name()
    for path in ("general.mod_key", "layout.gap"):
        assert hint not in (rows[path].get_subtitle() or "") and not hint_icons(rows[path]), path
    # the list row keeps the hint when an entry is added
    autostart = rows["general.autostart"]
    add = next(w for w in descendants(autostart) if isinstance(w, Adw.ActionRow) and w.get_title() == "Add entry")
    add.emit("activated")
    assert ctx.cfg.main.get(("general", "autostart")) == ["kitty", ""]
    assert autostart.get_subtitle().startswith("kitty, \n") and hint in autostart.get_subtitle(), autostart.get_subtitle()

    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[Adw.Toast] = []
    win.toasts.add_toast = toasts.append
    win.present()
    spin(300)

    assert win.save() and toasts, "saved"
    assert "after restarting Umbriel" in toasts[-1].get_title() and toasts[-1].get_button_label(), toasts[-1].get_title()
    toasts[-1].emit("button-clicked")
    spin()
    dlg = win.get_visible_dialog()
    assert isinstance(dlg, Adw.AlertDialog), dlg
    details = dlg.get_extra_child().get_child()
    if isinstance(details, Gtk.Viewport):
        details = details.get_child()
    assert details.get_text() == "general.autostart", details.get_text()
    dlg.force_close()
    spin()

    ctx.set(ctx.cfg.main, ("layout", "gap"), 9)
    assert win.save()
    assert toasts[-1].get_title() == "Saved – Umbriel applies the changes automatically", toasts[-1].get_title()
    assert not toasts[-1].get_button_label()
    win.close()
    spin()


RULES_SCHEMA = {"options": [  # the rule keys of Umbriel 0.1.0's schema that the check needs
    {"path": "general", "type": "table"},
    {"path": "general.autostart", "type": "string_array", "default": []},
    {"path": "window_rule", "type": "array_of_tables"},
    {"path": "window_rule[].match", "type": "table"},
    {"path": "window_rule[].match.app_id", "type": "string_or_string_array", "format": "regex"},
    {"path": "window_rule[].match.title", "type": "string_or_string_array", "format": "regex"},
    {"path": "window_rule[].opacity", "type": "float", "min": 0.0, "max": 1.0},
    {"path": "layer_rule", "type": "array_of_tables"},
    {"path": "layer_rule[].blur", "type": "bool"},
    {"path": "layer_rule[].match", "type": "table"},
    {"path": "layer_rule[].match.layer", "type": "enum", "values": ["background", "bottom", "top", "overlay"]},
    {"path": "layer_rule[].match.namespace", "type": "string_or_string_array", "format": "regex"},
]}


def check_rules_from_open(work: Path) -> None:
    """5g: a layer rule from an open layer; a window rule by app ID, title or both."""
    import tomllib

    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.pages.rules import LayerRulesPage, WindowRulesPage
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import SuggestButton
    from umbrielmod.window import MainWindow

    fixtures = Path(__file__).resolve().parent / "fixtures"
    open_windows = umbriel.parse_windows_event((fixtures / "umbriel-windows-event.json").read_text())
    open_layers = umbriel.parse_layers_json((fixtures / "umbriel-layers.json").read_text())
    umbriel.windows = lambda: open_windows  # never the session's windows and layers
    umbriel.layers = lambda: open_layers
    umbriel.check = lambda path: umbriel.Validation([], "")  # no umbriel binary needed to save
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text('[general]\nautostart = ["kitty"]\n')
    ctx = AppContext(Config(cfg_path), Schema(RULES_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    spin(400)

    def rules(section: str) -> list[dict]:
        return [e["match"] for e in tomllib.loads(ctx.cfg.main.as_string()).get(section, [])]

    def picker(page) -> SuggestButton:
        button = next(w for w in descendants(page) if isinstance(w, SuggestButton) and w.get_child() is not None
                      and isinstance(w.get_child(), Adw.ButtonContent))
        assert button.get_tooltip_text(), "the picker explains itself"
        return button

    def entries(button: SuggestButton) -> list[tuple[str, str]]:
        button.popup()
        spin()
        rows = []
        while (row := button._list.get_row_at_index(len(rows))) is not None:
            rows.append(tuple(w.get_text() for w in descendants(row) if isinstance(w, Gtk.Label)))
        return rows

    def pick(button: SuggestButton, index: int) -> None:
        button._list.emit("row-activated", button._list.get_row_at_index(index))
        spin()

    def answer(response: str, by: str | None = None) -> Adw.AlertDialog:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        if by:
            dlg.checks[by].set_active(True)
        dlg.emit("response", response)
        dlg.force_close()
        spin()
        return dlg

    # layer rules have a page of their own (no longer the generic schema page)
    win.sidebar.select_row(win._row_of("layer_rule"))
    spin()
    page = win._pages["layer_rule"]
    assert isinstance(page, LayerRulesPage), page
    button = picker(page)
    assert button.get_child().get_label() == "From open layer"
    assert entries(button) == [
        ("wallpaper", "background layer on HDMI-A-1"), ("bar-top", "top layer on HDMI-A-1, DP-1"),
        ("bar-bottom", "top layer on HDMI-A-1"), ("dock", "top layer on HDMI-A-1"),
        ("launcher", "overlay layer on HDMI-A-1"),
    ]
    pick(button, 1)
    assert rules("layer_rule") == [{"namespace": "^bar-top$"}], rules("layer_rule")
    assert toasts[-1] == "Rule for layer bar-top created", toasts
    assert win.get_visible_dialog() is None

    # window rules: two windows of one app stay two entries; the dialog offers app ID, title or both
    win.sidebar.select_row(win._row_of("window_rule"))
    spin()
    page = win._pages["window_rule"]
    assert isinstance(page, WindowRulesPage), page
    button = picker(page)
    assert button.get_child().get_label() == "From open window"
    assert entries(button) == [
        ("org.example.Browser", "Example Domain — Browser"),
        ("org.example.Browser", "Release notes (v2.0) — Browser"),
        ("terminal", "~/src: make [1/2]"),
    ]
    pick(button, 1)
    dlg = win.get_visible_dialog()
    assert isinstance(dlg, Adw.AlertDialog) and dlg.checks["app_id"].get_active(), "app ID is the default"
    # the monospace markup is not returned by every libadwaita version
    previews = [r.get_subtitle().removeprefix("<tt>").removesuffix("</tt>")
                for r in descendants(dlg.get_extra_child()) if isinstance(r, Adw.ActionRow)]
    assert previews == [r"app_id = ^org\.example\.Browser$",
                        r"title = ^Release notes \(v2\.0\) — Browser$",
                        "app_id = ^org\\.example\\.Browser$\ntitle = ^Release notes \\(v2\\.0\\) — Browser$"], previews
    answer("create", "title")
    assert rules("window_rule") == [{"title": r"^Release notes \(v2\.0\) — Browser$"}], rules("window_rule")
    assert toasts[-1] == "Rule for window title “Release notes (v2.0) — Browser” created", toasts

    entries(button)
    pick(button, 2)
    answer("cancel", "both")
    assert len(rules("window_rule")) == 1, "cancel creates nothing"
    entries(button)
    pick(button, 2)
    answer("create", "both")
    assert rules("window_rule")[1] == {"app_id": "^terminal$", "title": r"^~/src: make \[1/2\]$"}
    assert toasts[-1] == "Rule for terminal with title “~/src: make [1/2]” created", toasts
    entries(button)
    pick(button, 0)
    answer("create")  # the default
    assert rules("window_rule")[2] == {"app_id": r"^org\.example\.Browser$"}
    assert toasts[-1] == "Rule for org.example.Browser created (Example Domain — Browser)", toasts

    # a window without a title gets its rule at once, one with nothing to match none
    open_windows[:] = [{"app_id": "foot", "title": ""}, {"app_id": "", "title": ""}]
    assert entries(button) == [("foot",), ("(no app ID)",)]
    pick(button, 0)
    assert win.get_visible_dialog() is None and rules("window_rule")[3] == {"app_id": "^foot$"}
    pick(button, 1)
    assert win.get_visible_dialog() is None and len(rules("window_rule")) == 4
    assert toasts[-1] == "This window has neither an app ID nor a title", toasts

    # saved as written
    assert win.save()
    saved = tomllib.loads(cfg_path.read_text())
    assert [r["match"] for r in saved["window_rule"]] == rules("window_rule")
    assert saved["layer_rule"] == [{"match": {"namespace": "^bar-top$"}}]
    win.close()
    spin()


UPDATE_SCHEMA = {"options": [
    {"path": "general", "type": "table"},
    {"path": "general.autostart", "type": "string_array", "default": []},
]}


def check_update_hint(work: Path) -> None:
    """5m: a Nix installation is told about a new release and how to update; nothing is installed."""
    from umbrielmod import updater
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    def fail(*_a, **_k):
        raise AssertionError("a package installation must never update itself")

    info = updater.UpdateInfo("release", "v9.9.9", "0.6.1", "9.9.9", "nix")
    updater.install_source = lambda root=None: "nix"
    updater.check = fail
    updater.apply = fail
    updater.check_packaged = lambda source, *a, **k: info
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text('[general]\nautostart = ["kitty"]\n')
    ctx = AppContext(Config(cfg_path), Schema(UPDATE_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[Adw.Toast] = []
    win.toasts.add_toast = toasts.append
    opened: list[str] = []
    win.open_uri = opened.append
    win.present()
    spin(300)

    # the menu offers the checks, as for install.sh installations
    menu = win.sidebar.get_ancestor(Adw.ToolbarView)
    button = next(w for w in descendants(menu) if isinstance(w, Gtk.MenuButton))
    model = button.get_menu_model()
    labels = []
    for i in range(model.get_n_items()):
        section = model.get_item_link(i, "section")
        for m in [model] if section is None else [section]:
            for j in range(m.get_n_items()):
                label = m.get_item_attribute_value(j, "label", GLib.VariantType.new("s"))
                labels.append(label.get_string() if label else "")
    assert "Check for updates" in labels and "Check for updates automatically" in labels, labels

    win.check_updates(quiet=False)  # the start-up check is off in tests (UMBRIELMOD_NO_UPDATE)
    loop_until = GLib.get_monotonic_time() + 5_000_000
    while not win.update_banner.get_revealed() and GLib.get_monotonic_time() < loop_until:
        spin(50)
    assert win.update_banner.get_revealed()
    assert win.update_banner.get_title() == "Update v9.9.9 available", win.update_banner.get_title()
    assert win.update_banner.get_button_label() == "How to update?", win.update_banner.get_button_label()

    win.update_banner.emit("button-clicked")
    spin()
    dlg = win.get_visible_dialog()
    assert isinstance(dlg, Adw.Dialog) and not isinstance(dlg, Adw.AlertDialog), dlg
    assert dlg.get_title() == "Update v9.9.9 available", dlg.get_title()
    widgets = list(descendants(dlg))
    body = next(w for w in widgets if isinstance(w, Gtk.Label) and "0.6.1" in w.get_label())
    assert "Nix" in body.get_label(), body.get_label()
    buttons = [w for w in widgets if isinstance(w, Gtk.Button)]
    assert not [b for b in buttons if (b.get_label() or "") in ("Install", "Installieren")], "never an install button"
    commands = [w for w in widgets if isinstance(w, Gtk.Label) and w.get_selectable()]
    assert [c.get_label() for c in commands] == ["nix flake update umbrielmod\nsudo nixos-rebuild switch --flake .",
                                                 "nix flake update umbrielmod\nhome-manager switch --flake .",
                                                 "nix profile upgrade umbrielmod"], [c.get_label() for c in commands]
    commands[0].grab_focus()  # what the dialog does when the window is active; GTK then selects all
    spin()
    assert not any(c.get_selection_bounds()[0] for c in commands), "no command opens selected"
    copy = next(b for b in buttons if b.get_icon_name() == "edit-copy-symbolic")
    copy.emit("clicked")
    spin()
    pasted: list[str] = []
    clipboard = win.get_clipboard()
    clipboard.read_text_async(None, lambda cb, res: pasted.append(cb.read_text_finish(res)))
    spin(300)
    assert pasted == [commands[0].get_label()], pasted
    assert copy.get_icon_name() == "object-select-symbolic" and copy.get_tooltip_text() == "Copied"
    notes = next(b for b in buttons if b.get_label() == "Release notes")
    notes.emit("clicked")
    assert opened == ["https://github.com/dMopp/umbrielmod/releases/tag/v9.9.9"], opened
    dlg.force_close()
    spin()
    win.install_update(info)  # even a direct call only shows the how-to
    spin()
    assert isinstance(win.get_visible_dialog(), Adw.Dialog)
    win.get_visible_dialog().force_close()
    win.close()
    spin()

DIAG_MAIN = '[general]\nmod_key = "Hyper"\nbogus = 1\n\n[include]\nfiles = ["extra.toml"]\n'
DIAG_EXTRA = "[layout]\ngap = 900\n"


def wait_for(condition, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        spin(30)


def fake_validate(calls: list):
    """Stands in for `umbriel config validate`: the messages and places real Umbriel gives."""
    from umbrielmod.umbriel import Diagnostic, Validation

    def check(path: str) -> Validation:
        main = Path(path)
        if main.parent.name != "umbriel":  # a probe (e.g. of the output modes), not the configuration
            return Validation([])
        calls.append(path)
        text = main.read_text()
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            m = re.search(r"line (\d+), column (\d+)", str(exc))
            return Validation([Diagnostic("error", str(exc).split(" (at")[0], path, int(m[1]), int(m[2]))])
        lines = text.splitlines()

        def line_of(key: str) -> int:
            return next(i for i, line in enumerate(lines, 1) if line.startswith(key))

        diags = []
        general = data.get("general", {})
        if general.get("mod_key", "Super") not in ("Super", "Alt"):
            diags.append(Diagnostic("warning", f'ignoring general.mod_key "{general["mod_key"]}" (expected "Super" or '
                                    '"Alt")', path, line_of("mod_key"), 11))
        if "bogus" in general:
            diags.append(Diagnostic("warning", "unknown key general.bogus", path, line_of("bogus"), 9))
        extra = main.parent / "extra.toml"
        gap = tomllib.loads(extra.read_text()).get("layout", {}).get("gap", 0)
        if gap > 100:
            diags.append(Diagnostic("warning", f"layout.gap = {gap} out of range, clamped to 100", str(extra), 2, 7))
        return Validation(diags)

    return check


def check_diagnostics(work: Path) -> None:
    """5a: Umbriel's findings at their option, in the sidebar, in the raw editor and in the save dialog."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import find_option_row
    from umbrielmod.window import MainWindow

    calls: list[str] = []
    umbriel.check = fake_validate(calls)
    umbriel.available = lambda: True
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(DIAG_MAIN)
    (cfg_path.parent / "extra.toml").write_text(DIAG_EXTRA)
    ctx = AppContext(Config(cfg_path), Schema(RESTART_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()

    def go(pid: str) -> None:
        win.sidebar.select_row(win._row_of(pid))
        spin()

    def warnings_of(row) -> list[Gtk.Image]:
        return [i for i in hint_icons(row) if i.get_icon_name() == "dialog-warning-symbolic"]

    def cursor(raw) -> tuple[int, int]:
        it = raw.buffer.get_iter_at_mark(raw.buffer.get_insert())
        return it.get_line() + 1, it.get_line_offset() + 1

    def has_tag(raw, kind: str, line: int, column: int) -> bool:
        ok, it = raw.buffer.get_iter_at_line_offset(line - 1, column - 1)
        return ok and it.has_tag(raw.diag_tags[kind])

    # validated right after loading, in the background
    wait_for(lambda: len(ctx.diagnostics) == 3)
    assert len(calls) == 1, calls

    # sidebar: a count on the pages with findings
    general_badge = win._row_of("general").badge
    assert general_badge.get_visible() and general_badge.get_label() == "2" and general_badge.has_css_class("warning")
    assert "Problems reported by Umbriel: 2" in win._row_of("general").get_tooltip_text()
    assert win._row_of("layout").badge.get_label() == "1"
    assert not win._row_of("input").badge.get_visible()

    # the option row shows the message; an unknown key is listed above the page
    go("general")
    page = win._pages["general"]
    mod_row = find_option_row(page, ("general", "mod_key"))
    (icon,) = warnings_of(mod_row)
    assert icon.has_css_class("warning") and "ignoring general.mod_key" in icon.get_tooltip_text()
    assert "ignoring general.mod_key" in mod_row.get_subtitle()
    assert page._problems.get_visible() and len(page._problems.rows) == 1
    assert "unknown key general.bogus" in page._problems.rows[0].get_title()
    # a finding from an included file names the file
    go("layout")
    gap_row = find_option_row(win._pages["layout"], ("layout", "gap"))
    assert "(in extra.toml, line 2)" in gap_row.get_subtitle(), gap_row.get_subtitle()

    # quick edits are validated once, after they pause; the visible rows update in place
    go("general")
    runs = win._live.runs
    for value in ("Alt", "Super", "Alt"):
        ctx.set(ctx.cfg.main, ("general", "mod_key"), value)
        spin(60)
    wait_for(lambda: len(ctx.diagnostics) == 2)
    spin(1000)
    assert win._live.runs == runs + 1, (runs, win._live.runs)
    assert find_option_row(page, ("general", "mod_key")) is mod_row and not warnings_of(mod_row)
    assert "ignoring" not in (mod_row.get_subtitle() or "")
    assert general_badge.get_label() == "1"

    # raw editor: marked lines, a list of findings, a click goes to the line
    go("raw")
    raw = win._pages["raw"]
    assert raw._current() is ctx.cfg.main and has_tag(raw, "warning", 3, 9) and not has_tag(raw, "warning", 1, 2)
    assert raw.diag_box.get_visible()
    rows = [raw.diag_list.get_row_at_index(i) for i in range(2)]
    assert rows[0].item.diag.message == "unknown key general.bogus"  # the shown file first
    raw.diag_list.emit("row-activated", rows[1])
    spin()
    assert raw._current().path.name == "extra.toml" and cursor(raw) == (2, 7)
    assert has_tag(raw, "warning", 2, 7)
    # typed text is validated before it is applied; a parse error gets line and column
    raw.goto(str(cfg_path), 1)
    spin()
    raw.buffer.set_text('[general]\nmod_key = = "Alt"\n')
    wait_for(lambda: any(it.is_error for it in ctx.diagnostics))
    (err,) = [it for it in ctx.diagnostics if it.is_error]
    assert (err.diag.line, err.diag.column) == (2, 11), err
    assert has_tag(raw, "error", 2, 11) and win._row_of("general").badge.has_css_class("error")
    raw.discard()
    wait_for(lambda: not any(it.is_error for it in ctx.diagnostics))

    # saving with warnings lists them; "Show" cancels the save and goes to the option or line
    ctx.set(ctx.cfg.main, ("general", "mod_key"), "Meta")
    outcome: list[bool] = []

    def show_button(message: str) -> Gtk.Button:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog) and dlg.get_heading() == "Umbriel reports warnings", dlg
        rows = [w for w in descendants(dlg.get_extra_child()) if isinstance(w, Adw.ActionRow)]
        assert {r.get_subtitle() for r in rows} == {"config.toml:2", "config.toml:3", "extra.toml:2"}, rows
        row = next(r for r in rows if message in r.get_title())
        return next(w for w in descendants(row) if isinstance(w, Gtk.Button) and w.get_label() == "Show")

    assert not win.save(outcome.append)
    spin()
    show_button("general.mod_key").emit("clicked")
    spin(300)
    assert outcome == [False] and win.get_visible_dialog() is None and "Meta" not in cfg_path.read_text()
    assert win.current_page_id() == "general"
    target = find_option_row(win._pages["general"], ("general", "mod_key"))
    assert target.has_css_class("diag-target") and warnings_of(target)
    # no field for the key: the raw editor at its line
    assert not win.save(outcome.append)
    spin()
    show_button("general.bogus").emit("clicked")
    spin(300)
    assert outcome == [False, False] and win.current_page_id() == "raw"
    assert win._pages["raw"]._current() is ctx.cfg.main and cursor(win._pages["raw"]) == (3, 9)
    # "Edit" in the problem list on the page goes there as well
    go("general")
    win._pages["general"]._problems.rows[0].edit_button.emit("clicked")
    spin(300)
    assert win.current_page_id() == "raw" and cursor(win._pages["raw"]) == (3, 9)

    # saving anyway: the save's own validation is shown, no extra run
    runs = win._live.runs
    assert not win.save(outcome.append)
    spin()
    win.get_visible_dialog().emit("response", "save")
    win.get_visible_dialog().force_close()
    spin(1200)
    assert outcome[-1] is True and "Meta" in cfg_path.read_text()
    assert win._live.runs == runs and len(ctx.diagnostics) == 3

    # entries without a row of their own (a keybind, a window rule) carry a marker
    from umbrielmod.widgets import mark_entry
    marked, clean = Adw.ActionRow(), Adw.ActionRow()
    mark_entry(ctx, marked, ("layout",), ctx.cfg.main)
    mark_entry(ctx, clean, ("general", "autostart"), ctx.cfg.main)
    (icon,) = warnings_of(marked)
    assert marked.diag_marker.get_visible() and "(in extra.toml, line 2)" in icon.get_tooltip_text()
    assert not clean.diag_marker.get_visible() and not hint_icons(clean)
    win.close()
    spin()
    check_rule_markers(work)


RULES_MAIN = ('[[window_rule]]\nopacity = 7\n[window_rule.match]\napp_id = "^foot$"\n\n'
              '[[layer_rule]]\nblur = "yes"\n[layer_rule.match]\nnamespace = "^bar$"\n\n'
              '[[layer_rule]]\nblur = true\n[layer_rule.match]\nnamespace = "^dock$"\n')


def check_rule_markers(work: Path) -> None:
    """Collapsed layer rules carry the same marker as window rules; their count is on their own page."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.umbriel import Diagnostic, Validation
    from umbrielmod.widgets import find_option_row
    from umbrielmod.window import MainWindow

    def check(path: str) -> Validation:  # what Umbriel 0.1.0 says about these two rules
        if Path(path).parent.name != "umbriel":
            return Validation([])
        lines = Path(path).read_text().splitlines()
        diags = []
        for i, line in enumerate(lines, 1):
            if line == "opacity = 7":
                diags.append(Diagnostic("warning", "window_rule[0].opacity = 7 out of range, clamped to 1", path, i, 11))
            if line == 'blur = "yes"':
                diags.append(Diagnostic("warning", "ignoring layer_rule[0].blur (expected boolean)", path, i, 8))
        return Validation(diags)

    umbriel.check = check
    umbriel.available = lambda: True
    umbriel.layers = list  # the picker lists no open layers
    cfg_path = work / "rules" / "umbriel" / "config.toml"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(RULES_MAIN)
    ctx = AppContext(Config(cfg_path), Schema(RULES_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest.rules", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    wait_for(lambda: len(ctx.diagnostics) == 2)

    # each rule's finding counts on its own page
    for pid in ("window_rule", "layer_rule"):
        badge = win._row_of(pid).badge
        assert badge.get_visible() and badge.get_label() == "1" and badge.has_css_class("warning"), pid
    assert "layer_rule[0].blur" in win._row_of("layer_rule").get_tooltip_text()
    assert "layer_rule" not in win._row_of("window_rule").get_tooltip_text()

    def entries(pid: str) -> list[Adw.ExpanderRow]:
        win.sidebar.select_row(win._row_of(pid))
        spin()
        return [r for r in win._pages[pid].group._rows if isinstance(r, Adw.ExpanderRow)]

    def marker(row) -> list[Gtk.Image]:
        return [i for i in descendants(row.diag_marker) if isinstance(i, Gtk.Image)] \
            if row.diag_marker.get_visible() else []

    (window_rule,) = entries("window_rule")
    assert not window_rule.get_expanded() and "opacity" in marker(window_rule)[0].get_tooltip_text()
    bad, good = entries("layer_rule")
    assert not bad.get_expanded() and not good.get_expanded()
    (icon,) = marker(bad)
    assert icon.has_css_class("warning") and "layer_rule[0].blur" in icon.get_tooltip_text()
    assert icon.get_icon_name() == marker(window_rule)[0].get_icon_name()  # the same marker on both pages
    assert not marker(good)

    # "Show" opens the collapsed rule and goes to the option
    (item,) = [it for it in ctx.diagnostics if it.section == "layer_rule"]
    win.sidebar.select_row(win._row_of("general"))
    spin()
    win.show_diagnostic(item)
    spin(300)
    assert win.current_page_id() == "layer_rule"
    bad = entries("layer_rule")[0]
    target = find_option_row(win._pages["layer_rule"], ("layer_rule", 0, "blur"))
    assert bad.get_expanded() and target.has_css_class("diag-target")

    # fixed: the marker and the count go away
    ctx.set(ctx.cfg.main, ("layer_rule", 0, "blur"), True)
    wait_for(lambda: len(ctx.diagnostics) == 1)
    assert not marker(entries("layer_rule")[0]) and not win._row_of("layer_rule").badge.get_visible()
    assert win._row_of("window_rule").badge.get_visible()
    win.close()
    spin()


ROWLESS_MAIN = ('[general]\nautostart = ["kitty"]\nbogus = 1\n\n'
                '[output.HDMI-A-1]\nscale = 1.5\nrender_scale = 2\n\n'
                '[[window_rule]]\nopacity = 7\nsupersample = 2\n[window_rule.match]\napp_id = "^foot$"\n\n'
                '[[layer_rule]]\nsupersample = true\n[layer_rule.match]\nnamespace = "^bar$"\n')

ROWLESS_SCHEMA = {"options": RULES_SCHEMA["options"] + [
    {"path": "output", "type": "map"},
    {"path": "output.<name>", "type": "table"},
    {"path": "output.<name>.scale", "type": "float", "min": 0.25, "max": 4.0},
]}


def check_rowless_diagnostics(work: Path) -> None:
    """Findings of keys without a row (keys only a newer or patched Umbriel knows) are listed on the
    page whose badge counts them, with "Edit" and "Remove key"; a rule also carries a marker."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.diagnostics import render_path
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.umbriel import Diagnostic, Validation
    from umbrielmod.widgets import find_option_row
    from umbrielmod.window import MainWindow, page_for_section

    def check(path: str) -> Validation:  # what an Umbriel without these keys says
        if Path(path).parent.name != "umbriel":
            return Validation([])
        table, diags = "", []
        for i, line in enumerate(Path(path).read_text().splitlines(), 1):
            if line.startswith("["):
                table = line.strip("[]")
            elif line == "opacity = 7":
                diags.append(Diagnostic("warning", "window_rule[0].opacity = 7 out of range, clamped to 1", path, i, 11))
            elif line.split(" = ")[0] in ("bogus", "render_scale", "supersample"):
                key = line.split(" = ")[0]
                where = {"window_rule": "window_rule[0]", "layer_rule": "layer_rule[0]"}.get(table, table)
                diags.append(Diagnostic("warning", f"unknown key {where}.{key}", path, i, 1))
        return Validation(diags)

    umbriel.check = check
    umbriel.available = lambda: True
    umbriel.layers = list
    umbriel.outputs = list  # no monitor connected: HDMI-A-1 is a kept output
    cfg_path = work / "rowless" / "umbriel" / "config.toml"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(ROWLESS_MAIN)
    ctx = AppContext(Config(cfg_path), Schema(ROWLESS_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest.rowless",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    win.present()
    wait_for(lambda: len(ctx.diagnostics) == 5)

    def go(pid: str):
        win.sidebar.select_row(win._row_of(pid))
        spin()
        page = win._pages[pid]
        return page, (page._problems if pid == "general" else page.problems)

    def listed(group) -> list[str]:
        return [render_path(it.path) for it in group.items]

    def counts_match(pid: str) -> None:
        """The badge counts what the page shows: each finding at its row or in the list above."""
        page, group = go(pid)
        counted = [it for it in ctx.diagnostics if page_for_section(it.section) == pid]
        badge = win._row_of(pid).badge
        assert badge.get_visible() == bool(counted) and (not counted or badge.get_label() == str(len(counted))), pid
        for it in counted:
            at_row = find_option_row(page, it.path, it.file) is not None
            assert at_row != (it in group.items), (pid, it)
        assert group.get_visible() == bool(group.rows)

    for pid in ("general", "outputs", "window_rule", "layer_rule"):
        counts_match(pid)
    assert listed(go("general")[1]) == ["general.bogus"]
    assert listed(go("outputs")[1]) == ["output.HDMI-A-1.render_scale"]
    assert listed(go("layer_rule")[1]) == ["layer_rule[0].supersample"]
    page, group = go("window_rule")
    assert listed(group) == ["window_rule[0].supersample"]  # opacity has its row in the rule
    assert win._row_of("window_rule").badge.get_label() == "2"
    (row,) = group.rows
    assert "unknown key window_rule[0].supersample" in row.get_title()
    assert "Warning" in row.get_subtitle() and "window_rule[0].supersample" in row.get_subtitle()
    assert "config.toml:11" in row.get_subtitle()
    # the rule itself shows it too: a marker on the collapsed entry
    (entry,) = [r for r in page.group._rows if isinstance(r, Adw.ExpanderRow)]
    assert not entry.get_expanded() and entry.diag_marker.get_visible()
    marks = [i for i in descendants(entry.diag_marker) if isinstance(i, Gtk.Image)]
    assert any("supersample" in (i.get_tooltip_text() or "") for i in marks)

    # "Edit" goes to the line in the raw editor
    _page, outputs = go("outputs")
    (out_row,) = outputs.rows
    out_row.edit_button.emit("clicked")
    spin(300)
    raw = win._pages["raw"]
    it = raw.buffer.get_iter_at_mark(raw.buffer.get_insert())
    assert win.current_page_id() == "raw" and raw._current() is ctx.cfg.main and it.get_line() + 1 == 7

    # "Remove key": one undo step through the usual edit; the list and the badge follow Umbriel's next check
    page, group = go("window_rule")
    assert group.rows[0].remove_button is not None
    group.rows[0].remove_button.emit("clicked")
    assert toasts[-1] == "window_rule[0].supersample removed – Undo brings it back", toasts
    assert "supersample = 2" not in ctx.cfg.main.as_string() and ctx.cfg.dirty
    assert "opacity = 7" in ctx.cfg.main.as_string() and 'app_id = "^foot$"' in ctx.cfg.main.as_string()
    wait_for(lambda: len(ctx.diagnostics) == 4)
    assert not win._pages["window_rule"].problems.get_visible()
    assert win._row_of("window_rule").badge.get_label() == "1"
    counts_match("window_rule")
    win.undo()
    assert "supersample = 2" in ctx.cfg.main.as_string()
    wait_for(lambda: len(ctx.diagnostics) == 5)
    page, group = go("window_rule")
    assert listed(group) == ["window_rule[0].supersample"] and win._row_of("window_rule").badge.get_label() == "2"
    # nothing written before saving
    assert cfg_path.read_text() == ROWLESS_MAIN
    win.close()
    spin()


class FakeOverrides:
    """A compositor IPC socket that keeps runtime overrides as Umbriel does
    (`config-get`/`config-set`/`config-unset`), so the real socket code runs."""

    def __init__(self, live: dict):
        import json
        import socketserver
        import tempfile
        import threading

        self.live, self.requests, self.old = live, [], False
        self.dir = tempfile.mkdtemp(prefix="umb-")  # short: sockaddr_un holds 108 bytes
        self.path = f"{self.dir}/umbriel.sock"
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = json.loads(self.rfile.readline())
                fake.requests.append(request)
                self.wfile.write(json.dumps(fake.answer(request["cmd"], request.get("args") or [])).encode() + b"\n")

        self.server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, cmd: str, args: list[str]) -> dict:
        if self.old:
            return {"err": f"unknown command: {cmd}"}
        key = tuple(args[0].split(".")) if args else ()
        if cmd == "config-get":
            under = {k[len(key):]: v for k, v in self.live.items() if k[:len(key)] == key}
            if key in self.live:
                return {"ok": {"override": True, "value": self.live[key]}}
            value: dict = {}
            for rest, v in under.items():  # the overridden keys of a table, as its value
                node = value
                for seg in rest[:-1]:
                    node = node.setdefault(seg, {})
                node[rest[-1]] = v
            return {"ok": {"override": bool(under), "value": value or None}}
        if cmd == "config-set":
            self.live[key] = tomllib.loads(f"v = {args[1]}")["v"]
            return {"ok": None}
        if cmd == "config-unset" and args == ["--all"]:
            self.live.clear()
            return {"ok": None}
        if cmd == "config-unset":
            return {"ok": None} if self.live.pop(key, None) is not None else \
                {"err": f"no runtime override at {args[0]}"}
        return {"err": f"unknown command: {cmd}"}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


def check_runtime_overrides(work: Path) -> None:
    """5c: overrides of `umbriel config set` at their option, in a banner, after saving; "Try temporarily"."""
    import os

    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import OVERRIDE_ICON, find_option_row
    from umbrielmod.window import MainWindow

    umbriel.check = lambda path: umbriel.Validation([], "")  # no umbriel binary needed to save
    live = {("layout", "gap"): 12}
    fake = FakeOverrides(live)
    os.environ["UMBRIEL_SOCKET"] = fake.path  # the fake, never a session's compositor
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text("[general]\nmod_key = \"Super\"\n\n[layout]\ngap = 4\n")
    ctx = AppContext(Config(cfg_path), Schema(RESTART_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    spin(300)

    def answer(response: str) -> Adw.AlertDialog:
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        dlg.emit("response", response)
        dlg.force_close()
        spin()
        return dlg

    def gap_row():
        return find_option_row(win._pages["layout"], ("layout", "gap"))

    def unset_button(row) -> Gtk.Button | None:
        return next((w for w in descendants(row) if isinstance(w, Gtk.Button) and w.has_css_class("row-hint-action")),
                    None)

    # found on start: a banner, and the row says what wins until Umbriel exits
    sections = {r["args"][0] for r in fake.requests if r["cmd"] == "config-get" and "." not in r["args"][0]}
    assert sections == {"general", "layout"}, sections
    assert win.overrides_banner.get_revealed() and win.overrides_banner.get_title() == "1 temporary change"
    assert win.overrides_banner.get_tooltip_text() == "layout.gap = 12"
    win.sidebar.select_row(win._row_of("layout"))
    spin()
    row = gap_row()
    assert "Temporary: 12" in row.get_subtitle(), row.get_subtitle()
    btn = unset_button(row)  # one button: the clock icon and "Unset", the explanation in its tooltip
    assert btn.get_child().get_label() == "Unset" and btn.get_child().get_icon_name() == OVERRIDE_ICON
    assert btn.get_tooltip_text().startswith("Temporary: 12\n"), btn.get_tooltip_text()
    assert not [i for i in hint_icons(row) if i.get_icon_name() == OVERRIDE_ICON]

    # "Unset" on the row drops it in the compositor
    unset_button(row).emit("clicked")
    spin()
    assert live == {} and not win.overrides_banner.get_revealed()
    assert unset_button(gap_row()) is None and "Temporary" not in gap_row().get_subtitle()
    assert toasts[-1] == "Temporary change removed", toasts

    # "Try temporarily": the edited value goes to the compositor only, the file keeps its own
    win.sidebar.select_row(win._row_of("general"))
    spin()
    xwayland = find_option_row(win._pages["general"], ("general", "xwayland"))
    pop = xwayland.try_menu()  # not in the file: nothing to try
    assert not xwayland.try_action.get_enabled()
    pop.popdown()
    mod_key = find_option_row(win._pages["general"], ("general", "mod_key"))  # a choice row, set in the file
    pop = mod_key.try_menu()
    assert mod_key.try_action.get_enabled()
    pop.popdown()
    win.sidebar.select_row(win._row_of("layout"))
    spin()
    row = gap_row()
    ctx.set(ctx.cfg.main, ("layout", "gap"), 7)
    pop = row.try_menu()
    assert row.try_action.get_enabled() and isinstance(pop, Gtk.PopoverMenu)
    row.activate_action("option.try", None)
    pop.popdown()
    spin()
    assert live == {("layout", "gap"): 7}, live
    assert {"cmd": "config-set", "args": ["layout.gap", "7"]} in fake.requests
    assert toasts[-1] == "Applied temporarily, not saved"
    assert "gap = 4" in cfg_path.read_text() and ctx.cfg.dirty
    assert "Temporary: 7" in gap_row().get_subtitle()
    assert win.overrides_banner.get_revealed()

    # an edit on the row itself offers "Try" right there, until that value is applied
    def try_button(row) -> Gtk.Button | None:
        return next((w for w in descendants(row) if isinstance(w, Gtk.Button)
                     and isinstance(w.get_child(), Adw.ButtonContent) and w.get_child().get_label() == "Try"), None)

    row = gap_row()
    assert try_button(row) is None  # 7 is what Umbriel has already
    row.option_binding.set(8)
    spin()
    assert try_button(row) is not None and "Not saved yet" in row.get_subtitle(), row.get_subtitle()
    try_button(row).emit("clicked")
    spin()
    assert live == {("layout", "gap"): 8}, live
    assert try_button(gap_row()) is None and "Temporary: 8" in gap_row().get_subtitle()
    row.option_binding.set(4)  # back to what the file holds: nothing to try
    spin()
    assert try_button(gap_row()) is None
    row.option_binding.set(7)  # and 7 once more, for the checks below
    spin()
    try_button(gap_row()).emit("clicked")
    spin()
    assert live == {("layout", "gap"): 7}, live

    # saving an overridden key: the override keeps winning, so UmbrielMod offers to drop it
    ctx.set(ctx.cfg.main, ("layout", "gap"), 9)
    assert win.save()
    spin()
    dlg = answer("unset")
    assert dlg.get_heading() == "Temporary value still applies", dlg.get_heading()
    assert dlg.get_body().endswith("\n\nlayout.gap = 7"), dlg.get_body()  # the value tried above
    assert live == {} and "gap = 9" in cfg_path.read_text()
    assert not win.overrides_banner.get_revealed()

    # set from a terminal meanwhile: the menu's "Refresh temporary changes" finds them
    live.update({("layout", "gap"): 20, ("general", "mod_key"): "Alt"})
    win.activate_action("win.refresh-overrides", None)
    spin()
    assert win.overrides_banner.get_title() == "2 temporary changes"
    win.overrides_banner.emit("button-clicked")  # "Unset all" asks first
    spin()
    dlg = answer("cancel")
    assert dlg.get_heading() == "Unset all temporary changes?" and len(live) == 2
    win.overrides_banner.emit("button-clicked")
    spin()
    answer("unset")
    assert live == {} and not win.overrides_banner.get_revealed()
    assert {"cmd": "config-unset", "args": ["--all"]} in fake.requests

    # an Umbriel without these commands, or none at all: nothing shown, no error
    fake.old = True
    win.activate_action("win.refresh-overrides", None)
    spin()
    assert not win.overrides_banner.get_revealed() and toasts[-1] == "No temporary changes"
    fake.close()
    os.environ["UMBRIEL_SOCKET"] = fake.path + ".gone"
    assert not ctx.refresh_overrides() and ctx.overrides == {}
    win.close()
    spin()


def check_diff_dialog(work: Path) -> None:
    """5d: the changes shown before saving (after the warnings), "Show changes", the setting, a backup restore."""
    from umbrielmod import config as cfgmod
    from umbrielmod import diff_dialog, settings, sourceview, umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.diff_dialog import DiffDialog
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    warn = [True]
    umbriel.check = lambda path: umbriel.Validation(
        [umbriel.Diagnostic("warning", "unknown key general.bogus", path, 2, 1)] if warn[0] else [], "")
    main_text = '[general]\nmod_key = "Super"\n\n[include]\nfiles = ["extra.toml"]\n'
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(main_text)
    (cfg_path.parent / "extra.toml").write_text("[layout]\ngap = 4\n")
    ctx = AppContext(Config(cfg_path), Schema(RESTART_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    spin(300)
    assert diff_dialog.review_enabled() and win.act_review.get_state().get_boolean()
    assert not win.act_show_changes.get_enabled()  # nothing changed yet

    def shown() -> Adw.Dialog | None:
        spin()
        return win.get_visible_dialog()

    def answer_warnings() -> None:
        dlg = shown()
        assert isinstance(dlg, Adw.AlertDialog) and dlg.get_heading() == "Umbriel reports warnings", dlg
        dlg.emit("response", "save")
        dlg.force_close()

    def text_of(view: Gtk.TextView) -> str:
        buf = view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def lines_of(dlg: DiffDialog) -> list[str]:
        (view,) = [w for w in descendants(dlg) if isinstance(w, Gtk.TextView)]  # one view for every file
        assert view is dlg.view
        return text_of(view).splitlines()

    ctx.set(ctx.cfg.main, ("general", "mod_key"), "Alt")
    ctx.set(ctx.cfg.files[1], ("layout", "gap"), 8)
    assert win.act_show_changes.get_enabled()
    outcome: list[bool] = []

    # warnings first, then the changes; nothing written before "Save"
    assert not win.save(outcome.append)
    answer_warnings()
    dlg = shown()
    assert isinstance(dlg, DiffDialog) and dlg.mode == "save", dlg
    assert dlg.get_title() == "Review changes" and dlg.summary.get_label() == "2 files: 2 lines added, 2 removed"
    assert set(dlg.buttons) == {"cancel", "accept"} and dlg.dont_ask.get_visible()
    assert dlg.get_default_widget() is dlg.buttons["accept"]
    lines = lines_of(dlg)
    # a heading per file (path, kind, "+n −m"), then its diff
    assert lines[:5] == ["config.toml  +1 −1", "@@ -1,5 +1,5 @@", " [general]", '-mod_key = "Super"',
                         '+mod_key = "Alt"'], lines
    assert "extra.toml  (Included by config.toml)  +1 −1" in lines and dlg.view.headings == [0, 8], lines
    view = dlg.view
    assert not view.get_editable() and view.get_focusable() and not view.get_cursor_visible()
    buf = view.get_buffer()
    if sourceview.available():
        assert buf.get_language() is not None and buf.get_language().get_id() == "diff"
    ok, line = buf.get_iter_at_line(4)  # "+mod_key = …": tinted, and it keeps its "+"
    assert ok and line.has_tag(buf.get_tag_table().lookup("diff-added")) and line.get_char() == "+"
    ok, line = buf.get_iter_at_line(0)
    assert ok and line.has_tag(buf.get_tag_table().lookup("diff-file"))
    assert cfg_path.read_text() == main_text

    # Ctrl+S while it is shown: no second dialog
    win.activate_action("win.save", None)
    assert shown() is dlg and outcome == []

    # Cancel: nothing written, still unsaved
    dlg.buttons["cancel"].emit("clicked")
    assert shown() is None and outcome == [False]
    assert cfg_path.read_text() == main_text and ctx.cfg.dirty and toasts == []

    # Escape (closing) counts as Cancel
    assert not win.save(outcome.append)
    answer_warnings()
    dlg = shown()
    assert isinstance(dlg, DiffDialog)
    dlg.close()
    assert shown() is None and outcome == [False, False] and cfg_path.read_text() == main_text

    # Save: written after both answers, each asked once
    assert not win.save(outcome.append)
    answer_warnings()
    dlg = shown()
    dlg.buttons["accept"].emit("clicked")
    assert shown() is None and outcome == [False, False, True], outcome
    assert 'mod_key = "Alt"' in cfg_path.read_text() and "gap = 8" in (cfg_path.parent / "extra.toml").read_text()
    assert toasts[-1] == "Saved – Umbriel applies the changes automatically", toasts

    # "Show changes" from the menu: the same view, only "Close", nothing saved
    assert not win.act_show_changes.get_enabled()  # saved: the menu item is off
    win.show_changes()
    assert shown() is None and toasts[-1] == "No unsaved changes"
    ctx.set(ctx.cfg.main, ("general", "mod_key"), "Super")
    win.activate_action("win.show-changes", None)
    dlg = shown()
    assert isinstance(dlg, DiffDialog) and dlg.mode == "view" and dlg.get_title() == "Unsaved changes"
    assert list(dlg.buttons) == ["cancel"] and dlg.buttons["cancel"].get_label() == "_Close"
    assert not dlg.dont_ask.get_visible()
    dlg.buttons["cancel"].emit("clicked")
    assert shown() is None and ctx.cfg.dirty and 'mod_key = "Alt"' in cfg_path.read_text()

    # many changes: the diff scrolls, nothing is cut off, the buttons stay in view
    ctx.set(ctx.cfg.main, ("general", "autostart"), [f"program-{i}" for i in range(40)])
    for i in range(60):
        ctx.set(ctx.cfg.files[1], ("layout", f"key{i}"), i)
    win.activate_action("win.show-changes", None)
    dlg = shown()
    wait_for(lambda: dlg.buttons["cancel"].get_mapped() and dlg.get_height() > 0)
    spin(400)
    adj = dlg.scroller.get_vadjustment()
    assert adj.get_upper() > adj.get_page_size() * 2, (adj.get_upper(), adj.get_page_size())
    assert dlg.get_height() <= win.get_height() and dlg.buttons["cancel"].get_mapped(), (
        dlg.get_height(), win.get_height(), dlg.buttons["cancel"].get_mapped())
    end_line = len(lines_of(dlg)) - 1
    buf = dlg.view.get_buffer()
    ok, end = buf.get_iter_at_line(end_line)
    dlg.view.scroll_to_mark(buf.create_mark(None, end, True), 0, True, 0, 1)  # as the End key does
    wait_for(lambda: adj.get_value() > 0)
    dlg.buttons["cancel"].emit("clicked")
    shown()
    win.reload(force=True)  # back to what was saved above
    ctx.set(ctx.cfg.main, ("general", "mod_key"), "Super")

    # "Don't show this before saving again": saved, and the next save asks nothing
    warn[0] = False
    assert not win.save(outcome.append)
    dlg = shown()
    assert isinstance(dlg, DiffDialog), dlg  # no warnings now: the changes right away
    dlg.dont_ask.set_active(True)
    dlg.buttons["accept"].emit("clicked")
    assert shown() is None and outcome[-1] is True and 'mod_key = "Super"' in cfg_path.read_text()
    assert settings.get(diff_dialog.SETTING) is False and not win.act_review.get_state().get_boolean()
    assert any("no longer shown before saving" in t for t in toasts), toasts
    ctx.set(ctx.cfg.main, ("general", "mod_key"), "Alt")
    assert win.save() and shown() is None and 'mod_key = "Alt"' in cfg_path.read_text()
    # the menu turns it back on
    win.activate_action("win.review-changes", None)
    assert diff_dialog.review_enabled() and settings.get(diff_dialog.SETTING) is None

    # restoring a backup: the editor's state against the backup, Cancel or Restore
    backups = [(when, f) for when, f, orig in cfgmod.list_backups() if orig.name == "config.toml"]
    when, first = backups[-1]  # the oldest: the file as it was at the start
    assert first.read_text() == main_text
    win.sidebar.select_row(win._row_of("backups"))
    spin()
    page = win._pages["backups"]
    page.restore(first, cfg_path, when)
    dlg = shown()
    assert isinstance(dlg, DiffDialog) and dlg.mode == "restore" and dlg.get_title() == "Restore backup?"
    assert set(dlg.buttons) == {"cancel", "accept"} and dlg.buttons["accept"].get_label() == "_Restore"
    assert lines_of(dlg)[3:5] == ['-mod_key = "Alt"', '+mod_key = "Super"']
    dlg.buttons["cancel"].emit("clicked")
    assert shown() is None and not ctx.cfg.dirty and 'mod_key = "Alt"' in ctx.cfg.main.as_string()
    page.restore(first, cfg_path, when)
    shown().buttons["accept"].emit("clicked")
    spin()
    assert ctx.cfg.main.as_string() == main_text and ctx.cfg.dirty
    assert toasts[-1] == "Backup loaded – press “Save” to keep it"
    assert 'mod_key = "Alt"' in cfg_path.read_text()  # loaded, not saved
    win.reload(force=True)
    win.close()
    spin()


SEARCH_SCHEMA = {"options": RESTART_SCHEMA["options"] + [
    {"path": "input", "type": "table"},
    {"path": "input.touchpad", "type": "table"},
    {"path": "input.touchpad.tap", "type": "bool", "default": True},
    {"path": "window_rule", "type": "array_of_tables"},
    {"path": "window_rule[].match", "type": "table"},
    {"path": "window_rule[].match.app_id", "type": "string"},
    {"path": "window_rule[].opacity", "type": "float", "default": 1.0},
]}
SEARCH_MAIN = ('[general]\nxwayland = false\n\n[layout]\ngap = 3\n\n'
               '[[window_rule]]\nmatch.app_id = "kitty"\nopacity = 0.8\n\n[include]\nfiles = ["extra.toml"]\n')
SEARCH_EXTRA = ('[layout]\ngap = 7\n\n[general]\nmod_key = "Alt"\n\n'
                '[[window_rule]]\nmatch.app_id = "foot"\nopacity = 0.9\n')


def check_global_search(work: Path) -> None:
    """Search over all options with Ctrl+F, the jump to a result, "Changed only" and where a locked option is set."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import find_option_row, is_shown
    from umbrielmod.window import MainWindow

    umbriel.check = lambda path: umbriel.Validation([], "")
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(SEARCH_MAIN)
    (cfg_path.parent / "extra.toml").write_text(SEARCH_EXTRA)
    ctx = AppContext(Config(cfg_path), Schema(SEARCH_SCHEMA), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    spin(300)

    def go(pid: str) -> None:
        win.sidebar.select_row(win._row_of(pid))
        spin()

    def buttons(row) -> dict[str, Gtk.Button]:
        out = {}
        for w in descendants(row):
            if isinstance(w, Gtk.Button) and isinstance(w.get_child(), Adw.ButtonContent):
                out[w.get_child().get_label()] = w
        return out

    def results() -> list:
        return [win.results.get_row_at_index(i).entry for i in range(1000) if win.results.get_row_at_index(i)]

    # ---- where a locked option comes from (#25)
    go("general")
    page = win._pages["general"]
    mod = find_option_row(page, ("general", "mod_key"))
    assert mod.has_css_class("locked-row") and mod.get_sensitive() and not mod.get_activatable()
    assert "Set in extra.toml" in mod.get_subtitle(), mod.get_subtitle()
    found = buttons(mod)
    assert set(found) >= {"Edit", "Set here"}, found
    # the lock is a hint icon of its own; "Edit" shows a pencil, not the lock
    assert [i.get_icon_name() for i in hint_icons(mod)] == ["changes-prevent-symbolic"], hint_icons(mod)
    assert found["Edit"].get_child().get_icon_name() == "document-edit-symbolic"
    assert found["Set here"].get_child().get_icon_name() == "edit-copy-symbolic"
    assert found["Edit"].get_sensitive() and str(cfg_path.parent / "extra.toml") in found["Edit"].get_tooltip_text()
    assert "main file" in found["Edit"].get_tooltip_text()
    # the main file and the include both set layout.gap: the main file wins, nothing is locked
    go("layout")
    gap = find_option_row(win._pages["layout"], ("layout", "gap"))
    assert not gap.has_css_class("locked-row") and gap.get_value() == 3 and "Set in" not in (gap.get_subtitle() or "")
    # "Edit" goes to the line in the raw editor
    go("general")
    found["Edit"].emit("clicked")
    spin()
    raw = win._pages["raw"]
    it = raw.buffer.get_iter_at_mark(raw.buffer.get_insert())
    assert win.current_page_id() == "raw" and raw._current().path.name == "extra.toml" and it.get_line() + 1 == 5
    # "Set here" copies the value into the main file, which wins from then on
    go("general")
    buttons(find_option_row(page, ("general", "mod_key")))["Set here"].emit("clicked")
    spin()
    assert ctx.cfg.main.get(("general", "mod_key")) == "Alt"
    mod = find_option_row(page, ("general", "mod_key"))
    assert not mod.has_css_class("locked-row") and mod.get_activatable() is not False
    ctx.undo()
    win.refresh_all()
    spin()

    # ---- search
    assert app.get_accels_for_action("win.search") == ["<Control>f"]
    win.activate_action("win.search", None)
    spin()
    assert win.search_entry.has_focus() or win.search_entry.get_focus_child() is not None
    assert win.side_stack.get_visible_child_name() == "pages"  # an empty search shows no list
    win.search_entry.set_text("gap")
    spin(400)  # search-changed is debounced
    assert win.side_stack.get_visible_child_name() == "results"
    assert results()[0].key == "layout.gap", [e.key for e in results()]
    assert win.results.get_selected_row().get_index() == 0
    win._on_search_key(None, Gdk.KEY_Down, 0, 0)
    assert win.results.get_selected_row().get_index() == 1 or len(results()) == 1
    win._on_search_key(None, Gdk.KEY_Up, 0, 0)
    assert win.results.get_selected_row().get_index() == 0
    win.search_entry.emit("activate")  # Enter
    spin(200)
    target = find_option_row(win._pages["layout"], ("layout", "gap"))
    assert win.current_page_id() == "layout" and target.has_css_class("diag-target")
    # a rule entry of an included file
    win.search_entry.set_text("foot")
    spin(400)
    rule = next(e for e in results() if e.kind == "rule")
    assert rule.section == "extra.toml" and rule.path == ("window_rule", 0)
    win.go_to(rule)
    spin(200)
    assert win.current_page_id() == "window_rule"
    rows = [w for w in descendants(win._pages["window_rule"]) if getattr(w, "option_path", None) == ("window_rule", 0)
            and w.has_css_class("locked-row")]
    assert rows and rows[0].has_css_class("diag-target"), rows
    assert buttons(rows[0])["Edit"].get_child().get_icon_name() == "document-edit-symbolic"
    # nothing found; Escape ends the search
    win.search_entry.set_text("zzzz")
    spin(400)
    assert win.side_stack.get_visible_child_name() == "empty"
    win.search_entry.emit("stop-search")
    spin()
    assert win.search_entry.get_text() == "" and win.side_stack.get_visible_child_name() == "pages"

    # ---- "Changed only"
    go("general")
    win.activate_action("win.changed-only", None)
    spin()
    assert ctx.changed_only and win.filter_btn.get_active()
    assert is_shown(find_option_row(page, ("general", "xwayland")), page)  # set in the main file
    assert is_shown(find_option_row(page, ("general", "mod_key")), page)  # set in an include
    assert not is_shown(find_option_row(page, ("general", "autostart")), page)
    assert win._row_of("general").changed_count.get_label() == "2"
    assert not win._row_of("input").changed_count.get_visible()  # no "0"
    assert win._row_of("layout").changed_count.get_label() == "1"
    go("input")
    assert win._pages["input"]._empty.get_visible()  # a StatusPage instead of an empty page
    # an unsaved change counts
    ctx.set(ctx.cfg.main, ("input", "touchpad", "tap"), False)
    spin()
    assert win._row_of("input").changed_count.get_label() == "1"
    assert win._row_of("input").changed_count.get_visible()
    ctx.undo()
    win.refresh_all()
    spin()
    assert not win._row_of("input").changed_count.get_visible()
    # going to an option the filter hides turns the filter off
    win.search_entry.set_text("autostart")
    spin(400)
    win.go_to(results()[0])
    spin(200)
    assert not ctx.changed_only and not win._row_of("general").changed_count.get_visible()
    assert is_shown(find_option_row(win._pages["general"], ("general", "autostart")), win._pages["general"])
    win.close()
    spin()


TD_SHA = "0123456789abcdef0123456789abcdef01234567"
TD_SHA2 = "fedcba9876543210fedcba9876543210fedcba98"

FAKE_UMBRIEL = """\
#!{python}
import json, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("umbriel 0.1.0")
elif args[:2] == ["config", "schema"]:
    print({schema})
elif args[:2] == ["config", "validate"]:
    print(json.dumps({{"valid": True, "diagnostics": []}}))
elif args[:2] == ["msg", "--help"]:
    print("")
else:
    sys.exit(2)
"""

TD_FAKE_NIX = """\
#!{python}
import os, sys, time
args = sys.argv[1:]
print("building", args[args.index("build") + 1], flush=True)
for n in range(600):
    print(f"[{{n}}/600] compiling src/thing{{n}}.cpp", flush=True)
    time.sleep(0.1)
"""


def fake_umbriel(path: Path, schema: dict) -> Path:
    import json
    import sys

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FAKE_UMBRIEL.format(python=sys.executable, schema=repr(json.dumps(schema))))
    path.chmod(0o755)
    return path


def test_drive_setup(work: Path):
    """A system Umbriel and two finished test builds (one built, one failed), all fake."""
    import os
    import sys

    from umbrielmod import testdrive, umbriel
    from umbrielmod.config import Config

    os.environ["XDG_DATA_HOME"] = str(work / "data")
    system = fake_umbriel(work / "system" / "umbriel", RESTART_SCHEMA)
    umbriel.BINARY = str(system)
    build_schema = {"options": RESTART_SCHEMA["options"] + [{"path": "layout.new_option", "type": "int",
                                                               "default": 2}]}
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text('[layout]\ngap = 3\n\n[include]\nfiles = ["extra.toml"]\n')
    (cfg_path.parent / "extra.toml").write_text('[general]\nxwayland = false\nautostart = ["waybar", "mako"]\n')
    meta = testdrive.Meta(title="Add layout.new_option", author="alice", state="open", base="main",
                          url=f"{testdrive.REPO_URL}/pull/753", diff_url=f"{testdrive.REPO_URL}/pull/753/files")
    ok = testdrive.new_build(testdrive.Ref("pr", "753"), TD_SHA, meta)
    store = work / "store" / "abc-umbriel-0.1.0"
    fake_umbriel(store / "bin" / "umbriel", build_schema)
    ok.result.symlink_to(store)
    testdrive.copy_config(ok, Config(cfg_path))
    ok.log_path.write_text("building github:noctalia-dev/umbriel/" + TD_SHA + "\n")
    ok._finish(0)
    failed = testdrive.new_build(testdrive.Ref("branch", "main"), TD_SHA2,
                                 testdrive.Meta(title="Merge branch 'main'", author="bob"))
    failed.log_path.write_text("error: builder for '/nix/store/x-umbriel.drv' failed with exit code 1\n")
    failed._finish(1)
    bindir = work / "bin"
    bindir.mkdir()
    (bindir / "nix").write_text(TD_FAKE_NIX.format(python=sys.executable))
    (bindir / "nix").chmod(0o755)
    os.environ["PATH"] = f"{bindir}{os.pathsep}{os.environ['PATH']}"
    return cfg_path, ok, failed


def check_test_drive(work: Path) -> None:
    """#19: the hidden Test Drive page, a build with log and cancel, “Edit for” a build and back."""
    from umbrielmod import settings, testdrive, umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.pages import testdrive as page_mod
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import find_option_row
    from umbrielmod.window import MainWindow

    cfg_path, ok, failed = test_drive_setup(work)
    real_text = cfg_path.read_text()
    testdrive.is_nixos = lambda: True  # the same page on any host: NixOS, which builds with Nix only
    testdrive.news = lambda build, **kw: testdrive.News(new_head=TD_SHA2) if build.kind == "pr" else testdrive.News()
    testdrive.resolve = lambda ref, **kw: TD_SHA2
    testdrive.metadata = lambda ref, sha, **kw: testdrive.Meta(title="Faster blur", author="carol", state="draft",
                                                               base="main", diff_url="https://example.invalid")
    ctx = AppContext(Config(cfg_path), Schema.load(), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    spin(300)

    # ---- hidden by default, shown from the menu (and remembered)
    row = win._row_of("testdrive")
    assert not row.get_visible() and settings.get(testdrive.SETTING) is None
    assert not any(e.page == "testdrive" for e in win._search_index())
    win.activate_action("win.show-test-drive", None)
    spin()
    assert row.get_visible() and settings.get(testdrive.SETTING) is True
    assert win.current_page_id() == "testdrive"
    page = win._pages["testdrive"]
    assert isinstance(page, page_mod.TestDrivePage)

    # ---- the list: the built one with its start command and news, the failed one
    rows = [r for r in page._build_rows if isinstance(r, Adw.ExpanderRow)]
    assert [r.get_title() for r in rows][0:2] in (
        ["PR #753 (0123456): Add layout.new_option", "main (fedcba9): Merge branch 'main'"],
        ["main (fedcba9): Merge branch 'main'", "PR #753 (0123456): Add layout.new_option"]), rows
    built = next(r for r in rows if r.get_title().startswith("PR #753"))
    texts = [w.get_label() for w in descendants(built) if isinstance(w, Gtk.Label) and w.get_label()]
    # on a TTY nothing can be pasted: the short path of the build's start script, the command it runs below
    # the short link in the home directory is what the page shows to type
    assert ok.start_script.is_file() and ok.tty_path() == "~/umbriel-pr-753.sh" in texts, texts
    assert os.readlink(Path.home() / "umbriel-pr-753.sh") == str(ok.start_script)
    command = ok.start_command()
    assert f"It runs: {command}" in texts, texts
    assert "dbus-run-session" in command and f"-c {ok.session_config}" in command and " -s " in command
    # autostart: a switch per program of the configuration, all off; the choice goes to build.json
    # and the session file, the copy keeps its list
    switches = [r for r in descendants(built) if isinstance(r, Adw.SwitchRow)]
    assert [(r.get_title(), r.get_active()) for r in switches] == [("waybar", False), ("mako", False)]
    switches[1].set_active(True)
    assert testdrive.get_build(ok.id).autostart == ["mako"]
    assert 'autostart = ["mako"]' in ok.session_config.read_text()
    switches[1].set_active(False)
    switches[0].set_active(True)
    assert testdrive.get_build(ok.id).autostart == ["waybar"]
    assert 'autostart = ["waybar", "mako"]' in (ok.config_dir / "extra.toml").read_text()
    wait_for(lambda: any("new commits (now fedcba9)" in t for t in
                         [w.get_label() for w in descendants(built) if isinstance(w, Gtk.Label)]))
    titles = [r.get_title() for r in descendants(built) if isinstance(r, Adw.ButtonRow)]
    assert titles == ["Check configuration", "Edit for this build", "Session entry for NixOS", "Show log",
                      "Remove"], titles
    broken = next(r for r in rows if r.get_title().startswith("main"))
    assert "Build failed" in broken.get_subtitle()
    titles = [r.get_title() for r in descendants(broken) if isinstance(r, Adw.ButtonRow)]
    assert titles == ["Build again", "Show log", "Remove"], titles

    # ---- news: build the new state right away (looked up, shown above, then the question)
    asked = []
    win._ask = lambda heading, body, responses, on_response, **kw: asked.append((heading, body)) or \
        on_response(responses[0][0])
    new_state = next(b for b in descendants(built) if isinstance(b, Gtk.Button) and b.get_label() == "Build new state…")
    new_state.emit("clicked")
    wait_for(lambda: asked)
    assert asked[0][0] == "Build Pull request #753?" and "carol" in asked[0][1] and TD_SHA2[:12] in asked[0][1], asked
    assert page.preview.get_visible() and page.p_commit.get_subtitle() == TD_SHA2
    assert page.entry.get_text() == "#753" and page._watched is None  # cancelled: nothing built
    # merged: says where the changes are now and offers that branch, no new state without a new head
    merged = Adw.ActionRow()
    page._show_news(merged, ok, testdrive.News(state="merged", base="main"))
    labels = [b.get_label() for b in descendants(merged) if isinstance(b, Gtk.Button)]
    assert merged.get_title() == "The pull request was merged into main; its changes are in main now."
    assert labels == ["Build main…"], labels
    closed = Adw.ActionRow()
    page._show_news(closed, ok, testdrive.News(state="closed"))
    assert closed.get_visible() and not [b for b in descendants(closed) if isinstance(b, Gtk.Button)]
    # after building a new state: removing the older one is offered, never done unasked
    toasts = []
    win.toasts.add_toast = toasts.append
    newer = testdrive.Build(id="pr-753-fedcba9", kind="pr", ref="753", sha=TD_SHA2)
    toast = page._offer_removing(newer, [ok])
    assert toasts == [toast] and toast.get_title() == "PR #753 (fedcba9) is built. Remove the older build PR #753 (0123456)?"
    assert testdrive.get_build(ok.id) is not None
    asked.clear()
    toast.emit("button-clicked")
    assert asked and asked[0][0] == "Remove PR #753 (0123456)?", asked
    assert testdrive.get_build(ok.id) is not None  # answered Cancel
    del win.toasts.add_toast
    page.entry.set_text("")
    page.preview.set_visible(False)

    # ---- look up, warning, confirmation, build with log, cancel
    # the danger zone comes first, in red
    assert page.danger_row.has_css_class("error") and page.danger_row.get_title() == "Danger zone"
    assert "cannot rule out damage" in page.danger_row.get_subtitle()
    labels = [w.get_label() for w in descendants(win._row_of("testdrive")) if isinstance(w, Gtk.Label)]
    assert "Test Drive (Danger Zone)" in labels, labels
    page.entry.set_text("#9")
    page.look_up()
    wait_for(lambda: page.preview.get_visible())
    assert page.p_warning.get_title() == "This runs code from carol with your user rights."
    # first build of this pull request: locked until "I understand the risk" is ticked
    assert page.risk_row.get_visible() and not page.risk_check.get_active()
    assert not page.build_btn.get_sensitive()
    toasts = []
    real_toast, page.ctx.toast = page.ctx.toast, toasts.append
    page.confirm_build()  # any other way in is refused as well
    assert toasts == ["Tick “I understand the risk” first."] and not page.progress.get_visible()
    page.ctx.toast = real_toast
    page.risk_check.set_active(True)
    assert page.build_btn.get_sensitive()
    assert page.p_commit.get_subtitle() == TD_SHA2 and page.p_state.get_subtitle() == "Draft"
    asked = []
    win._ask = lambda heading, body, responses, on_response, **kw: asked.append((heading, body)) or \
        on_response(responses[-1][0])
    # preparing fails (a config directory far too large): an error dialog, nothing left behind
    errors = []
    win.error_dialog = lambda heading, body, **kw: errors.append((heading, body))
    real_prepare = testdrive.prepare_build

    def too_large(*args, **_kw):
        raise testdrive.TestDriveError("/home/x holds more than a configuration")
    testdrive.prepare_build = too_large
    page.build_btn.emit("clicked")
    wait_for(lambda: errors)
    assert errors == [("Cannot build", "/home/x holds more than a configuration")], errors
    assert page.build_btn.get_sensitive() and not page.progress.get_visible() and not page._preparing
    testdrive.prepare_build = real_prepare
    asked.clear()
    page.build_btn.emit("clicked")
    assert asked and asked[0][0] == "Build Pull request #9?" and "carol" in asked[0][1], asked
    assert testdrive.risk_accepted(testdrive.Ref("pr", "9")) and not page.risk_row.get_visible()
    # the configuration is copied in a thread: the window stays responsive, Build is locked meanwhile
    assert page.progress.get_visible() and not page.build_btn.get_sensitive()
    assert page.bar.get_text() == "Copying your configuration for Pull request #9"
    wait_for(lambda: page._watched is not None)
    assert page.build_btn.get_sensitive() and not page._preparing
    building = page._watched.build
    assert building.config.is_file() and (building.config_dir / "extra.toml").is_file()
    wait_for(lambda: "compiling" in page.log_view.get_buffer().get_property("text"))
    assert testdrive.get_build(building.id).running()
    page.cancel_btn.emit("clicked")
    wait_for(lambda: not page.progress.get_visible(), timeout=20)
    assert testdrive.get_build(building.id).status == "cancelled"
    assert not testdrive.get_build(building.id).running()

    # ---- check the config copy with the build
    page.check(ok)
    wait_for(lambda: asked[-1][0] == "PR #753 (0123456) accepts the configuration")

    # ---- edit for the build: its schema, its config copy; live features off; then back
    win.edit_for(testdrive.get_build(ok.id))
    spin(300)
    new = MainWindow._current
    assert new is not win and new.ctx.build.id == ok.id and umbriel.using_build()
    assert new.ctx.cfg.main.path == ok.config and not new.ctx.live
    assert "layout.new_option" in new.ctx.schema.options
    assert new.build_banner.get_revealed() and "PR #753" in new.build_banner.get_title()
    assert new.current_page_id() == "testdrive"
    assert new._pages["testdrive"].edit_for.get_selected() == 1
    assert not new.ctx.try_value(("layout", "gap"), 9)  # never reaches the running compositor
    new.sidebar.select_row(new._row_of("layout"))
    spin()
    gap = find_option_row(new._pages["layout"], ("layout", "gap"))
    assert gap is not None and find_option_row(new._pages["layout"], ("layout", "new_option")) is not None
    new.ctx.set(new.ctx.cfg.main, ("layout", "gap"), 11)
    assert new.save()
    assert "gap = 11" in ok.config.read_text() and cfg_path.read_text() == real_text
    assert 'autostart = ["waybar"]' in ok.session_config.read_text()  # rewritten on save, choice kept
    with_remove = []
    new._ask = lambda heading, body, responses, on_response, **kw: with_remove.append(heading) or \
        on_response(responses[-1][0])
    new_page = new._pages["testdrive"]
    refused = []
    new.error_dialog = lambda heading, body, **kw: refused.append(heading)
    new_page.remove(testdrive.get_build(ok.id))  # refused while it is edited for
    wait_for(lambda: refused)
    assert refused == ["Could not remove PR #753 (0123456)"] and ok.path.exists()
    new.build_banner.emit("button-clicked")
    spin(300)
    back = MainWindow._current
    assert back is not new and back.ctx.build is None and not umbriel.using_build()
    assert back.ctx.cfg.main.path == cfg_path and back.ctx.live and not back.build_banner.get_revealed()
    assert "layout.new_option" not in back.ctx.schema.options
    # ---- remove it
    removed = []
    back._ask = lambda heading, body, responses, on_response, **kw: removed.append(heading) or \
        on_response(responses[-1][0])
    back._pages["testdrive"].remove(testdrive.get_build(ok.id))
    wait_for(lambda: not ok.path.exists())
    assert removed == ["Remove PR #753 (0123456)?"]
    assert (work / "store" / "abc-umbriel-0.1.0" / "bin" / "umbriel").exists()  # the link went, not the store
    assert cfg_path.read_text() == real_text
    back.close()
    spin()


TD_FAKE_MESON = """\
#!/bin/sh
case $1 in
  setup) mkdir -p "$2"; for a; do case $a in --prefix=*) echo "${a#--prefix=}" > "$2/prefix";; esac; done ;;
  compile) echo "[1/1] compiling umbriel" ;;
  install) p=$(cat "$3/prefix"); mkdir -p "$p/bin"; cp "$FAKE_UMBRIEL_BIN" "$p/bin/umbriel" ;;
esac
"""


def check_test_drive_source(work: Path) -> None:
    """#20: source builds where Nix and a supported distribution are both there:
    the choice, missing dependencies before building (installed only when asked),
    the build, login-screen entries and entries whose build is gone."""
    import os

    from umbrielmod import settings, testdrive
    from umbrielmod import testdrive_source as source
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    cfg_path, ok, _failed = test_drive_setup(work)
    real_text = cfg_path.read_text()
    arch = source.Distro("arch", "Arch Linux", "pacman")
    testdrive.is_nixos = lambda: False
    source.detect_distro = lambda release=None: arch
    sessions = work / "wayland-sessions"  # stands in for /usr/share/wayland-sessions
    sessions.mkdir()
    (sessions / "umbriel.desktop").write_text("[Desktop Entry]\nName=Umbriel\nExec=start-umbriel\n")
    source.SESSIONS_DIR = sessions
    (work / "bin" / "meson").write_text(TD_FAKE_MESON)
    (work / "bin" / "meson").chmod(0o755)
    os.environ["FAKE_UMBRIEL_BIN"] = str(work / "store" / "abc-umbriel-0.1.0" / "bin" / "umbriel")
    testdrive.news = lambda build, **kw: testdrive.News()
    testdrive.resolve = lambda ref, **kw: TD_SHA2
    testdrive.metadata = lambda ref, sha, **kw: testdrive.Meta(title="Faster blur", author="carol", state="open")

    def fetch(repo, sha, dest, log, *, pr="", **_kw):
        dest.mkdir(parents=True)
        (dest / "meson.build").write_text("project('umbriel', 'cpp')\ndependency('wlroots-0.20', version: '>=0.20.1')\n")
        log.write(b"$ git archive\n")
    source.fetch_tree = fetch
    missing = [source.Problem(source.Requirement(("wlroots-0.20",), "module", (">=0.20.1",))),
               source.Problem(source.Requirement(("libfoo",), "program"))]
    source.check = lambda reqs: list(missing)
    installed = []

    def install(distro, pkgs, **kw):
        installed.append((distro.manager, pkgs))
        missing.clear()
        return ""
    source.install = install

    settings.set(testdrive.SETTING, True)
    ctx = AppContext(Config(cfg_path), Schema.load(), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    win.sidebar.select_row(win._row_of("testdrive"))
    spin(300)
    page = win._pages["testdrive"]

    # ---- both are possible: the choice, remembered
    assert page.backends == ["nix", "source"] and page.backend_row.get_visible()
    model = page.backend_row.get_model()
    assert [model.get_string(i) for i in range(model.get_n_items())] == ["With Nix", "From source"]
    page.backend_row.set_selected(1)
    assert page.backend() == "source" and settings.get(testdrive.BACKEND_SETTING) == "source"

    # ---- outside NixOS a build goes on the login screen, with its start script
    asked = []
    win._ask = lambda heading, body, responses, on_response, **kw: asked.append((heading, body, responses, kw)) or \
        on_response(responses[-1][0])
    errors = []
    win.error_dialog = lambda heading, body, **kw: errors.append((heading, body))
    built = next(r for r in page._build_rows if isinstance(r, Adw.ExpanderRow) and r.get_title().startswith("PR #753"))
    titles = [r.get_title() for r in descendants(built) if isinstance(r, Adw.ButtonRow)]
    assert titles == ["Check configuration", "Edit for this build", "Add to the login screen…", "Show log",
                      "Remove"], titles
    next(r for r in descendants(built) if isinstance(r, Adw.ButtonRow)
         and r.get_title() == "Add to the login screen…").emit("activated")
    entry = sessions / f"umbriel-test-{os.getuid()}-{ok.id}.desktop"
    wait_for(lambda: entry.is_file() and not errors)
    assert asked[-1][0] == "Add PR #753 (0123456) to the login screen?" and f"Umbriel (test: PR #753 0123456, {testdrive.user_name()})" in asked[-1][1]
    assert f"Exec={ok.start_script}\n" in entry.read_text()
    wait_for(lambda: any(isinstance(r, Adw.ButtonRow) and r.get_title() == "Remove from the login screen"
                         for row in page._build_rows for r in descendants(row)))

    # ---- an entry whose build is gone: listed, removed when asked
    orphan = sessions / f"umbriel-test-{os.getuid()}-pr-1-aaaaaaa.desktop"
    orphan.write_text(source.entry_text(name="Umbriel (test: PR #1 aaaaaaa)", comment="c",
                                        start_script=testdrive.builds_dir() / "pr-1-aaaaaaa" / "start",
                                        build_dir=testdrive.builds_dir() / "pr-1-aaaaaaa"))
    page.refresh()
    assert page._orphans_row is not None and page._orphans_row.get_subtitle() == orphan.name
    next(b for b in descendants(page._orphans_row) if isinstance(b, Gtk.Button)).emit("clicked")
    wait_for(lambda: not orphan.exists())
    assert asked[-1][0] == f"Remove the login screen entry {orphan.name}?" and entry.is_file()
    wait_for(lambda: page._orphans_row is None)

    # ---- a source build: missing dependencies are reported before anything is built
    page.entry.set_text("#9")
    page.look_up()
    wait_for(lambda: page.preview.get_visible())
    asked.clear()
    page.risk_check.set_active(True)
    page.build_btn.emit("clicked")
    assert asked[0][0] == "Build Pull request #9?" and "Meson" in asked[0][1], asked
    wait_for(lambda: len(asked) >= 2 and installed)
    heading, body, responses, kw = asked[1]
    assert heading == "Missing build dependencies" and "with pacman" in body, body
    assert "No package is known for: libfoo" in body
    assert kw["details"].splitlines() == ["wlroots-0.20 (>=0.20.1): not installed", "libfoo: not installed", "",
                                          "sudo pacman -S --needed wlroots0.20"], kw["details"]
    assert [r for r, _label in responses] == ["cancel", "install"]
    assert installed == [("pacman", ["wlroots0.20"])]  # only because “Install and build” was chosen
    # then the build itself, in its own prefix
    wait_for(lambda: page._watched is not None)
    building = page._watched.build
    assert building.backend == "source" and building.config.is_file()
    wait_for(lambda: not page.progress.get_visible(), timeout=20)
    done = testdrive.get_build(building.id)
    assert done.status == "ok" and done.binary == done.prefix / "bin" / "umbriel", done
    row = next(r for r in page._build_rows if isinstance(r, Adw.ExpanderRow) and r.get_title().startswith("PR #9"))
    assert "from source" in row.get_subtitle()
    nix_row = next(r for r in page._build_rows if isinstance(r, Adw.ExpanderRow) and r.get_title().startswith("PR #753"))
    assert "with Nix" in nix_row.get_subtitle()
    texts = [w.get_label() for w in descendants(row) if isinstance(w, Gtk.Label) and w.get_label()]
    assert f"It runs: {done.start_command()}" in texts and str(done.prefix / "bin" / "umbriel") in done.start_command()

    # ---- Debian/Ubuntu: what apt has only in too old a version is named, nothing is offered to install
    trixie = source.Distro("debian", "Debian GNU/Linux 13 (trixie)", "apt", "trixie")
    wlroots = source.Requirement(("wlroots-0.20",), "module", (">=0.20.1",))
    libinput = source.Requirement(("libinput",), "module", (">=1.29",))
    answer_all = win._ask
    win._ask = lambda heading, body, responses, on_response, **kw: asked.append((heading, body, responses, kw)) or \
        on_response("cancel")  # only the dialog is looked at here
    asked.clear()
    installed.clear()
    page.missing_dependencies(testdrive.MissingDependencies(
        [source.Problem(wlroots), source.Problem(libinput, "1.28.1")], trixie,
        [source.Unavailable("libwlroots-0.20-dev", wlroots), source.Unavailable("libinput-dev", libinput, "1.28.1-1")]),
        ())
    heading, body, responses, kw = asked[0]
    assert heading == "Missing build dependencies" and source.INSTALL_GUIDE in body, body
    assert kw["details"].splitlines()[-2:] == ["libwlroots-0.20-dev: not available from your package sources",
                                               "libinput-dev: only 1.28.1-1 available, needs >=1.29"], kw["details"]
    assert [r for r, _label in responses] == ["cancel"] and installed == []
    # with the backports suite: the install command names it
    asked.clear()
    page.missing_dependencies(testdrive.MissingDependencies(
        [source.Problem(wlroots)], source.Distro("debian", "Debian", "apt", "trixie", "trixie-backports")), ())
    assert "sudo apt-get install -t trixie-backports libwlroots-0.20-dev" in asked[0][3]["details"]
    assert [r for r, _label in asked[0][2]] == ["cancel", "install"] and installed == []
    win._ask = answer_all

    # ---- removing a build removes its login-screen entry; the system's entry stays
    asked.clear()
    page.remove(testdrive.get_build(ok.id))
    assert "login screen entry is removed too" in asked[0][1]
    wait_for(lambda: not ok.path.exists())
    assert not os.path.lexists(ok.home_link)  # its link in the home directory goes with it
    assert not entry.exists() and sorted(p.name for p in sessions.iterdir()) == ["umbriel.desktop"]
    assert cfg_path.read_text() == real_text and not errors, errors
    win.close()
    spin()


def check_test_session(work: Path) -> None:
    """UmbrielMod started by a build's start script: it edits for that build, live on it, and cannot leave."""
    import os

    from umbrielmod import __main__ as app_mod
    from umbrielmod import preview, testdrive, umbriel
    from umbrielmod.window import MainWindow

    cfg_path, ok, _failed = test_drive_setup(work)
    real_text = cfg_path.read_text()
    msgs = work / "msgs"
    # the build answers `msg`, `outputs` and `config-replace` itself: it is this session's compositor
    store = work / "store" / "abc-umbriel-0.1.0"
    fake_umbriel(store / "bin" / "umbriel", {"options": RESTART_SCHEMA["options"] + [
        {"path": "layout.new_option", "type": "int", "default": 2}]})
    script = (store / "bin" / "umbriel").read_text()
    focus = work / "focused"
    script = script.replace(
        "import json, sys", f"import json, os, sys\nopen({str(msgs)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')", 1)
    # its windows: the one of UmbrielMod (its parent process); the focus moves with `msg window-focus`
    script = script.replace("else:\n    sys.exit(2)", f"""\
elif args == ["subscribe", "windows"]:
    print(json.dumps({{"event": "windows", "data": [{{"id": "w7", "app_id": "io.github.umbrielmod",
                                                     "pid": os.getppid(), "focused": True}}]}}), flush=True)
elif args == ["focused-window", "--json"]:
    print(json.dumps({{"id": open({str(focus)!r}).read()}}) if os.path.exists({str(focus)!r}) else "null")
elif args[:2] == ["msg", "window-focus"]:
    open({str(focus)!r}, "w").write(args[2])
else:
    sys.exit(2)""", 1)
    (store / "bin" / "umbriel").write_text(script)
    testdrive.FOCUS_FOLLOW_UP = 0.3

    # a variable that names no build: an error, never the real configuration
    os.environ[testdrive.SESSION_ENV] = str(work / "nothing")
    os.environ[testdrive.AUTOSTART_ENV] = "1"
    app = app_mod.App(cfg_path)
    app._lang_set = True  # as with --lang: English, whatever the system language
    app.register(None)
    app.activate()
    spin(300)
    status = next(w for w in descendants(app.get_active_window()) if isinstance(w, Adw.StatusPage))
    assert status.get_title() == "UmbrielMod cannot start" and "cannot be read" in status.get_description(), \
        (status.get_title(), status.get_description())
    assert not umbriel.in_test_session()
    app.get_active_window().close()
    spin()

    assert testdrive.AUTOSTART_ENV not in os.environ and not focus.exists()  # nothing to bring forward

    os.environ[testdrive.SESSION_ENV] = str(ok.path)
    os.environ[testdrive.AUTOSTART_ENV] = "1"  # as `umbriel -s` of the start script starts it
    app.activate()  # started again, now in the build's test session
    spin(400)
    # its window comes to the front through the build's IPC, looked at once more, then left alone
    for _ in range(40):
        if focus.exists():
            break
        spin(50)
    spin(int(testdrive.FOCUS_FOLLOW_UP * 1000) + 400)
    assert [line for line in msgs.read_text().splitlines() if "window-focus" in line] == ["msg window-focus w7"]
    assert testdrive.AUTOSTART_ENV not in os.environ  # programs started from UmbrielMod do not inherit it
    win = MainWindow._current
    ctx = win.ctx
    assert umbriel.in_test_session() and umbriel.session_binary() == str(ok.binary)
    assert ctx.build.id == ok.id and ctx.cfg.main.path == ok.config and ctx.live
    assert "layout.new_option" in ctx.schema.options
    assert umbriel.running_config() == str(ok.session_config) and preview.is_active(ctx.cfg)
    assert win.build_banner.get_revealed() and win.build_banner.get_title().startswith("Test session of PR #753")
    assert not win.build_banner.get_button_label()
    umbriel.msg("focus-left")
    assert "msg focus-left" in msgs.read_text()  # talks to the build, the compositor of this session
    # no way back from here
    errors = []
    win.error_dialog = lambda heading, body, **kw: errors.append(heading)
    win.edit_for(None)
    assert errors == ["Cannot switch in a test session"] and MainWindow._current is win
    win.activate_action("win.show-test-drive", None) if not win._row_of("testdrive").get_visible() else None
    win.sidebar.select_row(win._row_of("testdrive"))
    spin()
    page = win._pages["testdrive"]
    assert not page.edit_for.get_sensitive() and page.edit_for.get_selected() == 1
    built = next(r for r in page._build_rows if isinstance(r, Adw.ExpanderRow) and r.get_title().startswith("PR"))
    titles = [r.get_title() for r in descendants(built) if isinstance(r, Adw.ButtonRow)]
    assert "Edit for this build" not in titles, titles
    # saving writes the copy, which this session's compositor loads through the session file
    ctx.set(ctx.cfg.main, ("layout", "gap"), 12)
    assert win.save()
    assert "gap = 12" in ok.config.read_text() and cfg_path.read_text() == real_text
    assert ok.session_config.is_file()
    win.close()
    spin()


MIGRATE_FIX = Path(__file__).resolve().parent / "fixtures" / "migrate"
SHORTCUTS_EXTRA = '\n[global_shortcuts."org.example.Voice"]\nmute = "Mod+Q"\n'


class FakeShortcuts:
    """A compositor IPC socket that answers the global-shortcut and input-capture commands
    of Umbriel 1.0 (docs/user/ipc.md) and forgets what is revoked, as Umbriel does."""

    def __init__(self):
        import json
        import socketserver
        import tempfile
        import threading

        self.old, self.requests = False, []
        self.apps = [{"application": "org.example.Voice", "live": True, "shortcuts": [
            {"id": "push-to-talk", "description": "Talk while held", "trigger": "Super+Shift+M", "candidate": None,
             "source": "stored", "conflict": "none", "session": 3, "pending": False},
            {"id": "mute", "description": "Mute", "trigger": "Super+Q", "candidate": None, "source": "config",
             "conflict": "none", "session": 3, "pending": False}]}]
        self.grants = [{"id": "g1", "application": "org.deskflow.deskflow", "capabilities": 3, "persist_mode": 2},
                       {"id": "g2", "application": "", "capabilities": 2, "persist_mode": 0}]
        self.dir = tempfile.mkdtemp(prefix="umb-")
        self.path = f"{self.dir}/umbriel.sock"
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = json.loads(self.rfile.readline())
                fake.requests.append(request)
                self.wfile.write(json.dumps(fake.answer(request["cmd"], request.get("args") or [])).encode() + b"\n")

        self.server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, cmd: str, args: list[str]) -> dict:
        if self.old:
            return {"err": f"unknown command: {cmd}"}
        if cmd == "global-shortcuts":
            return {"ok": self.apps}
        if cmd == "input-capture-permissions":
            return {"ok": self.grants}
        if cmd == "global-shortcuts-revoke" and len(args) == 1:
            self.apps = [a for a in self.apps if args[0] not in ("all", a["application"])]
            return {"ok": True}
        if cmd == "input-capture-revoke" and len(args) == 1:
            if args[0] != "all" and not any(g["id"] == args[0] for g in self.grants):
                return {"err": "unable to revoke input capture permission (invalid id or state write failed)"}
            self.grants = [g for g in self.grants if args[0] not in ("all", g["id"])]
            return {"ok": True}
        return {"err": f"unknown command: {cmd}"}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


def check_umbriel_1_0(work: Path) -> None:
    """Umbriel 1.0: settings older versions spelled differently are switched (one at its finding, all
    from the banner after the diff), the Global shortcuts page, and revoking on the Permissions page."""
    import json
    import os

    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.diagnostics import render_path
    from umbrielmod.diff_dialog import DiffDialog
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import ProblemsGroup, find_option_row
    from umbrielmod.window import MainWindow, page_for_section

    old = (MIGRATE_FIX / "old-config.toml").read_text()
    recorded = umbriel.parse_validate_json((MIGRATE_FIX / "validate-1.0.0.json").read_text()).diagnostics
    old_lines = old.splitlines()

    def check(path: str) -> umbriel.Validation:
        """Umbriel 1.0's findings for the old configuration (recorded), each while its line is still there."""
        if Path(path).parent.name != "umbriel":
            return umbriel.Validation([])
        lines = Path(path).read_text().splitlines()
        out = []
        for d in recorded:
            line = old_lines[d.line - 1]
            if line in lines:
                out.append(umbriel.Diagnostic(d.severity, d.message, path, lines.index(line) + 1, d.column))
        return umbriel.Validation(out)

    umbriel.check = check
    umbriel.available = lambda: True
    umbriel.layers = list
    umbriel.outputs = list
    fake = FakeShortcuts()
    os.environ["UMBRIEL_SOCKET"] = fake.path
    cfg_path = work / "old" / "umbriel" / "config.toml"
    cfg_path.parent.mkdir(parents=True)
    text = old + SHORTCUTS_EXTRA
    cfg_path.write_text(text)
    ctx = AppContext(Config(cfg_path), Schema(json.loads((MIGRATE_FIX / "schema-1.0.0.json").read_text())),
                     Docs.load())
    ctx._actions = umbriel.parse_actions((MIGRATE_FIX / "msg-help-1.0.0.txt").read_text())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest.umbriel10",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    wait_for(lambda: len(ctx.diagnostics) == len(recorded))

    def shown() -> Adw.Dialog | None:
        spin()
        return win.get_visible_dialog()

    def go(pid: str):
        win.sidebar.select_row(win._row_of(pid))
        spin()
        return win._pages[pid]

    # the banner counts what can be switched: all but the workspace by name and output and the typo,
    # and the two button_icons keys are one button_glyph
    n = len(ctx.migrations())
    assert n == len(recorded) - 3, [render_path(f.path) for f in ctx.migrations()]
    assert win.migrate_banner.get_revealed()
    assert win.migrate_banner.get_title() == f"{n} settings use names from older Umbriel versions"

    # one finding without a row: "Switch to …" at it, one undo step, nothing written
    page = go(page_for_section("input"))
    rows = [r for g in descendants(page) if isinstance(g, ProblemsGroup) for r in g.rows
            if r.item.path == ("input", "mouse", "scroll_wheel_step")]
    (row,) = rows
    assert row.migrate_button is not None and row.remove_button is None
    # a long target: the button says "Switch", the subtitle and the tooltip say where to
    assert row.migrate_button.get_child().get_label() == "Switch"
    assert "Switch to layout.scrolling.scroll_step" in row.get_subtitle()
    assert row.migrate_button.get_tooltip_text().startswith("Switch to layout.scrolling.scroll_step\n")
    row.migrate_button.emit("clicked")
    assert toasts[-1] == "input.mouse.scroll_wheel_step switched – Undo brings it back", toasts
    now = ctx.cfg.main.as_string()
    assert "scroll_wheel_step" not in now and "scroll_step = 80 # coarser wheel steps" in now, now
    wait_for(lambda: len(ctx.diagnostics) == len(recorded) - 1)
    assert win.migrate_banner.get_title() == f"{n - 1} settings use names from older Umbriel versions"
    win.undo()
    assert ctx.cfg.main.as_string() == text
    wait_for(lambda: len(ctx.diagnostics) == len(recorded))

    # a changed default is announced at its row while the configuration leaves it unset
    page = go(page_for_section("animation"))
    dim = find_option_row(page, ("animation", "dim_unfocused", "enabled"))
    assert dim is not None
    assert any("Umbriel changed the default" in (i.get_tooltip_text() or "") for i in hint_icons(dim))

    # "Switch all": the diff first; Cancel changes nothing, "Switch" all in one go
    win.migrate_banner.emit("button-clicked")
    dlg = shown()
    assert isinstance(dlg, DiffDialog) and dlg.mode == "migrate", dlg
    assert dlg.get_title() == "Switch to the new names?"
    assert any("1fbc21af" in w.get_label() for w in descendants(dlg) if isinstance(w, Gtk.Label))
    dlg.buttons["cancel"].emit("clicked")
    assert shown() is None and ctx.cfg.main.as_string() == text
    win.migrate_banner.emit("button-clicked")
    dlg = shown()
    dlg.buttons["accept"].emit("clicked")
    assert shown() is None and toasts[-1] == f"{n} settings switched – Undo brings them back", toasts
    wait_for(lambda: len(ctx.diagnostics) == 2)
    assert not win.migrate_banner.get_revealed()
    now = ctx.cfg.main.as_string()
    assert "# focus follows the pointer" in now and 'follows_mouse = "sloppy"' in now and '"spawn kitty"' in now
    assert cfg_path.read_text() == text  # nothing saved yet
    win.undo()
    assert ctx.cfg.main.as_string() == text

    # Global shortcuts: one group per application, the override's clash with a keybind
    page = go("global_shortcuts")
    groups = [g for g in page._groups if hasattr(g, "application")]
    assert [g.application for g in groups] == ["org.example.Voice"]
    rows = {r.entry.id: r for r in descendants(groups[0]) if hasattr(r, "entry")}
    assert set(rows) == {"mute", "push-to-talk"}
    assert rows["mute"].clash_icon.has_css_class("error")
    assert "Keybind Mod+Q → window-close has this chord and wins" in rows["mute"].clash_icon.get_tooltip_text()
    assert not hasattr(rows["push-to-talk"], "clash_icon")

    # a new override: the recorder takes a chord, a bad one cannot be applied, the good one is one edit
    from umbrielmod.pages.global_shortcuts import ShortcutDialog

    dlg = ShortcutDialog(ctx, None, None, page)
    dlg.present(win)
    spin()
    dlg.app_row.set_text("org.example.Recorder")
    dlg.id_row.set_text("start")
    dlg.chord.set_text("Mod+Shift")
    assert not dlg.apply_btn.get_sensitive() and dlg.problem_rows
    dlg.recorder.button.set_active(True)
    dlg.recorder.on_key(None, Gdk.KEY_r, 0, Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.SHIFT_MASK)
    assert dlg.chord.get_text() == "Mod+Shift+R" and dlg.apply_btn.get_sensitive()
    dlg.chord.set_text("Super+Shift+M")  # what org.example.Voice holds now
    assert [r.get_title() for r in dlg.problem_rows] == ["org.example.Voice / push-to-talk uses this chord now"]
    dlg.chord.set_text("Mod+Shift+R")
    dlg.apply_btn.emit("clicked")
    spin()
    now = ctx.cfg.main.as_string()
    assert '[global_shortcuts."org.example.Recorder"]\nstart = "Mod+Shift+R"' in now, now
    assert [g.application for g in page._groups if hasattr(g, "application")] == [
        "org.example.Voice", "org.example.Recorder"]
    win.undo()
    assert ctx.cfg.main.as_string() == text

    # Permissions: revoking asks first and acts on the running Umbriel
    page = go("permissions")
    rows = [r for r in descendants(page) if hasattr(r, "revoke_button")]
    assert [getattr(r, "application", None) or r.grant_id for r in rows] == ["org.example.Voice", "g1", "g2"]
    rows[1].revoke_button.emit("clicked")
    page.question.emit("response", "cancel")
    page.question.force_close()
    assert not any(r["cmd"].endswith("revoke") for r in fake.requests)
    rows[0].revoke_button.emit("clicked")
    assert page.question.get_heading() == "Revoke the global shortcuts of org.example.Voice?"
    page.question.emit("response", "revoke")
    page.question.force_close()
    spin()
    assert {"cmd": "global-shortcuts-revoke", "args": ["org.example.Voice"]} in fake.requests
    assert toasts[-1] == "Global shortcuts of org.example.Voice revoked", toasts
    rows = [r for r in descendants(page) if hasattr(r, "revoke_button")]
    assert [r.grant_id for r in rows] == ["g1", "g2"]
    rows[0].revoke_button.emit("clicked")
    page.question.emit("response", "revoke")
    page.question.force_close()
    spin()
    assert fake.requests[-3] == {"cmd": "input-capture-revoke", "args": ["g1"]}, fake.requests[-4:]
    assert toasts[-1] == "Input capture permission of org.deskflow.deskflow revoked"
    assert ctx.cfg.main.as_string() == text and cfg_path.read_text() == text  # the configuration untouched

    # an Umbriel without these commands: the overrides only, and a note
    fake.old = True
    page.refresh()
    notes = [r.get_title() for r in descendants(page) if isinstance(r, Adw.ActionRow)]
    assert notes.count("This Umbriel cannot list these permissions.") == 2, notes
    page = go("global_shortcuts")
    page.refresh(query=True)
    assert page.status.get_visible() and "cannot list" in page.status_row.get_title()
    assert [g.application for g in page._groups if hasattr(g, "application")] == ["org.example.Voice"]
    win.close()
    spin()
    fake.close()


def check_include_editing(work: Path) -> None:
    """#63: unlock an included file, edit its values on the pages, and split the main file."""
    from umbrielmod import diff_dialog, settings, split, umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.files_dialog import SplitDialog
    from umbrielmod.pages.keybinds import KeybindDialog
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import OptionBinding, TargetGroup, find_option_row
    from umbrielmod.window import PAGES, MainWindow

    if shutil.which("umbriel") is None:  # the schema comes from the umbriel binary
        sys.exit(SKIP)
    real_check, checked = umbriel.check, []

    def check_copy(path: str):
        result = real_check(path)  # the real `umbriel config validate` on the scratch copy
        checked.append((sorted(f.name for f in Path(path).parent.glob("*.toml")), result))
        return result

    umbriel.check = check_copy
    settings.set(diff_dialog.SETTING, True)  # saving shows the changes first
    cfg_dir = work / "cfg"
    cfg_dir.mkdir()
    main = cfg_dir / "config.toml"
    main.write_text('[include]\nfiles = ["binds.toml"]\n\n[general]\nautostart = ["kitty"]\n\n'
                    '[layout]\ngap = 4\n')
    binds = cfg_dir / "binds.toml"
    binds.write_text('[keybinds]\n"Mod+X" = "spawn foot"\n\n[[window_rule]]\nmatch.app_id = "kitty"\n'
                     'opacity = 0.9\n\n[output."DP-1"]\nscale = 1.5\n')
    cfg = Config(main)
    ctx = AppContext(cfg, Schema.load(), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    spin(300)

    def show_all() -> None:
        for pid, *_rest in PAGES:
            win.sidebar.select_row(win._row_of(pid))
            spin(30)

    def targets(page: str) -> list[TargetGroup]:
        return [w for w in descendants(win._pages[page]) if isinstance(w, TargetGroup) and w.get_visible()]

    show_all()
    assert not targets("keybinds")

    # the menu's overview: a switch per included file, off by default
    files = win.show_config_files()
    spin()
    row = files.switches["binds.toml"]
    assert row.get_sensitive() and not row.get_active()
    row.set_active(True)
    spin(300)
    assert [f.path.name for f in cfg.editable_files()] == ["binds.toml", "config.toml"]

    # "Split into files…" from that dialog, with the sidebar's names for the new files
    names = {s: split.default_file(s, files.pages)
             for s in ("keybinds", "window_rule", "layer_rule", "output", "appearance", "colors")}
    assert names == {"keybinds": "keybinds.toml", "window_rule": "rules.toml", "layer_rule": "rules.toml",
                     "output": "outputs.toml", "appearance": "appearance.toml", "colors": "appearance.toml"}, names
    assert set(names.values()) <= split.PRESELECTED
    files.split_row.emit("activated")
    spin(300)
    opened = win.get_visible_dialog()
    assert isinstance(opened, SplitDialog), opened
    opened.force_close()
    spin()
    show_all()
    win.sidebar.select_row(win._row_of("keybinds"))
    spin()
    assert targets("keybinds")

    # a new keybind goes to the file that has [keybinds]; an edited one stays there
    dlg = KeybindDialog(ctx, None, lambda: None)
    assert dlg.tf is None and cfg.new_entry_file("keybinds").path.name == "binds.toml"
    KeybindDialog(ctx, "Mod+X", lambda: None)

    # the split shows its changes first and is one undo step
    dialog = SplitDialog(ctx, [("general", ("general",)), ("layout", ("layout",))])
    dialog.present(win)
    assert set(dialog.rows) == {"general", "layout"}, set(dialog.rows)
    check, entry = dialog.rows["layout"]
    check.set_active(True)
    entry.set_text("look.toml")
    dialog.rows["general"][0].set_active(False)
    diff = dialog.preview()
    assert isinstance(diff, diff_dialog.DiffDialog), dialog.problem.get_label()
    diff.buttons["accept"].emit("clicked")
    spin(300)
    assert sorted(f.path.name for f in cfg.files) == ["binds.toml", "config.toml", "look.toml"], cfg.files
    assert "[layout]" not in cfg.main.as_string() and find_option_row(win, ("layout", "gap")) is not None
    assert not (cfg_dir / "look.toml").exists()
    show_all()
    win.lookup_action("undo").activate(None)
    spin(300)
    assert "[layout]" in cfg.main.as_string() and "look.toml" not in cfg.main.as_string()
    win.lookup_action("redo").activate(None)
    spin(300)

    # saving: the review lists the new file, the validated copy has it, and it is written
    checked.clear()
    win.lookup_action("save").activate(None)
    spin(500)
    review = win.get_visible_dialog()
    assert isinstance(review, diff_dialog.DiffDialog) and review.mode == "save", review
    assert [d.status for d in review.changes.files if d.label == "look.toml"] == ["new"], review.changes.files
    review.buttons["accept"].emit("clicked")
    spin(500)
    assert checked and "look.toml" in checked[-1][0] and checked[-1][1].ok, checked
    assert "[layout]" in (cfg_dir / "look.toml").read_text() and '"look.toml"' in main.read_text()
    assert "[layout]" not in main.read_text() and not cfg.dirty
    # a rule of an include at the same index does not lock a row of the main file's rule
    rules = work / "rules"
    rules.mkdir()
    (rules / "config.toml").write_text('[include]\nfiles = ["more.toml"]\n\n[[window_rule]]\nmatch.app_id = "a"\n')
    (rules / "more.toml").write_text('[[window_rule]]\nmatch.app_id = "b"\nopacity = 0.5\n')
    other = AppContext(Config(rules / "config.toml"), ctx.schema, ctx.docs)
    binding = OptionBinding(other, None, ("window_rule", 0, "opacity"), other.cfg.main)
    assert binding.foreign is None and binding.shadowed is None and not binding.is_set

    again = Config(main)
    assert again.is_unlocked(next(f for f in again.files if f.path.name == "look.toml"))
    assert again.merged()["layout"]["gap"] == 4
    win.close()
    spin()


def check_profiles(work: Path) -> None:
    """5j: save the configuration as a profile, load it (changes always shown first, unsaved edits asked
    about), export and import it, and no loading where the configuration cannot be written."""
    from umbrielmod import profiles, umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.diff_dialog import DiffDialog
    from umbrielmod.docs import Docs
    from umbrielmod.profiles_dialog import ProfilesDialog
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    umbriel.check = lambda path: umbriel.Validation([], "")
    cfg_dir = work / "cfg"
    cfg_dir.mkdir()
    main = cfg_dir / "config.toml"
    main.write_text('[include]\nfiles = ["extra.toml"]\n\n[layout]\ngap = 4\n')
    extra = cfg_dir / "extra.toml"
    extra.write_text('[general]\nmod_key = "Super"\n')
    cfg = Config(main)
    ctx = AppContext(cfg, Schema(RESTART_SCHEMA), Docs.load())
    cfg.set_unlocked(cfg.files[1], True)
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    toasts: list[str] = []
    win.toast = toasts.append
    ctx.toast = toasts.append
    win.present()
    spin(300)

    def shown() -> Adw.Dialog | None:
        spin()
        return win.get_visible_dialog()

    def answer(rid: str, heading: str | None = None) -> Adw.AlertDialog:
        dlg = shown()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        assert heading is None or dlg.get_heading() == heading, dlg.get_heading()
        dlg.emit("response", rid)
        dlg.force_close()
        spin()
        return dlg

    win.lookup_action("profiles").activate(None)
    dialog = shown()
    assert isinstance(dialog, ProfilesDialog) and dialog.profiles == [], dialog

    # "Save current configuration as profile…": a name, then it is listed
    dialog.save_row.emit("activated")
    name = shown()
    assert isinstance(name, Adw.AlertDialog) and not name.get_response_enabled("ok")
    name.entry.set_text("Base")
    answer("ok", "Save as profile")
    assert [p.name for p in dialog.profiles] == ["Base"], dialog.profiles
    assert {f.path for f in dialog.profiles[0].files} == {"config.toml", "extra.toml"}

    # with unsaved edits: asked whether to save them first
    ctx.set(cfg.main, ("layout", "gap"), 9)
    dialog.save_row.emit("activated")
    answer("save", "Unsaved changes")
    assert "gap = 9" in main.read_text() and not cfg.dirty
    answer("cancel", "Save as profile")

    # loading: the changes are shown although the review before saving is off
    ctx.set(cfg.main, ("layout", "gap"), 12)
    dialog.load(dialog.profiles[0])
    answer("discard", "Unsaved changes")
    review = shown()
    assert isinstance(review, DiffDialog) and review.mode == "profile", review
    assert [d.label for d in review.changes.files] == ["config.toml"], review.changes.files
    review.buttons["accept"].emit("clicked")
    spin(300)
    assert "gap = 4" in main.read_text() and cfg.main.get(("layout", "gap")) == 4 and not cfg.dirty
    assert toasts[-1] == "Profile “Base” loaded", toasts
    autos = [p for p in dialog.profiles if p.automatic]
    assert len(autos) == 1 and "gap = 9" in autos[0].main.text, dialog.profiles
    dialog.load(next(p for p in dialog.profiles if p.name == "Base"))
    assert toasts[-1] == "The profile matches the configuration" and shown() is dialog

    # export and import: a name in use is asked about, an imported profile says it may start programs
    base = next(p for p in dialog.profiles if p.name == "Base")
    archive = work / "base.umbrielmod-profile.tar.gz"
    dialog.export(base, archive)
    assert archive.is_file() and toasts[-1].startswith("Profile exported")
    dialog.import_from(archive)
    answer("rename", "Replace profile?")
    name = shown()
    name.entry.set_text("Shared")
    answer("ok", "Import as")
    shared = next(p for p in dialog.profiles if p.name == "Shared")
    assert shared.imported and "imported" in toasts[-1]
    extra.write_text('[general]\nmod_key = "Alt"\n')
    cfg.reload()
    review = dialog.review(shared)
    assert "was imported" in review_body(review), review_body(review)
    review.buttons["cancel"].emit("clicked")
    spin()
    assert 'mod_key = "Alt"' in extra.read_text()  # cancelled: nothing written

    # deleting asks first
    dialog.delete(shared)
    answer("delete", "Delete profile?")
    assert all(p.name != "Shared" for p in dialog.profiles)
    dialog.force_close()
    win.close()
    spin()

    # a configuration that cannot be written: loading is turned off and says why
    ro = work / "ro"
    ro.mkdir()
    (ro / "config.toml").write_text("[layout]\ngap = 2\n")
    ro.chmod(0o555)
    try:
        ctx2 = AppContext(Config(ro / "config.toml"), Schema(RESTART_SCHEMA), Docs.load())
        win2 = MainWindow(app, ctx2)
        win2.toast = toasts.append
        win2.present()
        spin(300)
        dlg2 = win2.show_profiles()
        spin()
        assert dlg2.blocker and all(not b.get_sensitive() for b in dlg2.load_buttons.values()), dlg2.blocker
        assert dlg2.load_buttons  # the profiles of before are listed (saving and export still work)
        assert profiles.blocker(ctx2.cfg) == dlg2.blocker
        dlg2.force_close()
        win2.close()
        spin()
    finally:
        ro.chmod(0o755)


A11Y_SCHEMA = {"options": RESTART_SCHEMA["options"] + [
    {"path": "environment", "type": "table"},
    {"path": "environment.<name>", "type": "string"},
    {"path": "colors", "type": "table"},
    {"path": "colors.background", "type": "color"},
    {"path": "animation", "type": "table"},
    {"path": "animation.beziers", "type": "map"},
    {"path": "animation.beziers.<name>", "type": "float_array", "format": "bezier"},
    {"path": "keybinds", "type": "map"},
    {"path": "keybinds.<name>", "type": "string_or_table", "format": "action"},
    {"path": "window_rule[].match.app_id", "type": "string_or_string_array", "format": "regex"},
    {"path": "window_rule[].opacity", "type": "float", "min": 0.0, "max": 1.0},
    {"path": "layer_rule", "type": "array_of_tables"},
    {"path": "layer_rule[].match.namespace", "type": "string_or_string_array", "format": "regex"},
    {"path": "output", "type": "map"},
    {"path": "output.<name>", "type": "table"},
    {"path": "output.<name>.mode", "type": "string", "format": "output_mode"},
    {"path": "output.<name>.position", "type": "int_array", "min": -100000, "max": 100000},
    {"path": "output.<name>.scale", "type": "float", "min": 0.25, "max": 4.0},
]}

A11Y_CONFIG = """\
[general]
autostart = ["kitty"]

[environment]
QT_QPA_PLATFORM = "wayland"

[animation.beziers]
smooth = [0.25, 0.1, 0.25, 1.0]

[keybinds]
"Mod+Return" = "spawn foot"

[[window_rule]]
match.app_id = '^org\\.gnome\\.Nautilus$'
opacity = 0.9

[[window_rule]]
match.app_id = "firefox"

[[layer_rule]]
match.namespace = "waybar"
"""


def _visible_text(widget: Gtk.Widget) -> str:
    """Text a widget shows (its own label or a label inside it, as in Adw.ButtonContent)."""
    own = widget.get_label() if hasattr(widget, "get_label") else None
    if own:
        return own
    return "".join(w.get_label() for w in descendants(widget) if isinstance(w, Gtk.Label) and w.get_visible())


def a11y_problems(root: Gtk.Widget) -> tuple[list[str], int, int]:
    """Icon-only buttons without a name and unnamed icons a screen reader would read as "image".

    Returns the problems, how many icon buttons and how many icons were looked at."""
    label, hidden = Gtk.AccessibleProperty.LABEL, Gtk.AccessibleRole.PRESENTATION
    problems, buttons, icons = [], 0, 0
    for w in descendants(root):
        parent = w.get_parent()
        if isinstance(w, (Gtk.Button, Gtk.MenuButton)):
            if isinstance(parent, Gtk.MenuButton) or isinstance(parent, Gtk.SpinButton) or not w.get_visible():
                continue  # the button inside a menu button is named by it; spin buttons name their own
            if (w.get_icon_name() or "").startswith("adw-"):
                continue  # libadwaita's own (the apply button of an entry row)
            text = _visible_text(w).strip()
            if len(text) > 2:  # a word; "?" or "Aa" is a glyph a screen reader spells out
                continue
            buttons += 1
            if not Gtk.test_accessible_has_property(w, label):
                icon = next((i.get_icon_name() for i in descendants(w) if isinstance(i, Gtk.Image)), None)
                problems.append(f"{type(w).__name__} {icon or text!r} ({w.get_tooltip_text()!r}) in "
                                f"{'/'.join(type(a).__name__ for a in list(_ancestors(w))[:4])} has no accessible label")
        elif isinstance(w, Gtk.Image) or (isinstance(w, Gtk.Label) and w.has_css_class("tabler")):
            if any(isinstance(a, (Gtk.Button, Gtk.MenuButton)) for a in _ancestors(w)):
                continue  # part of a button: the button is named
            if isinstance(w, Gtk.Image) and w.get_storage_type() == Gtk.ImageType.EMPTY:
                continue
            if any(isinstance(a, Gtk.Switch) for a in _ancestors(w)):
                continue  # the on/off marks of a switch
            icons += 1
            if w.get_accessible_role() != hidden and not Gtk.test_accessible_has_property(w, label):
                name = w.get_icon_name() if isinstance(w, Gtk.Image) else "tabler glyph"
                problems.append(f"icon {name} ({w.get_tooltip_text()!r}) is neither named nor hidden")
    return problems, buttons, icons


def _ancestors(widget: Gtk.Widget):
    w = widget.get_parent()
    while w is not None:
        yield w
        w = w.get_parent()


def schema_window(work: Path, outputs: list | None = None, *, catch_toasts: bool = True):
    """The main window on A11Y_CONFIG with A11Y_SCHEMA, no umbriel binary; ``outputs`` stand in
    for the connected ones (never the session's). Returns the window, its context and the toasts
    (with ``catch_toasts`` the texts, instead of the window showing them)."""
    from umbrielmod import umbriel
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    umbriel.outputs = lambda: list(outputs or [])
    umbriel._mode_keywords = umbriel.MODE_KEYWORDS
    umbriel.check = lambda path: umbriel.Validation([], "")  # no umbriel binary needed to validate and save
    cfg_path = work / "cfg" / "config.toml"
    cfg_path.parent.mkdir()
    cfg_path.write_text(A11Y_CONFIG)
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    ctx = AppContext(Config(cfg_path), Schema(A11Y_SCHEMA), Docs.load())
    toasts: list[str] = []
    win = MainWindow(app, ctx)
    if catch_toasts:
        win.toast = toasts.append
        ctx.toast = toasts.append
    win.present()
    spin(300)
    return win, ctx, toasts


def fixture_outputs() -> list:
    from umbrielmod import umbriel

    return umbriel.parse_outputs_json((Path(__file__).resolve().parent / "fixtures" / "umbriel-outputs.json").read_text())


def check_regex_field(work: Path) -> None:
    """(f) a rule's regex shows as typed (no quotes, single backslashes) and is saved escaped."""
    win, ctx, _toasts = schema_window(work)
    win.sidebar.select_row(win._row_of("window_rule"))
    spin()
    page = win._pages["window_rule"]
    for w in descendants(page):
        if isinstance(w, Adw.ExpanderRow):
            w.set_expanded(True)
    spin()
    row = next(w for w in descendants(page) if getattr(w, "option_path", None) == ("window_rule", 0, "match", "app_id"))
    entry = next(w for w in descendants(row) if isinstance(w, Gtk.Entry))
    assert entry.get_text() == r"^org\.gnome\.Nautilus$", entry.get_text()
    entry.set_text(r"^org\.gnome\.(Nautilus|Files)$")
    assert not entry.has_css_class("error")
    assert ctx.cfg.main.get(("window_rule", 0, "match", "app_id")) == r"^org\.gnome\.(Nautilus|Files)$"
    entry.set_text("[Ff]irefox")  # a bracket at the start is still a regex
    assert ctx.cfg.main.get(("window_rule", 0, "match", "app_id")) == "[Ff]irefox"
    entry.set_text('["firefox", "chromium"]')
    assert ctx.cfg.main.get(("window_rule", 0, "match", "app_id")) == ["firefox", "chromium"]
    entry.set_text(r"\d+ - Mozilla Firefox")
    assert win.save()
    saved = tomllib.loads((work / "cfg" / "config.toml").read_text())
    assert saved["window_rule"][0]["match"]["app_id"] == r"\d+ - Mozilla Firefox"
    second = next(w for w in descendants(page) if getattr(w, "option_path", None) == ("window_rule", 1, "match", "app_id"))
    assert next(w for w in descendants(second) if isinstance(w, Gtk.Entry)).get_text() == "firefox"


def check_accessibility(work: Path) -> None:
    """5l: every icon-only button has a name for screen readers, every icon is named or hidden, on every page."""
    assert os.environ.get("GTK_A11Y") == "test", "needs GTK's test accessibility backend"
    win, ctx, _toasts = schema_window(work, fixture_outputs())
    problems, buttons, icons = [], 0, 0
    i = 0
    while (row := win.sidebar.get_row_at_index(i)) is not None:
        i += 1
        if not row.get_visible():
            continue
        win.sidebar.select_row(row)
        spin(200)
        page = win._pages.get(row.page_id)
        if page is None:
            continue
        for w in descendants(page):  # open every entry: their rows count too
            if isinstance(w, Adw.ExpanderRow):
                w.set_expanded(True)
        spin(100)
        found, b, n = a11y_problems(page)
        problems += [f"{row.page_id}: {p}" for p in found]
        buttons, icons = buttons + b, icons + n
    found, b, n = a11y_problems(win)  # header bars, sidebar, search bar
    problems += [f"window: {p}" for p in found]
    # dialogs: the first field has the focus, not "Cancel"; their buttons are named as well
    from umbrielmod.pages.keybinds import KeybindDialog
    from umbrielmod.profiles_dialog import ProfilesDialog

    def focused(dlg) -> Gtk.Widget | None:
        return dlg.get_focus()

    dlg = KeybindDialog(ctx, None, lambda: None)
    dlg.present(win)
    spin(300)
    assert focused(dlg) is dlg.combo or dlg.combo in _ancestors(focused(dlg)), focused(dlg)
    problems += [f"keybind dialog: {p}" for p in a11y_problems(dlg)[0]]
    dlg.force_close()
    spin()
    profiles = ProfilesDialog(win)
    profiles.present(win)
    spin(300)
    problems += [f"profiles dialog: {p}" for p in a11y_problems(profiles)[0]]
    ask = profiles._ask_name("Name", "mine", lambda _n: None)
    spin(300)
    assert focused(ask) is ask.entry or ask.entry in _ancestors(focused(ask)), focused(ask)
    ask.force_close()
    profiles.force_close()
    spin()
    assert not problems, "\n".join(dict.fromkeys(problems))
    assert buttons > 40 and icons > 100, (buttons, icons)  # the walk really saw the pages
    # (c) entries order their suffixes alike: findings, then actions, then delete
    from umbrielmod.pages.schema_page import AoTGroup, MapGroup

    entry_buttons = {"Move up (later entries override earlier ones)", "Move down", "Duplicate", "Delete"}

    def suffixes(row) -> list[str]:
        return ["findings" if w is row.diag_marker else w.get_tooltip_text() for w in descendants(row)
                if w is row.diag_marker or isinstance(w, Gtk.Button) and w.get_tooltip_text() in entry_buttons]

    rule = next(w for w in descendants(win._pages["layer_rule"]) if isinstance(w, AoTGroup))
    entry = next(w for w in descendants(rule) if isinstance(w, Adw.ExpanderRow))
    assert suffixes(entry) == ["findings", "Move up (later entries override earlier ones)", "Move down", "Duplicate",
                               "Delete"], suffixes(entry)
    beziers = next(w for w in descendants(win._pages["animation"]) if isinstance(w, MapGroup))
    smooth = next(w for w in descendants(beziers) if getattr(w, "option_path", None) == ("animation", "beziers", "smooth"))
    tips = [w.get_tooltip_text() for w in descendants(smooth) if isinstance(w, Gtk.Button) and w.get_visible()]
    assert tips[-2:] == ["Delete entry", tips[-1]] and tips[-1].startswith("Open the Umbriel documentation"), tips
    # a list row is an expander row too: reset, then documentation, as on a plain row
    autostart = next(w for w in descendants(win._pages["general"])
                     if getattr(w, "option_path", None) == ("general", "autostart"))
    assert isinstance(autostart, Adw.ExpanderRow)
    tips = [w.get_tooltip_text() for w in descendants(autostart) if isinstance(w, Gtk.Button)
            and w.get_tooltip_text() and w.get_ancestor(Adw.EntryRow) is None]
    assert tips[0] == "Reset to default (removes the key)" and tips[1].startswith("Open the Umbriel documentation"), tips


def check_outputs_keyboard(work: Path) -> None:
    """5l: outputs are selected with Tab and moved with the arrow keys; focus and selection stay after the move."""
    import dataclasses

    from umbrielmod.pages import outputs

    first = fixture_outputs()[0]
    second = dataclasses.replace(first, name="DP-9", config_name="", description="Second (DP-9)",
                                 position=(first.logical_size()[0], 0))
    outputs.KEY_COMMIT_MS = 200
    win, ctx, _toasts = schema_window(work, [first, second], catch_toasts=False)
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    page = win._pages["outputs"]
    arr = page.arrangement
    assert arr.get_focusable() and arr.selected is None
    # Tab into the arrangement selects the first output, the next Tab the second, the one after leaves
    assert arr.child_focus(Gtk.DirectionType.TAB_FORWARD) and arr.has_focus() and arr.selected == first.name
    assert arr.child_focus(Gtk.DirectionType.TAB_FORWARD) and arr.selected == "DP-9"
    assert not arr.child_focus(Gtk.DirectionType.TAB_FORWARD)
    assert arr.child_focus(Gtk.DirectionType.TAB_BACKWARD) and arr.selected == first.name
    start = list(arr.rects["DP-9"][:2])
    arr.child_focus(Gtk.DirectionType.TAB_FORWARD)
    assert arr._key(None, Gdk.KEY_Down, 0, Gdk.ModifierType(0))
    assert arr._key(None, Gdk.KEY_Right, 0, Gdk.ModifierType.SHIFT_MASK)
    assert not arr._key(None, Gdk.KEY_a, 0, Gdk.ModifierType(0))  # other keys are left alone
    assert arr.rects["DP-9"][:2] == [start[0] + 100, start[1] + 10]
    assert ctx.cfg.main.get(("output", "DP-9", "position")) is None  # written once the presses pause
    spin(500)
    assert ctx.cfg.main.get(("output", "DP-9", "position")) == [round(start[0]) + 100, 10]
    assert ctx.cfg.main.get(("output", first.name, "position")) == [0, 0]
    new = page.arrangement
    assert new is not arr, "the page is rebuilt after the move"
    assert new.selected == "DP-9" and new.has_focus(), (new.selected, new.has_focus())
    # (d) a second move does not queue a second "Positions updated" toast behind the first
    assert new._key(None, Gdk.KEY_Up, 0, Gdk.ModifierType(0))
    spin(500)
    titles = [t.get_title() for t in win._toast_queue.alive]
    assert titles.count("Positions updated – not saved yet") == 1, titles
    assert ctx.cfg.main.get(("output", "DP-9", "position")) == [round(start[0]) + 100, 0]
    # one move = one undo step
    win.lookup_action("undo").activate(None)
    spin()
    assert ctx.cfg.main.get(("output", "DP-9", "position")) == [round(start[0]) + 100, 10]


def check_outputs_click(work: Path) -> None:
    """A click on an output only selects it; dragging it moves it, unless it ends up where it was."""
    import dataclasses

    first = fixture_outputs()[0]
    second = dataclasses.replace(first, name="DP-9", config_name="", description="Second (DP-9)",
                                 position=(first.logical_size()[0], 0))
    win, ctx, toasts = schema_window(work, [first, second])
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    page = win._pages["outputs"]

    def drag(name: str, *steps: tuple[float, float]) -> None:
        arr = page.arrangement
        arr._view = scale, ox, oy = arr._compute_view(600, 240)
        x, y, w, h = arr.rects[name]
        arr._begin(None, ox + (x + w / 2) * scale, oy + (y + h / 2) * scale)
        assert arr.selected == name
        for dx, dy in steps:
            arr._update(None, dx, dy)
        arr._end()
        spin()

    before = ctx.cfg.main.as_string()

    def untouched() -> bool:
        return ctx.cfg.main.as_string() == before and not ctx.cfg.dirty and not ctx.cfg.undo_stack and not toasts

    drag("DP-9")
    assert untouched(), toasts
    drag("DP-9", (1, -2))  # the pointer shook while clicking
    assert untouched(), toasts
    drag("DP-9", (0, 60), (0, 0))  # dragged away and back again
    assert untouched(), toasts
    drag("DP-9", (0, 60))
    assert ctx.cfg.main.get(("output", "DP-9", "position"))[1] > 0 and len(toasts) == 1, toasts
    # an output on its own has nowhere to go
    from umbrielmod.pages.outputs import Arrangement

    moved: list[dict] = []
    alone = Arrangement(moved.append)
    alone.set_outputs({"DP-1": (0, 0, 1920, 1080)}, {})
    alone._view = (0.1, 0.0, 0.0)
    alone._begin(None, 50, 50)
    alone._update(None, 40, 30)
    alone._end()
    assert not moved and alone.rects["DP-1"][:2] == [0, 0]


def check_environment(work: Path) -> None:
    """(b) [environment] on the Configuration page: add, change and delete variables, values as strings."""
    from umbrielmod.pages.schema_page import MapGroup

    win, ctx, toasts = schema_window(work)
    win.sidebar.select_row(win._row_of("general"))
    spin()
    page = win._pages["general"]
    group = next(w for w in descendants(page) if isinstance(w, MapGroup) and w.path == ("environment",))
    assert "restarting Umbriel" in group.get_description(), group.get_description()

    def rows() -> dict:
        return {r.get_title(): r for r in descendants(group) if isinstance(r, Adw.ActionRow)
                and getattr(r, "option_path", None) is not None}

    row = rows()["QT_QPA_PLATFORM"]
    assert "Takes effect after restarting Umbriel" in row.get_subtitle(), row.get_subtitle()
    entry = next(w for w in descendants(row) if isinstance(w, Gtk.Entry))
    assert entry.get_text() == "wayland"
    entry.set_text("xcb")
    assert ctx.cfg.main.get(("environment", "QT_QPA_PLATFORM")) == "xcb"
    entry.set_text("")  # an empty value is a value, not a reset
    assert ctx.cfg.main.get(("environment", "QT_QPA_PLATFORM")) == ""
    # not "Reset to default" (a variable has none) but "Delete"
    names = {b.get_tooltip_text() for b in descendants(row) if isinstance(b, Gtk.Button) and b.get_visible()}
    assert "Delete entry" in names and "Reset to default (removes the key)" not in names, names
    # adding: a bad name is refused, a good one gets a row with an empty string
    assert not group._create("1-BAD") and toasts[-1] == "1-BAD is not a valid variable name"
    assert group._create("GDK_SCALE")
    spin()
    assert ctx.cfg.main.get(("environment", "GDK_SCALE")) == ""
    new = rows()["GDK_SCALE"]
    next(w for w in descendants(new) if isinstance(w, Gtk.Entry)).set_text("2")
    assert ctx.cfg.main.get(("environment", "GDK_SCALE")) == "2"  # a string, also when it looks like a number
    delete = next(b for b in descendants(rows()["QT_QPA_PLATFORM"]) if isinstance(b, Gtk.Button)
                  and b.get_tooltip_text() == "Delete entry")
    delete.emit("clicked")
    spin()
    assert "QT_QPA_PLATFORM" not in rows() and ctx.cfg.main.get(("environment", "QT_QPA_PLATFORM")) is None
    assert ctx.cfg.main.get(("environment",)) == {"GDK_SCALE": "2"}
    # the add popover keeps a bad name for fixing instead of closing
    add = next(w for w in descendants(group) if isinstance(w, Gtk.MenuButton))
    add.popup()
    spin()
    name = next(w for w in descendants(add.get_popover()) if isinstance(w, Gtk.Entry))
    name.set_text("NO SPACES")
    name.emit("activate")
    spin()
    assert name.has_css_class("error") and add.get_active(), "the popover stays open"
    name.set_text("OK_NAME")
    assert not name.has_css_class("error")
    name.emit("activate")
    spin()
    assert ctx.cfg.main.get(("environment", "OK_NAME")) == ""


def check_mode_labels(work: Path) -> None:
    """(e) the mode menu of an output shows its labels in full, in a narrow window too."""
    from umbrielmod import i18n, umbriel

    i18n.load("de")  # the German tags ("aktuell, bevorzugt") are the ones that were cut off
    connected = fixture_outputs()
    win, _ctx, _toasts = schema_window(work, connected)
    win.sidebar.select_row(win._row_of("outputs"))
    spin()
    page = win._pages["outputs"]
    row = next(w for w in descendants(page) if isinstance(w, Adw.ComboRow) and w.get_title() == i18n._("Mode"))
    current = next(i for i, m in enumerate(connected[0].modes) if m.current)
    full = connected[0].modes[current].label()  # after "Automatic" and the keywords
    assert "(aktuell)" in full, full  # in German, as reported

    def inside_a_word(label: Gtk.Label) -> bool:
        """Whether a line of ``label`` starts in the middle of a word ("Aut-om-atis-ch")."""
        layout = label.get_layout()
        text = layout.get_text().encode()
        return any(text[layout.get_line_readonly(i).start_index - 1:][:1] != b" "
                   for i in range(1, layout.get_line_count()))

    automatic = i18n._("Automatic (preferred mode)")
    for selected, label in ((current + 1 + len(umbriel.MODE_KEYWORDS), full), (0, automatic)):
        row.set_selected(selected)
        for width in (1200, 1024, 900):
            win.set_default_size(width, 800)
            spin(300)
            shown = [w for w in descendants(row)
                     if isinstance(w, Gtk.Label) and w.get_label() == label and w.get_mapped()]
            assert shown, f"{label!r} not shown at {width} px"
            cut = [w.get_label() for w in shown if w.get_layout().is_ellipsized()]
            assert not cut, f"cut off at {width} px: {cut}"
            broken = [w.get_label() for w in shown if inside_a_word(w)]
            assert not broken, f"broken inside a word at {width} px: {broken}"


def check_dialog_width(work: Path) -> None:
    """(g) questions with details are wide enough to read them, but never wider than the window."""
    win, _ctx, _toasts = schema_window(work)

    def shown_width(dlg) -> int:
        """The width of the dialog's sheet once its opening animation is over."""
        widths = []
        for _i in range(40):
            spin(100)
            widths.append(max((w.get_width() for w in descendants(dlg) if w.get_css_name() == "sheet"), default=0))
            if len(widths) > 3 and widths[-1] == widths[-2] == widths[-3] > 0:
                break
        return widths[-1]

    def sheet_width(ask) -> int:
        ask()
        dlg = win.get_visible_dialog()
        assert isinstance(dlg, Adw.AlertDialog), dlg
        width = shown_width(dlg)
        dlg.force_close()
        spin(600)
        return width

    details = "\n".join(f"window_rule[{i}].match.app_id: unknown key in {work}/cfg/config.toml" for i in range(8))

    def with_details():
        win._ask("Umbriel reports warnings", "Save anyway?", [("cancel", "Cancel"), ("save", "Save anyway")],
                 lambda _r: None, details=details)

    def short():
        win._ask("Discard?", "Really?", [("cancel", "Cancel"), ("ok", "OK")], lambda _r: None)

    win.set_default_size(1200, 800)
    spin(400)
    wide, narrow_question = sheet_width(with_details), sheet_width(short)
    assert wide == 560, wide  # was 344 with prefer_wide_layout alone
    assert narrow_question < 400, narrow_question  # a short question stays a small dialog
    win.set_default_size(440, 700)
    spin(400)
    small = sheet_width(with_details)
    assert 344 < small <= win.get_width() - 48 + 1, (small, win.get_width())  # fits the window, still wider
    win.error_dialog("Configuration not saved", details)
    assert shown_width(win.get_visible_dialog()) <= win.get_width() - 48 + 1


def check_review_locked(work: Path) -> None:
    """While the changes are shown before saving, no shortcut changes what "Save" writes."""
    from umbrielmod import diff_dialog, settings

    settings.set(diff_dialog.SETTING, True)
    win, ctx, _toasts = schema_window(work)
    path = ("environment", "QT_QPA_PLATFORM")
    before = ctx.cfg.main.get(path)
    ctx.set(ctx.cfg.main, path, "one")
    ctx.cfg.undo_stack.append(((ctx.cfg.main.real_path, ctx.cfg.main.as_string()),))
    ctx.set(ctx.cfg.main, path, "two")
    win.save()
    spin(300)
    dialog = win.get_visible_dialog()
    assert isinstance(dialog, diff_dialog.DiffDialog), dialog
    for action in ("undo", "redo", "discard", "reload"):
        win.lookup_action(action).activate(None)
        spin()
        assert ctx.cfg.main.get(path) == "two" and win.get_visible_dialog() is dialog, action
    dialog.buttons["accept"].emit("clicked")
    spin(300)
    assert '"two"' in (work / "cfg" / "config.toml").read_text() and before != "two"
    win.lookup_action("undo").activate(None)
    spin()
    assert ctx.cfg.main.get(path) != "two"


def check_switch_fails(work: Path) -> None:
    """"Discard" and a test build that cannot be read: the window still shows what is edited."""
    from types import SimpleNamespace

    from umbrielmod import window
    from umbrielmod.schema import Schema

    win, ctx, _toasts = schema_window(work)
    path = ("environment", "QT_QPA_PLATFORM")
    ctx.set(ctx.cfg.main, path, "mine")
    win._ask = lambda _h, _b, _r, on_response, **_kw: on_response("discard")
    shown: list[str] = []
    win.error_dialog = lambda heading, *_a, **_kw: shown.append(heading)

    def broken(*_a, **_kw):
        raise window.umbriel.UmbrielError("no schema")

    Schema.load = broken
    build = SimpleNamespace(config=ctx.cfg.main.path, binary="/nonexistent", label=lambda: "PR #1", id="x")
    win.edit_for(build)
    spin()
    assert shown == ["Could not read the schema of PR #1"], shown
    assert ctx.cfg.main.get(path) == "mine" and win._dirty() and win.act_save.get_enabled()


def check_wrong_types(work: Path) -> None:
    """A value of a wrong type is shown as it is written, to be corrected, and never breaks the page."""
    from umbrielmod import widgets
    from umbrielmod.schema import Option

    win, ctx, _toasts = schema_window(work)
    main = ctx.cfg.main
    types = ("bool", "int", "float", "enum", "color", "string", "string_array", "string_or_string_array", "table")
    for value in (5, 1.5, True, "text", [1, "a"], ["a"], {"a": 1}):
        for kind in types:
            main.set(("general", "odd"), value)
            before = main.as_string()
            opt = Option(path="general.odd", type=kind, values=["a", "b"])
            row = widgets.option_row(ctx, opt, ("general", "odd"))
            spin(1)
            assert main.as_string() == before, (kind, value)
            entries = [w for w in descendants(row) if isinstance(w, Gtk.Entry)]
            if kind == "string_array" and not (isinstance(value, list) and value == ["a"]) \
                    or kind == "color" and not isinstance(value, str):
                assert entries and entries[0].get_text() == widgets.toml_literal(value), (kind, value)
                entries[0].set_text('["b"]')
                assert main.get(("general", "odd")) == ["b"]


def check_test_drive_again(work: Path) -> None:
    """What changed upstream stays shown after a refresh, and "Build again" of another build
    leaves the looked-up source and its risk question alone."""
    from umbrielmod import testdrive
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext
    from umbrielmod.docs import Docs
    from umbrielmod.schema import Schema
    from umbrielmod.window import MainWindow

    cfg_path, ok, _failed = test_drive_setup(work)
    testdrive.is_nixos = lambda: True
    asked_news: list[str] = []

    def news(build, **_kw):
        asked_news.append(build.id)
        return testdrive.News(new_head=TD_SHA2) if build.kind == "pr" else testdrive.News()

    testdrive.news = news
    testdrive.resolve = lambda ref, **kw: TD_SHA2
    testdrive.metadata = lambda ref, sha, **kw: testdrive.Meta(title="Faster blur", author="carol", state="draft")
    ctx = AppContext(Config(cfg_path), Schema.load(), Docs.load())
    app = Adw.Application(application_id="io.github.umbrielmod.smoketest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    win = MainWindow(app, ctx)
    win.present()
    win.lookup_action("show-test-drive").activate(None)
    spin(300)
    page = win._pages["testdrive"]

    def offers() -> list:
        return [w for w in descendants(page) if isinstance(w, Gtk.Button) and w.get_label() == "Build new state…"]

    wait_for(lambda: len(offers()) == 1)
    page.refresh()
    spin(300)
    assert len(offers()) == 1 and asked_news.count(ok.id) == 1, asked_news

    page.entry.set_text("#9")
    page.look_up()
    wait_for(lambda: page.preview.get_visible())
    assert page.risk_row.get_visible() and not page._risk_ok()
    asked: list[str] = []
    started: list = []
    answers = ["cancel", "build"]
    page.start_build = lambda ref, sha, *_a: started.append((ref, sha))

    def ask(heading, _body, _responses, on_response, **_kw):
        asked.append(heading)
        on_response(answers.pop(0))

    win._ask = ask
    for _n in range(2):
        page.rebuild(ok)
        assert page._looked_up[0].name == "9" and page.risk_row.get_visible() and not page._risk_ok()
    assert asked == ["Build Pull request #753?"] * 2 and started == [(ok.ref_obj, TD_SHA)], (asked, started)
    page.confirm_build()
    assert len(asked) == 2 and not testdrive.risk_accepted(testdrive.Ref("pr", "9"))

    # nor does its start; only the start of the looked-up source clears the field
    from types import SimpleNamespace

    from umbrielmod.pages import testdrive as page_mod

    watched: list = []
    page._watch = watched.append
    for ref, sha, stays in ((ok.ref_obj, TD_SHA, True), (*page._looked_up[:2], False)):
        page._build_started(SimpleNamespace(build=ok), (ref, sha, testdrive.Meta(), "nix"))
        assert page.preview.get_visible() is stays and page.entry.get_text() == ("#9" if stays else ""), ref
    assert len(watched) == 2
    page_mod.RUNNING.clear()
    del page._watch

    # a build is cancelled while its source is still being fetched
    from umbrielmod.pages.testdrive import TestDrivePage

    del page.start_build
    stops: list = []

    def prepare(*_a, stop):
        stops.append(stop)
        while not stop.stopped:
            time.sleep(0.02)
        raise testdrive.source.Stopped("Build cancelled")

    testdrive.prepare_build = prepare
    toasts: list[str] = []
    ctx.toast = toasts.append
    TestDrivePage.start_build(page, ok.ref_obj, TD_SHA, testdrive.Meta(), "source")
    spin()
    assert page.progress.get_visible() and page.cancel_btn.get_sensitive()
    page.cancel_btn.emit("clicked")
    assert not page.cancel_btn.get_sensitive()
    wait_for(lambda: not page._preparing)
    spin()
    assert stops[0].stopped and toasts == ["Build cancelled"] and not page.progress.get_visible(), toasts


def review_body(dlg) -> str:
    labels = [w.get_label() for w in descendants(dlg) if isinstance(w, Gtk.Label)]
    return "\n".join(labels)


def main() -> None:
    faulthandler.enable()  # a crash in GTK prints the Python stack of the check that caused it
    check, work = sys.argv[1], Path(sys.argv[2])
    if not Gtk.init_check():
        sys.exit(3)
    display = Gdk.Display.get_default()
    if display is None or display.__gtype__.name != "GdkBroadwayDisplay":
        print(f"not on a Broadway display: {display}", file=sys.stderr)
        sys.exit(3)
    Adw.init()
    if check != "diff_dialog":  # the other checks save in one step; diff_dialog checks the review before it
        from umbrielmod import diff_dialog, settings
        settings.set(diff_dialog.SETTING, False)
    globals()[f"check_{check}"](work)


if __name__ == "__main__":
    main()
