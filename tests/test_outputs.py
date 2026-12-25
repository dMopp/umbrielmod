"""Outputs: `umbriel outputs --json`, symbolic modes and keep-or-revert (no GTK)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from umbrielmod import outputs_confirm as confirm
from umbrielmod import umbriel
from umbrielmod.config import Config

FIXTURES = Path(__file__).resolve().parent / "fixtures"
JSON_TEXT = (FIXTURES / "umbriel-outputs.json").read_text()  # `umbriel outputs --json`, Umbriel 0.1.0
PLAIN_TEXT = (FIXTURES / "umbriel-outputs.txt").read_text()  # `umbriel outputs` of the same moment


# ------------------------------------------------------------------ umbriel outputs --json


def test_json_outputs_match_the_text_of_the_same_moment():
    (out,) = umbriel.parse_outputs_json(JSON_TEXT)
    (old,) = umbriel.parse_outputs(PLAIN_TEXT)
    assert out.name == old.name == "HDMI-A-1"
    assert out.description == old.description and out.config_name == old.config_name
    assert (out.enabled, out.position, out.transform) == (old.enabled, old.position, old.transform) == (
        True, (0, 0), "normal")
    assert out.scale == pytest.approx(old.scale, abs=1e-6)
    assert out.modes == old.modes and len(out.modes) == 24
    assert out.current_mode.config_string() == "5120x2160@165.058"
    assert [m.config_string() for m in out.modes if m.preferred] == ["3440x1440@84.964"]


def test_json_outputs_take_the_ipc_reply_and_odd_entries():
    reply = {"ok": [
        {"name": "DP-2", "description": "Virtual", "config_name": None, "enabled": False,
         "position": {"x": -1920, "y": 40}, "scale": 0, "transform": "90",
         "modes": [{"width": 1280, "height": 720, "refresh_mhz": 0, "preferred": False, "current": True},
                   {"width": "big"}, "junk"]},
        {"description": "no name"},
        "junk",
    ]}
    (out,) = umbriel.parse_outputs_json(json.dumps(reply))
    assert out.config_name == "" and not out.enabled and out.position == (-1920, 40)
    assert out.scale == 1.0 and out.transform == "90"
    assert out.modes == [umbriel.Mode(1280, 720, 0.0, False, True)]
    assert out.logical_size() == (720, 1280)


@pytest.mark.parametrize("text", ["", "error: unknown option", "{}", '{"err": "no compositor"}', "[1"])
def test_not_json_outputs(text):
    assert umbriel.parse_outputs_json(text) is None


def test_outputs_read_json_and_fall_back_to_text(monkeypatch):
    calls = []

    def run(*args, **kw):
        calls.append(args)
        if "--json" in args:
            return subprocess.CompletedProcess(args, 1, "", "Usage: umbriel …\n")  # a version without --json
        return subprocess.CompletedProcess(args, 0, PLAIN_TEXT, "")

    monkeypatch.setattr(umbriel, "_run", run)
    assert [o.name for o in umbriel.outputs()] == ["HDMI-A-1"]
    assert calls == [("outputs", "--json"), ("outputs",)]

    calls.clear()
    monkeypatch.setattr(umbriel, "_run", lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(
        a, 0, JSON_TEXT, ""))
    assert umbriel.outputs()[0].modes[1].current and calls == [("outputs", "--json")]


# ------------------------------------------------------------------ symbolic modes


def test_mode_probe_lines():
    text, lines = umbriel.mode_probe()
    rows = text.splitlines()
    for word, line in lines.items():
        assert rows[line - 1] == f'mode = "{word}"'
        assert rows[line - 2] == f"[output.umbrielmod-probe-{word}]"


def test_known_mode_keywords_from_the_warnings():
    _text, lines = umbriel.mode_probe()
    ok = umbriel.Validation([])
    assert umbriel.known_mode_keywords(ok, lines) == ("highest_refresh", "highest_resolution")
    # an older Umbriel warns about the value it does not know
    old = umbriel.Validation([umbriel.Diagnostic(
        "warning", 'ignoring output.umbrielmod-probe-highest_resolution.mode (expected "WIDTHxHEIGHT" …)')])
    assert umbriel.known_mode_keywords(old, lines) == ("highest_refresh",)
    located = umbriel.Validation([umbriel.Diagnostic("warning", "unknown value", "/tmp/c.toml", 2, 8)])
    assert umbriel.known_mode_keywords(located, lines) == ("highest_resolution",)
    # no answer at all: offer none
    assert umbriel.known_mode_keywords(umbriel.Validation([], failed=True), lines) == ()
    assert umbriel.known_mode_keywords(umbriel.Validation([umbriel.Diagnostic("error", "not found")]), lines) == ()


def test_mode_keywords_asks_once(monkeypatch):
    checked = []

    def check(path):
        checked.append(Path(path).read_text())
        return umbriel.Validation([])

    monkeypatch.setattr(umbriel, "_mode_keywords", None)
    monkeypatch.setattr(umbriel, "check", check)
    assert umbriel.mode_keywords() == umbriel.MODE_KEYWORDS
    assert umbriel.mode_keywords() == umbriel.MODE_KEYWORDS
    assert checked == [umbriel.mode_probe()[0]]


# ------------------------------------------------------------------ which changes count

BEFORE = """# my outputs
[general]
autostart = ["kitty"]

[output.DP-1]
mode = "2560x1440@144"
scale = 1.25
workspaces = 5
"""


@pytest.mark.parametrize(("key", "value"), [
    ("mode", '"highest_refresh"'), ("scale", "1.5"), ("position", "[1920, 0]"), ("transform", '"90"'),
    ("enabled", "false"), ("hdr", '"on"'), ("vrr", '"always"'), ("bit_depth", "10"), ("render_scale", "2.0"),
])
def test_display_keys_count(key, value):
    after = BEFORE.replace("workspaces = 5", f"workspaces = 5\n{key} = {value}")
    if key in ("mode", "scale"):
        after = BEFORE.replace(f"{key} = ", f"{key} = {value}\n#", 1)
    assert confirm.changed_display_paths(BEFORE, after) == [("output", "DP-1", key)]


def test_other_changes_do_not_count():
    assert confirm.changed_display_paths(BEFORE, BEFORE.replace("workspaces = 5", "workspaces = 9")) == []
    assert confirm.changed_display_paths(BEFORE, BEFORE.replace("kitty", "foot")) == []
    assert confirm.changed_display_paths(BEFORE, BEFORE.replace("# my outputs", "# mine")) == []
    assert confirm.changed_display_paths(BEFORE, BEFORE + '[output.HDMI-A-1]\nworkspaces = 2\n') == []


def test_added_removed_and_renamed_outputs_count():
    added = BEFORE + '\n[output.HDMI-A-1]\nmode = "highest_resolution"\n'
    assert confirm.changed_display_paths(BEFORE, added) == [("output", "HDMI-A-1", "mode")]
    removed = "[general]\n"
    assert confirm.changed_display_paths(BEFORE, removed) == [("output", "DP-1", "mode"), ("output", "DP-1", "scale")]
    renamed = BEFORE.replace("[output.DP-1]", '[output."Dell U2720Q"]')
    assert len(confirm.changed_display_paths(BEFORE, renamed)) == 4
    assert confirm.changed_display_paths(BEFORE, "[broken") == confirm.changed_display_paths(BEFORE, "")


def test_only_display_changed():
    assert confirm.only_display_changed(BEFORE, BEFORE.replace("1.25", "2"))
    assert confirm.only_display_changed(BEFORE, BEFORE + '[output.X]\nmode = "highest_refresh"\n')
    assert not confirm.only_display_changed(BEFORE, BEFORE.replace("1.25", "2").replace("kitty", "foot"))
    assert not confirm.only_display_changed("[broken", BEFORE)


# ------------------------------------------------------------------ restoring the previous state


def config(tmp_path, text=BEFORE) -> Config:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return Config(path)


def save(cfg: Config, tracker: confirm.SaveTracker) -> list[confirm.SavedChange]:
    tracker.remember(cfg.files)  # what the page does after every edit
    assert cfg.save(accept_warnings=True).ok
    return tracker.saved(cfg.files)


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch, tmp_path):
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([]))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))  # backups


def test_a_saved_mode_change_is_noticed_and_restored_exactly(tmp_path):
    cfg, tracker = config(tmp_path), confirm.SaveTracker()
    cfg.checkpoint(cfg.main)
    cfg.main.set(("output", "DP-1", "mode"), "highest_refresh")
    (change,) = save(cfg, tracker)
    assert change.paths == [("output", "DP-1", "mode")] and change.previous == BEFORE
    assert tracker.saved(cfg.files) == []  # reported once
    cfg.checkpoint(cfg.main)
    confirm.apply_revert(cfg.main, change)
    assert cfg.main.as_string() == BEFORE  # the file as it was, comments and all
    assert cfg.save().ok and (tmp_path / "config.toml").read_text() == BEFORE
    # undo/redo stay consistent: undo brings the new mode back as an unsaved edit
    assert cfg.undo() and cfg.main.get(("output", "DP-1", "mode")) == "highest_refresh" and cfg.dirty
    assert cfg.redo() and cfg.main.as_string() == BEFORE and not cfg.dirty


def test_other_changes_saved_with_it_stay(tmp_path):
    cfg, tracker = config(tmp_path), confirm.SaveTracker()
    cfg.main.set(("output", "DP-1", "scale"), 2.0)
    cfg.main.set(("output", "DP-1", "position"), [0, 0])
    cfg.main.set(("output", "DP-1", "workspaces"), 9)
    cfg.main.set(("general", "autostart"), ["foot"])
    (change,) = save(cfg, tracker)
    assert change.paths == [("output", "DP-1", "position"), ("output", "DP-1", "scale")]
    confirm.apply_revert(cfg.main, change)
    assert cfg.main.get(("output", "DP-1", "scale")) == 1.25 and not cfg.main.has(("output", "DP-1", "position"))
    assert cfg.main.get(("output", "DP-1", "workspaces")) == 9 and cfg.main.get(("general", "autostart")) == ["foot"]


def test_a_new_output_table_goes_away_again(tmp_path):
    cfg, tracker = config(tmp_path), confirm.SaveTracker()
    cfg.main.set(("output", "HDMI-A-1", "enabled"), False)
    cfg.main.set(("general", "autostart"), ["foot"])
    (change,) = save(cfg, tracker)
    confirm.apply_revert(cfg.main, change)
    assert cfg.main.get(("output", "HDMI-A-1")) is None and cfg.main.get(("general", "autostart")) == ["foot"]


def test_display_settings_in_an_include(tmp_path):
    (tmp_path / "outputs.toml").write_text('[output.DP-1]\nmode = "1920x1080@60"\n')
    cfg = config(tmp_path, '[include]\nfiles = ["outputs.toml"]\n')
    inc = cfg.includes()[0]
    inc.set(("output", "DP-1", "mode"), "highest_resolution")
    (change,) = save(cfg, confirm.SaveTracker())
    assert change.path == inc.abs_path and change.paths == [("output", "DP-1", "mode")]
    inc = cfg.includes()[0]  # saving re-reads includes without edits
    confirm.apply_revert(inc, change)
    assert inc.as_string() == '[output.DP-1]\nmode = "1920x1080@60"\n'


def test_saves_without_display_changes_are_not_reported(tmp_path):
    cfg, tracker = config(tmp_path), confirm.SaveTracker()
    cfg.main.set(("output", "DP-1", "workspaces"), 3)
    assert save(cfg, tracker) == []
    assert save(cfg, tracker) == []  # nothing to save at all


def test_a_file_reloaded_instead_of_saved_does_not_count(tmp_path):
    (tmp_path / "outputs.toml").write_text('[output.DP-1]\nmode = "1920x1080@60"\n')
    cfg, tracker = config(tmp_path, '[include]\nfiles = ["outputs.toml"]\n'), confirm.SaveTracker()
    cfg.main.set(("general", "autostart"), ["foot"])
    tracker.remember(cfg.files)
    # another program changes the include (no edits here): UmbrielMod takes it over
    (tmp_path / "outputs.toml").write_text('[output.DP-1]\nmode = "highest_refresh"\n')
    cfg.refresh_from_disk()
    assert cfg.save(accept_warnings=True).ok
    assert tracker.saved(cfg.files) == []  # not written by this save: nothing to confirm or revert


def test_a_failed_save_does_not_count(tmp_path):
    cfg, tracker = config(tmp_path), confirm.SaveTracker()
    cfg.main.set(("output", "DP-1", "mode"), "highest_refresh")
    tracker.remember(cfg.files)
    assert tracker.saved(cfg.files) == []  # still unsaved edits: nothing written
    tracker.remember(cfg.files)
    assert [c.paths for c in save(cfg, tracker)] == [[("output", "DP-1", "mode")]]


# ------------------------------------------------------------------ countdown


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_countdown_with_simulated_time():
    clock = Clock()
    countdown = confirm.Countdown(clock=clock)
    shown = []
    while not countdown.expired:
        shown.append(countdown.remaining())
        clock.now += 0.25
    assert sorted(set(shown), reverse=True) == list(range(confirm.CONFIRM_SECONDS, 0, -1))
    assert countdown.remaining() == 0 and clock.now == 1000.0 + confirm.CONFIRM_SECONDS
    assert confirm.Countdown(3, clock).remaining() == 3 and not confirm.Countdown(3, clock).expired


# ------------------------------------------------------------------ save events


def test_saved_listeners():
    from umbrielmod.context import AppContext

    ctx = AppContext(None, None, None)
    calls: list = []

    def listener(result):
        calls.append(result)

    ctx.on_saved(listener)
    ctx.saved("r1")
    ctx.off_saved(listener)
    ctx.off_saved(listener)  # twice is fine
    ctx.saved("r2")
    assert calls == ["r1"]
    changed: list = []
    ctx.on_changed(lambda: changed.append(1))
    ctx.off_changed(print)  # not registered: nothing happens
    ctx.changed()
    assert changed == [1]


def test_the_written_mode_is_the_one_that_was_picked():
    """Umbriel takes the closest refresh rate: a rounded one would name the 60 Hz mode."""
    modes = [umbriel.Mode(1920, 1080, hz) for hz in (60.0, 59.94, 50.0)] + [umbriel.Mode(1280, 720, 60.0)]
    assert [m.config_string() for m in modes[:3]] == ["1920x1080@60", "1920x1080@59.94", "1920x1080@50"]
    assert all(umbriel.configured_mode(modes, m.config_string()) is m for m in modes)
    assert umbriel.configured_mode(modes[1:], "1920x1080@60") is modes[1]  # written by an earlier version
    for text in ("1920x1080@75", "1920x1080", "highest_refresh", "1024x768@60"):
        assert umbriel.configured_mode(modes, text) is None
