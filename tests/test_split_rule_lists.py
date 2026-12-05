"""Rule lists split by other tables keep their place.

tomlkit (0.15.x) moves a ``[[window_rule]]`` that stands after other tables up
to the first entry of that list when it renders the document. UmbrielMod must
neither call such a file changed right after loading it nor reorder it when it
saves an edit somewhere else.
"""

from __future__ import annotations

import difflib
from pathlib import Path

import pytest
import tomlkit

from umbrielmod import config, umbriel
from umbrielmod.config import Config, TomlFile

SPLIT = """\
# rules
[[window_rule]]
match = { app_id = "a" }
opacity = 0.9 # first

# general options
[general]
gaps = 4
border = 2

# more rules, kept down here on purpose
[[window_rule]]
match = { app_id = "b" }
opacity = 0.8

[[window_rule]]
match = { app_id = "c" }
opacity = 0.7
"""


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch):
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


@pytest.fixture
def split(tmp_path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(SPLIT)
    return path


def changes(before: str, after: str) -> list[str]:
    """The removed (``-``) and added (``+``) lines between two texts."""
    return [line.rstrip("\n") for line in difflib.ndiff(before.splitlines(True), after.splitlines(True))
            if line[:1] in "+-"]


def apps(text: str) -> list[str]:
    return [rule["match"]["app_id"] for rule in tomlkit.parse(text).unwrap()["window_rule"]]


def test_tomlkit_still_reorders_split_rule_lists():
    """The reason for TomlFile._src: drop the workaround once this fails."""
    text = "[[a]]\nx = 1\n[b]\ny = 2\n[[a]]\nx = 3\n"
    assert tomlkit.parse(text).as_string() != text


def test_loading_is_no_change(split):
    tf = TomlFile(split)
    assert not tf.dirty and tf.as_string() == SPLIT
    cfg = Config(split)
    assert not cfg.dirty and cfg.dirty_files() == []


def test_option_in_another_table_changes_only_its_line(split):
    tf = TomlFile(split)
    tf.set(("general", "gaps"), 8)
    assert tf.dirty
    assert changes(SPLIT, tf.as_string()) == ["- gaps = 4", "+ gaps = 8"]
    assert apps(tf.as_string()) == ["a", "b", "c"]


def test_new_option_and_new_table(split):
    tf = TomlFile(split)
    tf.set(("general", "focus"), True)
    tf.set(("decoration", "blur"), True)
    text = tf.as_string()
    assert [c for c in changes(SPLIT, text) if c.strip("+ ")] == ["+ focus = true", "+ [decoration]", "+ blur = true"]
    assert text.index("focus = true") < text.index("# more rules")
    assert text.rstrip().endswith("[decoration]\nblur = true")  # after the last rule, not inside it
    assert tomlkit.parse(text).unwrap()["window_rule"][2] == {"match": {"app_id": "c"}, "opacity": 0.7}


def test_rule_in_the_second_block_changes_in_place(split):
    tf = TomlFile(split)
    tf.set(("window_rule", 1, "opacity"), 0.5)
    assert changes(SPLIT, tf.as_string()) == ["- opacity = 0.8", "+ opacity = 0.5"]


def test_delete_a_rule_in_the_second_block(split):
    tf = TomlFile(split)
    tf.delete(("window_rule", 2))
    text = tf.as_string()
    assert apps(text) == ["a", "b"]
    assert all(c.startswith("-") for c in changes(SPLIT, text))
    assert text.index("[general]") < text.index('"b"')


def test_delete_the_first_rule_keeps_the_second_block_below(split):
    tf = TomlFile(split)
    tf.delete(("window_rule", 0))
    text = tf.as_string()
    assert apps(text) == ["b", "c"]
    assert all(c.startswith("-") for c in changes(SPLIT, text))
    assert text.index("[general]") < text.index("# more rules") < text.index('"b"')


@pytest.mark.parametrize("move, order", [((2, 1), ["a", "c", "b"]), ((2, 0), ["c", "a", "b"]),
                                         ((0, 2), ["b", "c", "a"])])
def test_move_a_rule(split, move, order):
    tf = TomlFile(split)
    tf.move_table(("window_rule",), *move)
    text = tf.as_string()
    assert apps(text) == order
    # only the moved rule's lines come and go (with the comments tomlkit counts to its
    # body, as in any file); [general] stays where it is
    assert not [c for c in changes(SPLIT, text) if any(s in c for s in ("[general]", "gaps", "border"))]
    assert "[general]\ngaps = 4\nborder = 2\n" in text
    assert text.index("[general]") < text.index("# more rules") < text.index('"b"')


def test_append_a_rule_goes_to_the_end(split):
    tf = TomlFile(split)
    tf.append_table(("window_rule",), {"opacity": 1.0})
    text = tf.as_string()
    assert text.startswith(SPLIT)
    assert tomlkit.parse(text).unwrap()["window_rule"][3] == {"opacity": 1.0}


def test_save_writes_only_the_edit(split):
    cfg = Config(split)
    cfg.main.set(("general", "border"), 3)
    assert cfg.save().ok
    assert changes(SPLIT, split.read_text()) == ["- border = 2", "+ border = 3"]
    assert not cfg.dirty
    cfg.main.set(("window_rule", 2, "opacity"), 0.6)  # an edit after saving, on the same document
    assert cfg.save().ok
    assert changes(SPLIT, split.read_text()) == ["- border = 2", "+ border = 3", "- opacity = 0.7", "+ opacity = 0.6"]
    cfg.reload()
    assert not cfg.dirty


def test_undo_and_redo_keep_the_layout(split):
    cfg = Config(split)
    cfg.checkpoint(cfg.main)
    cfg.main.set(("general", "gaps"), 8)
    edited = cfg.main.as_string()
    assert cfg.undo() and cfg.main.as_string() == SPLIT and not cfg.dirty
    assert cfg.redo() and cfg.main.as_string() == edited
    cfg.main.set(("window_rule", 1, "opacity"), 0.5)  # edits on the restored text keep it too
    assert changes(SPLIT, cfg.main.as_string()) == ["- gaps = 4", "+ gaps = 8", "- opacity = 0.8", "+ opacity = 0.5"]


def test_raw_text_with_a_split_list_is_kept(split):
    tf = TomlFile(split)
    tf.set_text(SPLIT.replace("gaps = 4", "gaps = 6"))
    assert tf.as_string() == SPLIT.replace("gaps = 4", "gaps = 6")


def test_without_a_line_break_at_the_end(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(SPLIT.rstrip("\n"))
    tf = TomlFile(path)
    assert not tf.dirty
    tf.set(("general", "gaps"), 8)
    assert tf.as_string() == SPLIT.rstrip("\n").replace("gaps = 4", "gaps = 8")


def test_only_line_feeds_end_lines(tmp_path):
    """A comment may hold characters Python's splitlines() would break at."""
    text = SPLIT.replace("# first", "# first\u2028still the comment\x85and this")
    path = tmp_path / "config.toml"
    path.write_text(text)
    tf = TomlFile(path)
    tf.set(("general", "gaps"), 8)
    assert tf.as_string() == text.replace("gaps = 4", "gaps = 8")


def test_replay_gives_up_when_it_cannot_place_the_edit():
    """Never a different configuration: then the rendered text is used as before."""
    src = "[[a]]\nx = 1\n[b]\ny = 2\n[[a]]\nx = 3\n"
    base = tomlkit.parse(src).as_string()
    assert config._replay(src, base, base.replace("y = 2", "y = 5")) == src.replace("y = 2", "y = 5")
    assert config._replay(src, "[c]\n", "[c]\nz = 1\n") is None  # lines that are not in src
