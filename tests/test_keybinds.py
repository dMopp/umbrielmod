import pytest

from umbrielmod.umbriel import split_action

try:  # GTK module; without PyGObject the tests marked `gtk` are skipped
    from umbrielmod.pages.keybinds import compose_bind, find_conflicts, normalize_combo, parse_bind
except (ImportError, ValueError):
    pass


@pytest.mark.gtk
def test_normalize():
    assert normalize_combo("Mod+Shift+Q") == normalize_combo("shift+mod+q")
    assert normalize_combo("Control+Alt+Delete") == normalize_combo("Ctrl+Alt+Delete")
    assert normalize_combo("Mod") == "mod"


@pytest.mark.gtk
def test_conflicts_respect_submap():
    binds = {
        "Mod+Shift+Q": "a",
        "Shift+Mod+Q": "b",
        "Mod+Q": "c",
        "submap[resize],Mod+Q": "d",
        "submap[resize]mod+q": "e",
        "submap[other],Mod+Q": "f",
        "Mod+R": "g",
        "mod+r": {"action": "h", "submap": "resize"},  # the submap to go to, not the one it applies in
    }
    assert find_conflicts(binds) == {
        "Mod+Shift+Q": ["Shift+Mod+Q"], "Shift+Mod+Q": ["Mod+Shift+Q"],
        "submap[resize],Mod+Q": ["submap[resize]mod+q"], "submap[resize]mod+q": ["submap[resize],Mod+Q"],
        "Mod+R": ["mod+r"], "mod+r": ["Mod+R"],
    }


@pytest.mark.gtk
def test_compose_roundtrip():
    assert compose_bind("window-close", {"repeat": True, "submap": ""}) == "window-close"
    value = compose_bind("spawn:kitty", {"repeat": False, "cooldown_ms": 0})
    assert value == {"action": "spawn:kitty", "repeat": False}
    assert parse_bind(value) == ("spawn:kitty", {"repeat": False})
    release = {"release": "submap reset"}
    assert compose_bind(*parse_bind(release)) == release


@pytest.mark.gtk
def test_mod_is_the_configured_modifier():
    assert normalize_combo("Mod+Q", "Alt") == normalize_combo("Alt+Q", "Alt")
    assert normalize_combo("Mod+Q", "Alt") != normalize_combo("Super+Q", "Alt")
    assert normalize_combo("Mod+Q", "Win") == normalize_combo("Super+Q", "Win")


def test_split_action():
    assert split_action("workspace-switch 1") == ("workspace-switch", "1")
    assert split_action("workspace-switch:1") == ("workspace-switch", "1")
    assert split_action("spawn foot -e a:b") == ("spawn", "foot -e a:b")
    assert split_action("window-close") == ("window-close", "")
