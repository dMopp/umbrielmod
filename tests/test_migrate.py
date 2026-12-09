"""Settings older Umbriel versions spelled differently, switched to today's names (migrate.py).

The fixtures in tests/fixtures/migrate are real: ``old-config.toml`` holds every
old spelling the table knows, ``validate-1.0.0.json`` is what ``umbriel 1.0.0
(190c339)`` reports for it, and the schemas and ``msg --help`` texts come from
that Umbriel and from 7ce3efa, the revision the bundled descriptions were made
from before 1.0.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from umbrielmod import diagnostics as dg
from umbrielmod import migrate, umbriel
from umbrielmod.config import Config, TomlFile
from umbrielmod.diagnostics import Located
from umbrielmod.schema import Schema
from umbrielmod.umbriel import Diagnostic

FIX = Path(__file__).parent / "fixtures" / "migrate"
NEW = Schema(json.loads((FIX / "schema-1.0.0.json").read_text()))
OLD = Schema(json.loads((FIX / "schema-7ce3efa.json").read_text()))
NEW_ACTIONS = [a.name for a in umbriel.parse_actions((FIX / "msg-help-1.0.0.txt").read_text())]
OLD_ACTIONS = [a.name for a in umbriel.parse_actions((FIX / "msg-help-7ce3efa.txt").read_text())]


def _config(tmp_path) -> tuple[Config, TomlFile, list[Located]]:
    shutil.copy(FIX / "old-config.toml", tmp_path / "config.toml")
    cfg = Config(tmp_path / "config.toml")
    validation = umbriel.parse_validate_json((FIX / "validate-1.0.0.json").read_text())
    # Umbriel ran in the fixture directory: the file it names is ours now
    diags = [Diagnostic(d.severity, d.message, str(tmp_path / "config.toml"), d.line, d.column)
             for d in validation.diagnostics]
    items = dg.locate(diags, read_text=lambda f: Path(f).read_text(), schema=NEW)
    return cfg, cfg.main, items


def _fixes(tf, items, schema=NEW, actions=NEW_ACTIONS) -> dict[str, migrate.Fix]:
    out = {}
    for it in items:
        fix = migrate.fix_for(it, tf, schema=schema, actions=actions)
        if fix is not None:
            out[dg.render_path(it.path)] = fix
    return out


def _item(path: tuple, message: str = "unknown key", file: str = "config.toml") -> Located:
    return Located(Diagnostic("warning", message, file, 1, 1), path, None)


# --------------------------------------------------------------------------- the table, finding by finding


def test_every_entry_names_an_upstream_commit():
    for change in migrate.CHANGES.values():
        assert len(change.commit) >= 7 and all(c in "0123456789abcdef" for c in change.commit), change
        assert change.url.endswith(change.commit)
    for _new, change in migrate.MOVED.values():
        assert change in migrate.CHANGES
    assert set(migrate.REMOVED.values()) <= set(migrate.CHANGES)
    assert {r.change for r in migrate.VALUE_RULES} <= set(migrate.CHANGES)
    assert {c for _old, c in migrate.DEFAULT_CHANGES.values()} <= set(migrate.CHANGES)


def test_old_keys_are_unknown_and_new_ones_known_in_1_0():
    """The table matches the real schemas: what it moves away is gone in 1.0, where it moves to exists."""
    for old, (new, _change) in migrate.MOVED.items():
        assert NEW.lookup(old) is None and NEW.lookup(new) is not None, old
    for old in migrate.REMOVED:
        assert NEW.lookup(old) is None, old
    # 7ce3efa still had these, so an Umbriel that old gets no fix for them
    for old in (("input", "mouse", "scroll_wheel_step"), ("animation", "scratchpad", "scale")):
        assert OLD.lookup(old) is not None


def test_real_validation_of_an_old_config(tmp_path):
    _cfg, tf, items = _config(tmp_path)
    fixes = _fixes(tf, items)
    targets = {k: f.target for k, f in fixes.items()}
    assert targets == {
        "input.mouse.scroll_wheel_step": "layout.scrolling.scroll_step",
        "input.focus.follows_mouse": 'follows_mouse = "sloppy"',
        "input.window_snapping": "layout.stacking.drop_zones",
        "appearance.title_bar.mode": 'mode = "on"',
        "appearance.title_bar.button_icons": 'button_glyph = "hover"',
        "appearance.title_bar.button_icons_on_hover": 'button_glyph = "hover"',
        "animation.windows_resize.wait_for_redraw": "",
        "animation.scratchpad.scale": "",
        "layout.mode": 'mode = "stacking"',
        "hot_corners.bottom_left.action": "workspace-switch --index 2",
        "keybinds.Mod+T": "spawn kitty",
        "keybinds.Mod+1": "workspace-switch --index 1",
        "keybinds.Mod+Shift+1": "window-move-to-workspace --index 1 --output DP-2",
        "keybinds.Mod+L": "workspace-set-layout toggle scrolling stacking",
        "keybinds.Mod+Left": "window-set-region left",
        "keybinds.Mod+U": "window-clear-region",
        "keybinds.Mod+R": "submap resize",
        "window_rule[0].title_bar": 'title_bar = "on"',
    }
    # a workspace name limited to one output has no new form: shown, not switched
    assert "keybinds.Mod+W" not in fixes
    # a typo in a rule's match is no old spelling
    assert "window_rule[1].match.tittle" not in fixes
    assert {f.change.commit for f in fixes.values()} >= {"1fbc21af", "fabf4001", "b1c3efc4", "acbdaa26", "7b9ad2ed",
                                                          "9ef6bc38", "b95c1ae5", "e8ab5b00"}


def test_switching_everything_keeps_comments_and_order_and_validates(tmp_path):
    cfg, tf, items = _config(tmp_path)
    fixes = migrate.unique(_fixes(tf, items).values())
    assert len(fixes) == 17  # the two glyph keys share one fix
    for fix in fixes:
        migrate.apply(tf, fix)
    text = tf.as_string()
    assert "scroll_wheel_step" not in text and "[layout.scrolling]\nscroll_step = 80" in text
    assert "# focus follows the pointer\nfollows_mouse = \"sloppy\"" in text
    assert 'button_glyph = "hover" # symbols' in text and "button_icons" not in text
    assert "wait_for_redraw" not in text and "enabled = false" in text
    assert "scale" not in text.split("[animation.scratchpad]")[1].split("[")[0]
    assert 'mode = "stacking"' in text and 'drop_zones = false' in text
    assert '"Mod+R" = { action = "submap resize", repeat = false }' in text
    assert '"Mod+W" = "workspace-switch:web/DP-2"' in text  # left alone
    assert text.startswith("# A configuration written for Umbriel before 1.0")
    # the order of the keybinds is kept
    order = [line.split(" =")[0] for line in text.split("[keybinds]")[1].splitlines() if line.startswith('"')]
    assert order == ['"Mod+T"', '"Mod+1"', '"Mod+Shift+1"', '"Mod+W"', '"Mod+L"', '"Mod+Left"', '"Mod+U"',
                     '"Mod+R"', '"Mod+Q"']
    exe = shutil.which("umbriel")
    if exe is None or not umbriel.version().startswith("umbriel 1."):
        return
    out = tmp_path / "switched.toml"
    out.write_text(text)
    proc = subprocess.run([exe, "config", "validate", "--json", "-c", str(out)], capture_output=True, text=True)
    left = [d.message for d in umbriel.parse_validate_json(proc.stdout).diagnostics]
    assert left == ["ignoring keybind 'Mod+W' (unknown action 'workspace-switch:web/DP-2')",
                    "unknown key window_rule[1].match.tittle"]


def test_an_older_umbriel_gets_no_fixes(tmp_path):
    """Schema-driven: with the schema and actions of 7ce3efa nothing is switched – except
    wait_for_redraw, which came after 7ce3efa and went before 1.0, so that Umbriel ignores it too."""
    _cfg, tf, items = _config(tmp_path)
    assert list(_fixes(tf, items, schema=OLD, actions=OLD_ACTIONS)) == ["animation.windows_resize.wait_for_redraw"]


@pytest.mark.parametrize(("icons", "hover", "glyph"), [
    (None, True, "hover"), (True, None, "always"), (False, True, "never"), (False, None, "never"), (True, True, "hover"),
])
def test_button_glyph_from_the_old_keys(icons, hover, glyph):
    tf = {"appearance": {"title_bar": {k: v for k, v in (("button_icons", icons), ("button_icons_on_hover", hover))
                                       if v is not None}}}
    key = "button_icons" if icons is not None else "button_icons_on_hover"
    fix = migrate.fix_for(_item(("appearance", "title_bar", key)), tf, schema=NEW)
    assert fix.target == f'button_glyph = "{glyph}"'
    assert fix.note  # the new default is "hover": the UI says so


def test_button_glyph_already_set_only_removes_the_old_keys(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[appearance.title_bar]\nbutton_icons = false\nbutton_glyph = "always"\n')
    tf = TomlFile(path)
    fix = migrate.fix_for(_item(("appearance", "title_bar", "button_icons")), tf, schema=NEW)
    migrate.apply(tf, fix)
    assert tf.as_string() == '[appearance.title_bar]\nbutton_glyph = "always"\n'


def test_follows_mouse_false_is_off():
    fix = migrate.fix_for(_item(("input", "focus", "follows_mouse"), "ignoring"), {"input": {"focus": {
        "follows_mouse": False}}}, schema=NEW)
    assert fix.target == 'follows_mouse = "off"' and fix.change.commit == "fabf4001"


def test_a_value_umbriel_does_not_know_is_no_old_spelling():
    tf = {"input": {"focus": {"follows_mouse": "slopy"}}, "layout": {"mode": "tiles"}}
    assert migrate.fix_for(_item(("input", "focus", "follows_mouse")), tf, schema=NEW) is None
    assert migrate.fix_for(_item(("layout", "mode")), tf, schema=NEW) is None


def test_floating_in_every_layout_mode():
    tf = {"workspace": [{"layout": {"mode": "floating"}}], "output": {"DP-1": {"layout": {"mode": "floating"}}},
          "window_rule": [{"match": {"layout": ["floating", "master"]}}]}
    for path in (("workspace", 0, "layout", "mode"), ("output", "DP-1", "layout", "mode")):
        assert migrate.fix_for(_item(path), tf, schema=NEW).ops == (migrate.Op("set", path, "stacking"),)
    fix = migrate.fix_for(_item(("window_rule", 0, "match", "layout")), tf, schema=NEW)
    assert fix.ops[0].value == ["stacking", "master"]


def test_moved_key_already_set_under_the_new_name(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[input.mouse]\nscroll_wheel_step = 80\n\n[layout.scrolling]\nscroll_step = 40\n")
    tf = TomlFile(path)
    fix = migrate.fix_for(_item(("input", "mouse", "scroll_wheel_step")), tf, schema=NEW)
    migrate.apply(tf, fix)
    assert "scroll_step = 40" in tf.as_string() and "80" not in tf.as_string()


def test_scratchpad_modal_and_window_snapping():
    tf = {"general": {"scratchpad_modal": False}, "input": {"window_snapping": True}}
    removed = migrate.fix_for(_item(("general", "scratchpad_modal")), tf, schema=NEW)
    assert removed.target == "" and removed.label == "Remove" and removed.change.commit == "65d13967"
    moved = migrate.fix_for(_item(("input", "window_snapping")), tf, schema=NEW)
    assert moved.ops == (migrate.Op("set", ("layout", "stacking", "drop_zones"), True),
                         migrate.Op("delete", ("input", "window_snapping")))
    assert "stacking" in moved.explanation and "b95c1ae5" in moved.explanation


def test_keybind_table_form_switches_action_and_release():
    tf = {"keybinds": {"Mod+S": {"action": "submap:shot", "release": "spawn:grim", "repeat": False}}}
    fix = migrate.fix_for(_item(("keybinds", "Mod+S"), "ignoring keybind"), tf, schema=NEW, actions=NEW_ACTIONS)
    assert fix.ops == (migrate.Op("set", ("keybinds", "Mod+S", "action"), "submap shot"),
                       migrate.Op("set", ("keybinds", "Mod+S", "release"), "spawn grim"))


# --------------------------------------------------------------------------- actions


@pytest.mark.parametrize(("old", "new"), [
    ("spawn:kitty -e 'a b'", "spawn kitty -e 'a b'"),
    ("workspace-switch:3", "workspace-switch --index 3"),
    ("workspace-switch:64", "workspace-switch --index 64"),
    ("workspace-switch:65", "workspace-switch 65"),
    ('workspace-switch:"3"', "workspace-switch 3"),
    ("workspace-switch:3/DP-2", "workspace-switch --index 3 --output DP-2"),
    ("workspace-switch:My web", "workspace-switch 'My web'"),
    ("column-move-to-workspace:2", "column-move-to-workspace --index 2"),
    ("window-move-to-workspace-silent:mail", "window-move-to-workspace-silent mail"),
    ("workspace-set-layout:floating", "workspace-set-layout stacking"),
    ("workspace-set-layout:toggle", "workspace-set-layout toggle"),
    ("workspace-set-layout:toggle:dwindle,master", "workspace-set-layout toggle dwindle master"),
    ("window-snap:top_left", "window-set-region top_left"),
    ("window-unsnap", "window-clear-region"),
    ("effect-window-set:glow/42", "effect-window-set glow --window 42"),
    ("effect-border-cycle:/42", "effect-border-cycle --window 42"),
    ("effect-screen-set:crt/DP-1", "effect-screen-set crt --output DP-1"),
    ("output-sdr-white:203/DP-1", "output-sdr-white 203 --output DP-1"),
    ("window-move-by:10/-20", "window-move-by 10 -20"),
    ("window-move-by:10/-20/7", "window-move-by 10 -20 --window 7"),
    ("window-move-to:center/0/0", "window-move-to center 0 0"),
    ("session-quit:skip-confirmation", "session-quit skip-confirmation"),
    ("scratchpad-toggle:it's mine", 'scratchpad-toggle "it\'s mine"'),
    ("window-close:", "window-close"),
    ("column-focus-tab:-1", "column-focus-tab -1"),
])
def test_convert_action(old, new):
    assert migrate.convert_action(old, NEW_ACTIONS) == new


@pytest.mark.parametrize("action", [
    "window-close", "spawn kitty", "workspace-switch --index 2", "spawn kitty a:b",  # already today's form
    "workspace-switch:web/DP-2",  # names are global now
    "window-move-by:10", "workspace-set-layout:toggle:a,,b", "spawn:",  # broken
    "no-such-action:1",  # not an action of this Umbriel
])
def test_convert_action_none(action):
    assert migrate.convert_action(action, NEW_ACTIONS) is None


def test_convert_action_keeps_names_an_umbriel_still_has():
    assert migrate.convert_action("window-snap:left", ["window-snap", "window-set-region"]) is None
    assert migrate.convert_action("window-snap:left") == "window-set-region left"


def test_quote_word():
    assert migrate.quote_word("DP-1") == "DP-1"
    assert migrate.quote_word("a b") == "'a b'"
    assert migrate.quote_word('say "hi" it\'s') == '"say \\"hi\\" it\'s"'


# --------------------------------------------------------------------------- the rest


def test_unique_and_summary():
    tf = {"appearance": {"title_bar": {"button_icons": False, "button_icons_on_hover": True}},
          "animation": {"scratchpad": {"scale": 0.5, "maximize": True}}}
    fixes = [migrate.fix_for(_item(p), tf, schema=NEW) for p in (
        ("appearance", "title_bar", "button_icons"), ("appearance", "title_bar", "button_icons_on_hover"),
        ("animation", "scratchpad", "scale"), ("animation", "scratchpad", "maximize"))]
    fixes = migrate.unique(fixes)
    assert len(fixes) == 3
    lines = migrate.summarize(fixes)
    assert len(lines) == 2
    assert "(1 setting, Umbriel commit b1c3efc4)" in lines[0] and "(2 settings, Umbriel commit 7b9ad2ed)" in lines[1]


def test_fix_needs_a_located_finding():
    assert migrate.fix_for(Located(Diagnostic("warning", "x"), None, None), {}, schema=NEW) is None
    assert migrate.fix_for(Located(Diagnostic("warning", "x"), ("input", "window_snapping"), None),
                           {"input": {"window_snapping": True}}, schema=NEW) is None  # no file


def test_note_for_unknown_match_keys():
    item = _item(("window_rule", 1, "match", "tittle"), "unknown key window_rule[1].match.tittle")
    assert "whole rule" in migrate.note_for(item)
    assert migrate.note_for(_item(("window_rule", 1, "opacity"), "unknown key")) == ""


def test_default_changes_follow_the_running_schema():
    glyph = NEW.options["appearance.title_bar.button_glyph"]
    assert migrate.default_change(glyph) == ("always", migrate.CHANGES["button-glyph"])
    assert migrate.default_change(NEW.options["animation.dim_unfocused.enabled"])[0] is False
    assert migrate.default_change(NEW.options["appearance.blur.passes"])[0] == 3
    # 7ce3efa still had the old defaults: nothing to say there
    assert migrate.default_change(OLD.options["animation.dim_unfocused.enabled"]) is None
    assert migrate.default_change(OLD.options["appearance.blur.passes"]) is None
    assert migrate.default_change(NEW.options["layout.gap"]) is None
