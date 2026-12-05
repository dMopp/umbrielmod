"""Rules from an open window or layer: `umbriel layers --json`, match tables, regex escaping (no GTK)."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from umbrielmod import rule_match as rm
from umbrielmod import umbriel
from umbrielmod.config import TomlFile

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LAYERS_TEXT = (FIXTURES / "umbriel-layers.json").read_text()  # `umbriel layers --json`, Umbriel 0.1.0 (anonymised)
WINDOWS_TEXT = (FIXTURES / "umbriel-windows-event.json").read_text()  # first `umbriel subscribe windows` event


# ------------------------------------------------------------------ umbriel layers --json


def test_layers_json_fixture():
    layers = umbriel.parse_layers_json(LAYERS_TEXT)
    assert [(lr.namespace, lr.layer, lr.output) for lr in layers] == [
        ("wallpaper", "background", "HDMI-A-1"),
        ("bar-top", "top", "HDMI-A-1"),
        ("bar-bottom", "top", "HDMI-A-1"),
        ("dock", "top", "HDMI-A-1"),
        ("bar-top", "top", "DP-1"),
        ("launcher", "overlay", "HDMI-A-1"),
    ]
    assert layers[0].anchor == ("top", "bottom", "left", "right") and layers[0].mapped and not layers[0].focused
    assert layers[5].focused and layers[5].anchor == () and layers[5].keyboard_interactivity == "exclusive"


def test_layers_json_takes_a_plain_list_and_odd_entries():
    text = """[
        {"namespace": "osd"},
        {"namespace": "panel", "layer": "middle", "output": 7, "anchor": ["top", 3], "mapped": false},
        {"namespace": "", "layer": "top"},
        {"layer": "top"},
        "garbage",
        {"namespace": ["not", "text"]}
    ]"""
    assert umbriel.parse_layers_json(text) == [
        umbriel.Layer("osd"),
        umbriel.Layer("panel", layer="", output="", anchor=("top",), mapped=False),
    ]


@pytest.mark.parametrize("text", ["not json", "{}", '{"error": "unknown command"}', '"layers"', "", '{"ok": 3}'])
def test_layers_json_rejects_other_output(text):
    assert umbriel.parse_layers_json(text) is None


def _proc(stdout: str, code: int = 0):
    return lambda *a, **k: subprocess.CompletedProcess(list(a), code, stdout, "")


def test_layers_asks_umbriel(monkeypatch):
    calls = []
    monkeypatch.setattr(umbriel, "_run", lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, LAYERS_TEXT, ""))
    assert len(umbriel.layers()) == 6 and calls == [("layers", "--json")]


@pytest.mark.parametrize("run", [
    _proc("usage: umbriel <command>\n", 2),  # an Umbriel without `layers`
    _proc("background\twallpaper\tHDMI-A-1\tyes\n"),  # text instead of JSON
    _proc('{"error": "no compositor"}'),
])
def test_layers_of_old_or_absent_umbriel_are_empty(monkeypatch, run):
    monkeypatch.setattr(umbriel, "_run", run)
    assert umbriel.layers() == []


def test_layers_without_binary(monkeypatch):
    monkeypatch.setattr(umbriel, "BINARY", "/nonexistent/umbriel")
    assert umbriel.layers() == []


# ------------------------------------------------------------------ umbriel subscribe windows


def test_windows_event_fixture():
    wins = umbriel.parse_windows_event(WINDOWS_TEXT)
    assert [(w["app_id"], w["title"]) for w in wins] == [
        ("org.example.Browser", "Example Domain — Browser"),
        ("org.example.Browser", "Release notes (v2.0) — Browser"),
        ("terminal", "~/src: make [1/2]"),
    ]


@pytest.mark.parametrize("text", ["", "garbage", "[]", '{"event": "windows"}', '{"data": {"a": 1}}'])
def test_windows_event_other_text(text):
    assert umbriel.parse_windows_event(text) == []


# ------------------------------------------------------------------ regex escaping


@pytest.mark.parametrize("text", [
    "org.example.Browser", "Release notes (v2.0) — Browser", "~/src: make [1/2]", r"a.^$*+?()[]{}|\b", "Grüße – ✓",
])
def test_exact_regex_matches_only_the_text(text):
    rx = rm.exact_regex(text)
    assert rx.startswith("^") and rx.endswith("$")
    assert re.fullmatch(rx, text) and re.search(rx, text)
    assert not re.search(rx, text + "x") and not re.search(rx, "x" + text)


def test_exact_regex_escapes_dots():
    assert rm.exact_regex("org.example.Browser") == r"^org\.example\.Browser$"
    assert not re.search(rm.exact_regex("a.b"), "axb")


# ------------------------------------------------------------------ window rules


BROWSER = {"app_id": "org.example.Browser", "title": "Release notes (v2.0) — Browser"}


def test_window_match_by_app_id_title_or_both():
    assert rm.window_match_choices(BROWSER) == ["app_id", "title", "both"]
    assert rm.window_match(BROWSER, rm.BY_APP_ID) == {"app_id": r"^org\.example\.Browser$"}
    assert rm.window_match(BROWSER, rm.BY_TITLE) == {"title": r"^Release notes \(v2\.0\) — Browser$"}
    assert rm.window_match(BROWSER, rm.BY_BOTH) == {"app_id": r"^org\.example\.Browser$",
                                                    "title": r"^Release notes \(v2\.0\) — Browser$"}


@pytest.mark.parametrize(("win", "choices"), [
    ({"app_id": "foot", "title": ""}, ["app_id"]),
    ({"app_id": None, "title": "Untitled"}, ["title"]),
    ({"title": "Untitled"}, ["title"]),
    ({"app_id": "", "title": ""}, []),
    ({}, []),
])
def test_window_match_only_by_what_the_window_has(win, choices):
    assert rm.window_match_choices(win) == choices
    for by in choices:
        assert rm.window_match(win, by)
    assert rm.window_match(win, rm.BY_BOTH) == {k: rm.exact_regex(v) for k, v in win.items() if v}


def test_window_toasts():
    assert rm.window_toast(BROWSER, rm.BY_APP_ID) == "Rule for org.example.Browser created (Release notes (v2.0) — Browser)"
    assert rm.window_toast({"app_id": "foot"}, rm.BY_APP_ID) == "Rule for foot created"
    assert rm.window_toast(BROWSER, rm.BY_TITLE) == "Rule for window title “Release notes (v2.0) — Browser” created"
    assert rm.window_toast(BROWSER, rm.BY_BOTH) == (
        "Rule for org.example.Browser with title “Release notes (v2.0) — Browser” created")


# ------------------------------------------------------------------ layer rules


def test_layer_rule_matches_the_namespace():
    assert rm.layer_rule("bar-top") == {"match": {"namespace": "^bar-top$"}}
    assert rm.layer_rule("waybar.1") == {"match": {"namespace": r"^waybar\.1$"}}


def test_layer_items_one_entry_per_namespace():
    items = rm.layer_items(umbriel.parse_layers_json(LAYERS_TEXT))
    assert items == [
        ("wallpaper", "background layer on HDMI-A-1"),
        ("bar-top", "top layer on HDMI-A-1, DP-1"),
        ("bar-bottom", "top layer on HDMI-A-1"),
        ("dock", "top layer on HDMI-A-1"),
        ("launcher", "overlay layer on HDMI-A-1"),
    ]
    assert rm.layer_items([umbriel.Layer("osd")]) == [("osd", "? layer")]
    assert rm.layer_items([umbriel.Layer("osd", "top"), umbriel.Layer("osd", "overlay")]) == [("osd", "top, overlay layer")]
    assert rm.layer_items([]) == []


# ------------------------------------------------------------------ written to the config


def _with_rules(tmp_path: Path) -> TomlFile:
    tf = TomlFile(tmp_path / "config.toml")
    for section, value in (("window_rule", {"match": rm.window_match(BROWSER, rm.BY_BOTH)}),
                           ("window_rule", {"match": rm.window_match({"title": "~/src: make [1/2]"}, rm.BY_TITLE)}),
                           ("layer_rule", rm.layer_rule("bar-top"))):
        idx = tf.append_table((section,), {})
        for k, v in value.items():
            tf.set((section, idx, k), v)
    return tf


def test_rules_keep_their_regex_in_toml(tmp_path):
    data = tomllib.loads(_with_rules(tmp_path).as_string())
    assert data["window_rule"][0]["match"] == {"app_id": r"^org\.example\.Browser$",
                                               "title": r"^Release notes \(v2\.0\) — Browser$"}
    assert data["window_rule"][1]["match"] == {"title": r"^~/src: make \[1/2\]$"}
    assert data["layer_rule"] == [{"match": {"namespace": "^bar-top$"}}]


@pytest.mark.skipif(not umbriel.available(), reason="needs the umbriel binary")
def test_umbriel_accepts_the_rules(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(_with_rules(tmp_path).as_string())
    result = umbriel.check(str(path))
    assert not result.failed and not result.diagnostics, result.output
