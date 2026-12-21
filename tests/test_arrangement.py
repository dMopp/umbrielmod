"""Moving outputs in the arrangement with the keyboard (no GTK)."""

from __future__ import annotations

import pytest

from umbrielmod import arrangement as keys


@pytest.mark.parametrize(("key", "shift", "delta"), [
    ("Left", False, (-10, 0)), ("Right", False, (10, 0)), ("Up", False, (0, -10)), ("Down", False, (0, 10)),
    ("Left", True, (-100, 0)), ("Down", True, (0, 100)), ("KP_Right", False, (10, 0)),
])
def test_arrow_keys_move_by_a_step_and_with_shift_further(key, shift, delta):
    assert keys.arrow_delta(key, shift) == delta


@pytest.mark.parametrize("key", ["Tab", "a", "Return", "", "Page_Up"])
def test_other_keys_do_not_move(key):
    assert keys.arrow_delta(key, False) is None


def test_nudge_then_normalize_puts_the_top_left_output_at_zero():
    rects = {"DP-1": [0.0, 0.0, 1920.0, 1080.0], "HDMI-A-1": [1920.0, 0.0, 1280.0, 1024.0]}
    keys.nudge(rects, "HDMI-A-1", 0, 10)
    assert rects["HDMI-A-1"][:2] == [1920.0, 10.0]
    keys.nudge(rects, "DP-1", -100, 0)  # left of everything: the others move right when normalized
    assert keys.normalize(rects) == {"DP-1": (0, 0), "HDMI-A-1": (2020, 10)}
    assert rects["DP-1"][2:] == [1920.0, 1080.0]  # sizes stay


def test_normalize_rounds_and_handles_no_outputs():
    assert keys.normalize({}) == {}
    assert keys.normalize({"a": [10.4, -5.6, 1, 1]}) == {"a": (0, 0)}
    assert keys.normalize({"a": [10.4, 3.0, 1, 1], "b": [0.0, 0.0, 1, 1]}) == {"a": (10, 3), "b": (0, 0)}


def test_tab_walks_through_the_outputs_then_leaves():
    names = ["DP-1", "DP-2", "HDMI-A-1"]
    assert keys.step_selection(names, None, True) == "DP-1"
    assert keys.step_selection(names, None, False) == "HDMI-A-1"
    assert keys.step_selection(names, "DP-1", True) == "DP-2"
    assert keys.step_selection(names, "HDMI-A-1", True) is None  # Tab leaves after the last one
    assert keys.step_selection(names, "DP-1", False) is None  # Shift+Tab before the first one
    assert keys.step_selection(names, "gone", True) == "DP-1"
    assert keys.step_selection([], None, True) is None
