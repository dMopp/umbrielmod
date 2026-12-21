"""Regression tests for edits that got lost: stale pages, unapplied raw text,
dropped keybind options, a preview that outlives the app, undo after undo.

The window logic is called on small stand-ins, so no display is needed.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from umbrielmod import config, umbriel
from umbrielmod.config import Config
from umbrielmod.context import AppContext

try:  # GTK modules; without PyGObject the tests marked `gtk` are skipped
    from gi.repository import GLib

    from umbrielmod.pages.keybinds import OPTION_DEFAULTS, edited_bind
    from umbrielmod.pages.preview_window import PreviewWindow
    from umbrielmod.pages.raw import BackupsPage, RawPage
    from umbrielmod.window import MainWindow
except (ImportError, ValueError):
    pass

START = '[general]\nautostart = ["kitty"]\n\n[keybinds]\n"Mod+X" = { action = "spawn foot", release = "spawn notify-send up" }\n'
AUTOSTART = ("general", "autostart")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x")):
        monkeypatch.setenv(var, str(tmp_path / name))
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    path = tmp_path / "config.toml"
    path.write_text(START)
    return Config(path)


# ------------------------------------------------------------------ B11 undo


def test_edit_right_after_undo_is_its_own_undo_step(cfg):
    ctx = AppContext(cfg, None, None)
    ctx.set(cfg.main, AUTOSTART, ["a"])
    ctx.set(cfg.main, AUTOSTART, ["a", "b"])  # coalesced with the edit before
    assert ctx.undo()
    assert cfg.main.get(AUTOSTART) == ["kitty"]
    ctx.set(cfg.main, AUTOSTART, ["c"])  # same field, within the coalescing time
    assert ctx.undo()
    assert cfg.main.get(AUTOSTART) == ["kitty"]


def test_edit_right_after_redo_is_its_own_undo_step(cfg):
    ctx = AppContext(cfg, None, None)
    ctx.set(cfg.main, AUTOSTART, ["a"])
    assert ctx.undo() and ctx.redo()
    ctx.set(cfg.main, AUTOSTART, ["c"])
    assert ctx.undo()
    assert cfg.main.get(AUTOSTART) == ["a"]


# ------------------------------------------------------------------ B3 keybind options


@pytest.mark.gtk
def test_keybind_dialog_keeps_options_it_does_not_show():
    old = {"action": "spawn foot", "release": "spawn notify-send up", "repeat": False, "future_option": 3}
    edited = {**OPTION_DEFAULTS, "repeat": True}
    assert edited_bind(old, "spawn kitty", edited) == {
        "action": "spawn kitty", "release": "spawn notify-send up", "future_option": 3}


@pytest.mark.gtk
def test_new_keybind_with_default_options_is_a_plain_action():
    assert edited_bind(None, "window-close", dict(OPTION_DEFAULTS)) == "window-close"


@pytest.mark.gtk
def test_release_survives_editing_a_bind_in_the_file(cfg):
    value = edited_bind(cfg.main.get(("keybinds", "Mod+X")), "spawn kitty", {**OPTION_DEFAULTS, "cooldown_ms": 200})
    cfg.main.set(("keybinds", "Mod+X"), value)
    bind = cfg.main.get(("keybinds", "Mod+X"))
    assert dict(bind) == {"action": "spawn kitty", "release": "spawn notify-send up", "cooldown_ms": 200}


# ------------------------------------------------------------------ B1 stale pages


class FakeToasts(list):
    """The toast overlay: keeps the titles of toasts added directly (those with a button)."""

    def add_toast(self, toast) -> None:
        self.append(toast.get_title())


def fake_main_window(pages: dict, current: str, cfg=None) -> SimpleNamespace:
    w = SimpleNamespace(_pages=pages, _stale=set(), errors=[], toasts=FakeToasts(), closed_previews=0,
                        ctx=SimpleNamespace(cfg=cfg, saved=lambda result: None, overrides={}),
                        _ignore_monitor_until=0)
    w.current_page_id = lambda: current
    w._mark_others_stale = lambda: MainWindow._mark_others_stale(w)
    w._raw_pending = lambda: MainWindow._raw_pending(w)
    w._dirty = lambda: MainWindow._dirty(w)
    w._update_state = lambda: None
    w._watch_files = lambda: None
    w.error_dialog = lambda heading, message, **kw: (w.errors.append(message),
                                                     w.listed.append(kw.get("diagnostics")))
    w._live = SimpleNamespace(apply=lambda validation: [d.message for d in validation.diagnostics])
    w.listed = []  # findings listed in each question or error (5a)
    w.toast = w.toasts.append
    w.show_toast = w.toasts.add_toast
    w._save = lambda done, **kw: MainWindow._save(w, done, **kw)
    w._warn_overrides = lambda edited: MainWindow._warn_overrides(w, edited)
    w.banner = SimpleNamespace(set_revealed=lambda revealed: None)
    w.asked = []  # (heading, response ids, callback, details) of each question
    w._ask = lambda heading, body, responses, cb, **kw: (w.asked.append(
        (heading, [r for r, _label in responses], cb, kw.get("details", ""))), w.listed.append(kw.get("diagnostics")))
    # the review of the changes before writing (5d): off unless a test turns it on; then
    # it is a question like the others, with the changes as its details
    w.review = False
    w._review_dialog = None
    w._review_enabled = lambda: w.review
    w._review_changes = lambda changes, cb: w.asked.append(("Review changes", ["cancel", "save"], cb, changes))
    return w


@pytest.mark.gtk
def test_a_change_marks_every_other_page_stale():
    refreshed = []
    pages = {pid: SimpleNamespace(refresh=lambda pid=pid: refreshed.append(pid))
             for pid in ("raw", "window_rule", "keybinds")}
    w = fake_main_window(pages, "keybinds")
    MainWindow._on_ctx_changed(w)
    # the visible page made the change; the raw editor and the rule list show old text/indices
    assert w._stale == {"raw", "window_rule"}
    assert refreshed == []
    MainWindow.refresh_all(w)
    assert refreshed == ["keybinds"] and w._stale == {"raw", "window_rule"}


# ------------------------------------------------------------------ B2 unapplied raw text


class FakeRaw:
    """The raw editor with typed text; ``text`` is what “Apply” would load."""

    def __init__(self, cfg: Config, text: str):
        self.cfg, self.text, self.pending = cfg, text, True

    def apply(self):
        try:
            self.cfg.main.set_text(self.text)
        except ValueError as exc:
            return False, f"TOML error: {exc}"
        self.pending = False
        return True, ""

    def pending_file(self):
        return self.cfg.main if self.pending else None


@pytest.mark.gtk
def test_typed_raw_text_counts_as_unsaved(cfg):
    w = fake_main_window({"raw": FakeRaw(cfg, START + "# typed\n")}, "raw", cfg)
    assert not cfg.dirty
    assert MainWindow._dirty(w)


@pytest.mark.gtk
def test_save_applies_the_typed_raw_text_first(cfg):
    raw = FakeRaw(cfg, START.replace("kitty", "foot"))
    w = fake_main_window({"raw": raw}, "raw", cfg)
    assert MainWindow.save(w)
    assert not raw.pending
    assert '"foot"' in cfg.main.path.read_text()
    # autostart is only read when Umbriel starts (5b)
    assert w.toasts == ["Saved – some changes take effect only after restarting Umbriel"]


@pytest.mark.gtk
def test_save_with_broken_raw_text_saves_nothing(cfg):
    raw = FakeRaw(cfg, "[general\n")
    cfg.main.set(AUTOSTART, ["other"])  # also an unsaved change from another page
    w = fake_main_window({"raw": raw}, "raw", cfg)
    assert not MainWindow.save(w)
    assert w.errors and "TOML error" in w.errors[0]
    assert raw.pending and cfg.main.path.read_text() == START


@pytest.mark.gtk
def test_external_change_does_not_reload_over_typed_text(cfg):
    w = fake_main_window({"raw": FakeRaw(cfg, "typed")}, "raw", cfg)
    revealed = []
    w.banner = SimpleNamespace(set_revealed=revealed.append)
    cfg.main.path.write_text(START + "# changed elsewhere\n")
    MainWindow._check_external(w)
    assert revealed == [True]  # the banner asks instead of reloading


def stacks_with_undo_and_redo(cfg) -> AppContext:
    ctx = AppContext(cfg, None, None)
    ctx.set(cfg.main, AUTOSTART, ["a"])
    ctx.set(cfg.main, ("general", "other"), 1)
    assert ctx.undo()
    assert cfg.undo_stack and cfg.redo_stack
    return ctx


@pytest.mark.gtk
def test_failed_raw_apply_leaves_undo_and_redo_alone(cfg):
    # saving and every page, file or language switch apply the raw text first
    ctx = stacks_with_undo_and_redo(cfg)
    undo, redo, text = list(cfg.undo_stack), list(cfg.redo_stack), cfg.main.as_string()
    labels, gotos = [], []
    page = SimpleNamespace(ctx=ctx, _current=lambda: cfg.main, _text=lambda: "[general\n",
                           _set_status=lambda text, spoken=None: labels.append(text), goto=lambda *a: gotos.append(a))
    ok, message = RawPage.apply(page)
    assert not ok and "TOML error" in message and labels == [message]
    assert gotos == [(None, 1, 8)]  # 5a: the cursor goes to the parse error
    assert cfg.undo_stack == undo and cfg.redo_stack == redo and cfg.main.as_string() == text


@pytest.mark.gtk
@pytest.mark.parametrize("backup_text", ["[general\n", None])  # broken, missing
def test_failed_backup_restore_leaves_undo_and_redo_alone(cfg, tmp_path, backup_text):
    ctx = stacks_with_undo_and_redo(cfg)
    undo, redo = list(cfg.undo_stack), list(cfg.redo_stack)
    backup = tmp_path / "backup.toml"
    if backup_text is not None:
        backup.write_text(backup_text)
    toasts = []
    ctx.toast = toasts.append
    BackupsPage.restore(SimpleNamespace(ctx=ctx), backup, cfg.main.path)
    assert toasts and cfg.undo_stack == undo and cfg.redo_stack == redo


# ------------------------------------------------------------------ B4 preview closes with the app


@pytest.mark.gtk
def test_closing_the_main_window_closes_the_preview(cfg, monkeypatch):
    closed = []
    monkeypatch.setattr(PreviewWindow, "close_open", classmethod(lambda cls: closed.append(True)))
    w = fake_main_window({}, "general", cfg)
    assert MainWindow._on_close(w) is False  # nothing unsaved: the window closes
    assert closed == [True]


# ------------------------------------------------------------------ B8 preview timers


def fake_preview(stop_result=(True, "")) -> SimpleNamespace:
    w = SimpleNamespace(closed=False, _timers=set(), _test_windows=[], toasts=[])
    w.session = SimpleNamespace(stop=lambda: stop_result)
    w.ctx = SimpleNamespace(toast=w.toasts.append)
    return w


def spin(ms: int = 100):
    """Let pending GLib sources run for *ms*."""
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, lambda: loop.quit() or False)
    loop.run()


@pytest.mark.gtk
def test_preview_timers_run_while_open():
    w = fake_preview()
    fired = []
    PreviewWindow._later(w, 0, lambda: fired.append("idle"))
    PreviewWindow._later(w, 1, lambda: fired.append("timer"))
    spin()
    assert sorted(fired) == ["idle", "timer"] and w._timers == set()
    PreviewWindow._teardown(w)


@pytest.mark.gtk
def test_preview_timers_never_fire_after_closing():
    w = fake_preview()
    fired = []
    PreviewWindow._later(w, 0, lambda: fired.append("start"))
    PreviewWindow._later(w, 1, lambda: fired.append("find window") or True)  # a repeating search
    PreviewWindow._teardown(w)
    PreviewWindow._later(w, 0, lambda: fired.append("late"))
    spin()
    assert fired == [] and w._timers == set() and w.closed


@pytest.mark.gtk
def test_failed_switch_back_is_reported(capsys):
    w = fake_preview(stop_result=(False, "compositor busy"))
    PreviewWindow._teardown(w)
    assert w.toasts and "compositor busy" in w.toasts[0]
    assert "compositor busy" in capsys.readouterr().err
    PreviewWindow._teardown(w)  # only once
    assert len(w.toasts) == 1
