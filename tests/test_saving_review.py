"""Edits, comments and changes of other programs survive undo, include changes and saving."""

from __future__ import annotations

from pathlib import Path

import pytest

from umbrielmod import config, umbriel
from umbrielmod.config import Config, TomlFile


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch):
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


def write(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def test_undo_does_not_take_back_a_change_of_another_program(tmp_path):
    p = write(tmp_path / "config.toml", "[general]\ngaps = 1\n")
    cfg = Config(p)
    cfg.checkpoint(cfg.main)
    cfg.main.set(("general", "gaps"), 2)
    assert cfg.save().ok
    p.write_text("[general]\ngaps = 2\nother = true\n")
    cfg.refresh_from_disk()
    assert cfg.main.get(("general", "other")) is True
    cfg.undo()
    assert cfg.main.get(("general", "other")) is True and not cfg.dirty


def test_undo_does_not_take_back_a_change_in_an_include(tmp_path):
    p = write(tmp_path / "config.toml", '[include]\nfiles = ["a.toml"]\n')
    a = write(tmp_path / "a.toml", "[general]\ngaps = 1\n")
    cfg = Config(p)
    cfg.checkpoint(cfg.files[1])
    cfg.files[1].set(("general", "gaps"), 2)
    assert cfg.save().ok
    a.write_text("[general]\ngaps = 2\nother = true\n")
    cfg.refresh_from_disk()
    cfg.undo()
    assert cfg.files[1].get(("general", "other")) is True


def test_undo_still_works_after_an_unchanged_refresh(tmp_path):
    p = write(tmp_path / "config.toml", "[general]\ngaps = 1\n")
    cfg = Config(p)
    cfg.checkpoint(cfg.main)
    cfg.main.set(("general", "gaps"), 2)
    assert cfg.save().ok
    cfg.refresh_from_disk()
    assert cfg.undo() and cfg.main.get(("general", "gaps")) == 1


def test_edits_of_an_include_come_back_with_it(tmp_path):
    both = '[include]\nfiles = ["a.toml"]\n'
    p = write(tmp_path / "config.toml", both)
    write(tmp_path / "a.toml", "[general]\ngaps = 1\n")
    cfg = Config(p)
    cfg.files[1].set(("general", "gaps"), 7)
    p.write_text("[include]\nfiles = []\n")
    cfg.refresh_from_disk()
    assert len(cfg.files) == 1
    p.write_text(both)
    cfg.refresh_from_disk()
    assert cfg.files[1].get(("general", "gaps")) == 7 and cfg.files[1].dirty


RULES = """\
# my file

# about a
[[window_rule]]
app = "a"

# about b
[[window_rule]]
app = "b"

# about c
[[window_rule]]
app = "c"

# general options
[general]
gaps = 1
"""


@pytest.mark.parametrize("index, gone", [(0, "a"), (1, "b"), (2, "c")])
def test_deleting_a_rule_deletes_its_comment_only(tmp_path, index, gone):
    tf = TomlFile(write(tmp_path / "config.toml", RULES))
    tf.delete(("window_rule", index))
    assert tf.as_string() == RULES.replace(f'# about {gone}\n[[window_rule]]\napp = "{gone}"\n\n', "")


@pytest.mark.parametrize("move, order", [((0, 2), "bca"), ((2, 0), "cab"), ((0, 1), "bac"), ((2, 1), "acb")])
def test_moving_a_rule_takes_its_comment_along(tmp_path, move, order):
    tf = TomlFile(write(tmp_path / "config.toml", RULES))
    tf.move_table(("window_rule",), *move)
    rules = "".join(f'# about {n}\n[[window_rule]]\napp = "{n}"\n\n' for n in order)
    assert tf.as_string() == f"# my file\n\n{rules}# general options\n[general]\ngaps = 1\n"


def test_a_comment_like_line_in_a_string_is_no_comment(tmp_path):
    text = '[[r]]\ns = """\n# text\n[[r]]\n"""\n\n[[r]]\ns = "b"\n'
    tf = TomlFile(write(tmp_path / "config.toml", text))
    tf.delete(("r", 1))
    assert tf.get(("r",)) == [{"s": "# text\n[[r]]\n"}]


def test_overwrite_counts_only_for_what_was_seen(tmp_path):
    p = write(tmp_path / "config.toml", "[general]\n")
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    p.write_text("[general]\n# first\n")
    seen = cfg.save()
    assert seen.reason == "conflict"
    p.write_text("[general]\n# second\n")
    again = cfg.save(overwrite_external=seen.on_disk)
    assert again.reason == "conflict" and "# second" in p.read_text()
    assert cfg.save(overwrite_external=again.on_disk).ok and "x = 1" in p.read_text()
