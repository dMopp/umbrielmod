"""GTK checks run by test_gtk_smoke.py in a child process on its own Broadway display.

Usage: python tests/_gtk_smoke_child.py <check> <work dir>
Exit codes: 0 passed, 1 failed (assertion), 3 not on an isolated Broadway
display, 77 skipped (a needed tool is missing).
"""

from __future__ import annotations

import shutil
import sys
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
        win.error_dialog = lambda heading, message: errors.append(message)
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
    assert not (cfg_path.parent / ".umbrielmod-preview.toml").exists()


OUTPUTS = '[general]\nautostart = ["kitty"]\n\n[output.HDMI-A-1]\nscale = 1.25\n'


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


def main() -> None:
    check, work = sys.argv[1], Path(sys.argv[2])
    if not Gtk.init_check():
        sys.exit(3)
    display = Gdk.Display.get_default()
    if display is None or display.__gtype__.name != "GdkBroadwayDisplay":
        print(f"not on a Broadway display: {display}", file=sys.stderr)
        sys.exit(3)
    Adw.init()
    globals()[f"check_{check}"](work)


if __name__ == "__main__":
    main()
