"""The regex fields of rules (string or list of strings): shown as typed, saved escaped (no GTK)."""

from __future__ import annotations

import tomllib

import pytest

from umbrielmod.config import Config, text_or_list_shown, text_or_list_value

REGEXES = [
    r"^org\.gnome\.Nautilus$",  # backslashes: the field shows one, the file has what TOML needs
    r"\d+ - Mozilla Firefox",
    '"quoted" title',
    "it's",
    "[Ff]irefox",  # starts with a bracket, but is no TOML list
    "[a-z]+\\.desktop",
    "plain",
]


@pytest.mark.parametrize("regex", REGEXES)
def test_one_regex_is_shown_as_it_is_and_read_back(regex):
    assert text_or_list_shown(regex) == regex
    assert text_or_list_value(regex) == regex


def test_lists_are_toml_lists():
    assert text_or_list_shown(["firefox", "chromium"]) == '["firefox", "chromium"]'
    assert text_or_list_value('["firefox", "chromium"]') == ["firefox", "chromium"]
    assert text_or_list_value(' ["a\\\\.b"] ') == ["a\\.b"]  # inside a TOML list TOML's escaping applies
    assert text_or_list_value("[]") == []
    assert text_or_list_value("[1, 2]") == "[1, 2]"  # not a list of strings: text
    assert text_or_list_value('["unclosed"') == '["unclosed"'


@pytest.mark.parametrize("regex", REGEXES)
def test_round_trip_through_the_file(tmp_path, regex):
    """Field text → value → file on disk → value → field text gives the same text."""
    path = tmp_path / "config.toml"
    path.write_text("[[window_rule]]\nopacity = 0.9\n")
    cfg = Config(path)
    cfg.main.set(("window_rule", 0, "match", "app_id"), text_or_list_value(regex))
    path.write_text(cfg.main.as_string())
    assert tomllib.loads(path.read_text())["window_rule"][0]["match"]["app_id"] == regex
    again = Config(path).main.get(("window_rule", 0, "match", "app_id"))
    assert text_or_list_shown(again) == regex


def test_a_hand_written_literal_string_stays_literal(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[[window_rule]]\nmatch.app_id = '^org\\.gnome\\.Nautilus$'\n")
    cfg = Config(path)
    cfg.main.set(("window_rule", 0, "match", "app_id"), r"^org\.gnome\.Files$")
    assert cfg.main.as_string() == "[[window_rule]]\nmatch.app_id = '^org\\.gnome\\.Files$'\n"
    cfg.main.set(("window_rule", 0, "match", "app_id"), "it's")  # cannot be a literal string: a basic one
    assert tomllib.loads(cfg.main.as_string())["window_rule"][0]["match"]["app_id"] == "it's"
