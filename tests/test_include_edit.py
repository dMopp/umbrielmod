"""Editing included files (#63): which file an edit goes to, locked files, and splitting
the main file without changing what Umbriel reads. No GTK."""

from __future__ import annotations

import os
import shutil
import tomllib
from pathlib import Path

import pytest

from umbrielmod import split, umbriel
from umbrielmod.config import Config, plain


@pytest.fixture
def no_umbriel(monkeypatch):
    """Saving validates with `umbriel`, which CI and the Nix build do not have."""
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([], ""))


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


MAIN = """\
[include]
files = ["noctalia.toml", "keybinds.toml", "rules.toml"]

[layout]
gap = 4
"""
BINDS = '[keybinds]\n"Mod+A" = "spawn a" # keep me\n'
RULES = '[[window_rule]]\nmatch.app_id = "foot"\nopacity = 0.9\n'
THEME = '[colors]\nbackground = "#000000FF"\n'


def make(tmp_path: Path, main: str = MAIN, **files: str) -> Config:
    files = {"noctalia": THEME, "keybinds": BINDS, "rules": RULES, **files}
    for name, text in files.items():
        write(tmp_path / f"{name}.toml", text)
    return Config(write(tmp_path / "config.toml", main))


def by_name(cfg: Config, name: str):
    return next(f for f in cfg.files if f.path.name == name)


def unlock(cfg: Config, *names: str) -> None:
    for name in names:
        cfg.set_unlocked(by_name(cfg, name), True)


# --------------------------------------------------------------------------- which file


def test_locked_includes_stay_as_today(tmp_path):
    cfg = make(tmp_path)
    assert cfg.write_file(("colors", "background")) is cfg.main  # "Set here"
    assert cfg.write_file(("keybinds", "Mod+B")) is cfg.main
    assert cfg.editable_files() == [cfg.main]


def test_an_unlocked_include_gets_the_edits_of_its_values(tmp_path):
    cfg = make(tmp_path)
    unlock(cfg, "keybinds.toml")
    assert cfg.write_file(("keybinds", "Mod+A")).path.name == "keybinds.toml"
    assert cfg.write_file(("colors", "background")) is cfg.main  # noctalia stays locked
    assert cfg.write_file(("layout", "gap")) is cfg.main


def test_the_choice_is_remembered_per_path(tmp_path):
    cfg = make(tmp_path)
    unlock(cfg, "keybinds.toml")
    again = Config(cfg.main.path)
    assert again.editable(by_name(again, "keybinds.toml"))
    assert not again.editable(by_name(again, "noctalia.toml"))
    again.set_unlocked(by_name(again, "keybinds.toml"), False)
    assert not Config(cfg.main.path).editable_files()[1:]


def test_new_entries_go_where_the_section_is(tmp_path):
    cfg = make(tmp_path)
    assert cfg.new_entry_file("keybinds") is cfg.main  # nothing unlocked
    unlock(cfg, "keybinds.toml", "rules.toml")
    assert cfg.new_entry_file("keybinds").path.name == "keybinds.toml"
    assert cfg.new_entry_file("window_rule").path.name == "rules.toml"
    assert cfg.new_entry_file("output") is cfg.main
    assert cfg.write_file(("keybinds", "Mod+B")).path.name == "keybinds.toml"


def test_of_several_files_with_the_section_the_last_applied_wins(tmp_path):
    main = '[include]\nfiles = ["keybinds.toml", "more.toml"]\n'
    cfg = make(tmp_path, main, more='[keybinds]\n"Mod+M" = "spawn m"\n')
    unlock(cfg, "keybinds.toml", "more.toml")
    assert cfg.new_entry_file("keybinds").path.name == "more.toml"


def test_the_picked_file_for_a_section_counts_while_it_can_be_edited(tmp_path):
    cfg = make(tmp_path)
    unlock(cfg, "keybinds.toml", "rules.toml")
    cfg.set_entry_target("keybinds", cfg.main)
    assert cfg.new_entry_file("keybinds") is cfg.main
    cfg.set_entry_target("keybinds", by_name(cfg, "rules.toml"))
    assert cfg.new_entry_file("keybinds").path.name == "rules.toml"
    assert Config(cfg.main.path).new_entry_file("keybinds").path.name == "rules.toml"
    cfg.set_unlocked(by_name(cfg, "rules.toml"), False)
    assert cfg.new_entry_file("keybinds").path.name == "keybinds.toml"


def test_a_new_key_of_an_entry_goes_to_the_file_of_that_entry(tmp_path):
    main = '[include]\nfiles = ["outputs.toml"]\n'
    cfg = make(tmp_path, main, outputs='[output."DP-1"]\nscale = 1.5\n')
    cfg.set_entry_target("output", cfg.main)
    unlock(cfg, "outputs.toml")
    assert cfg.write_file(("output", "DP-1", "position")).path.name == "outputs.toml"
    assert cfg.write_file(("output", "DP-2", "position")) is cfg.main


def test_a_dropped_rule_list_takes_no_new_rules(tmp_path):
    cfg = make(tmp_path, 'window_rule = []\n\n[include]\nfiles = ["rules.toml"]\n')
    unlock(cfg, "rules.toml")
    assert cfg.new_entry_file("window_rule") is cfg.main


def test_shadowing_names_the_file_applied_later(tmp_path):
    cfg = make(tmp_path, MAIN + '\n[keybinds]\n"Mod+X" = "spawn x"\n')
    unlock(cfg, "keybinds.toml")
    binds = by_name(cfg, "keybinds.toml")
    assert cfg.shadowing(binds, ("keybinds", "Mod+X")) is cfg.main
    assert cfg.shadowing(binds, ("keybinds", "Mod+A")) is None


# --------------------------------------------------------------------------- blocked files


def test_files_that_cannot_be_written_are_never_unlocked(tmp_path):
    cfg = make(tmp_path, '[include]\nfiles = ["keybinds.toml", "ro/theme.toml", "bad.toml"]\n'
                         '[include.optional]\nfiles = ["gone.toml"]\n', bad="[x\n")
    write(tmp_path / "ro" / "theme.toml", THEME)
    cfg.reload()
    (tmp_path / "keybinds.toml").chmod(0o444)
    (tmp_path / "ro").chmod(0o555)
    try:
        for name in ("keybinds.toml", "theme.toml", "bad.toml", "gone.toml"):
            tf = by_name(cfg, name)
            cfg.set_unlocked(tf, True)
            if os.geteuid() != 0:
                assert cfg.unlock_blocker(tf), name
                assert not cfg.editable(tf), name
        if os.geteuid() != 0:
            assert cfg.write_file(("colors", "background")) is cfg.main
            assert cfg.write_file(("keybinds", "Mod+A")) is cfg.main
    finally:
        (tmp_path / "ro").chmod(0o755)


# --------------------------------------------------------------------------- objects, saving, undo


def test_the_file_object_stays_when_the_includes_are_read_again(tmp_path):
    cfg = make(tmp_path)
    binds = by_name(cfg, "keybinds.toml")
    cfg.resolve_includes()
    cfg.refresh_from_disk()
    binds.set(("keybinds", "Mod+B"), "spawn b")
    assert binds in cfg.dirty_files()


def test_saving_writes_only_the_edited_include_with_a_backup(tmp_path, no_umbriel):
    cfg = make(tmp_path)
    unlock(cfg, "keybinds.toml")
    binds = cfg.write_file(("keybinds", "Mod+A"))
    cfg.checkpoint(binds)
    binds.set(("keybinds", "Mod+A"), "spawn z")
    before = (tmp_path / "config.toml").read_text()
    result = cfg.save(accept_warnings=True)
    assert result.ok, result.message
    assert (tmp_path / "keybinds.toml").read_text() == BINDS.replace('"spawn a"', '"spawn z"')
    assert (tmp_path / "config.toml").read_text() == before
    assert cfg.undo() and binds.get(("keybinds", "Mod+A")) == "spawn a"
    assert cfg.redo() and binds.get(("keybinds", "Mod+A")) == "spawn z"


def test_one_undo_step_for_several_files(tmp_path):
    cfg = make(tmp_path)
    binds, rules = by_name(cfg, "keybinds.toml"), by_name(cfg, "rules.toml")
    cfg.checkpoint(binds, rules)
    binds.set(("keybinds", "Mod+A"), "spawn z")
    rules.set(("window_rule", 0, "opacity"), 0.5)
    assert cfg.undo() and not cfg.dirty_files()
    assert cfg.redo() and cfg.dirty_files() == [binds, rules]


# --------------------------------------------------------------------------- splitting

FULL = """\
# My configuration

[include]
files = ["noctalia.toml"]

[general]
autostart = [
  "kitty",  # [not a header]
]

# --- keys ---
[keybinds]
"Mod+A" = "spawn a" # trailing
# "Mod+B" = "spawn b"

[layout]
gap = 4

# first rule
[[window_rule]]
match.app_id = "foot"
opacity = 0.9

[output."DP-1"]
scale = 1.5

[[window_rule]]
match.app_id = "kitty"
opacity = 0.8

[appearance]
note = \"\"\"
[also not a header]
\"\"\"
[appearance.shadow]
enabled = true

[[layer_rule]]
match.namespace = "bar"
"""
ASSIGN = {"keybinds": "keybinds.toml", "output": "outputs.toml", "window_rule": "rules.toml",
          "layer_rule": "rules.toml", "appearance": "appearance.toml"}


def split_config(tmp_path: Path, text: str = FULL) -> Config:
    write(tmp_path / "noctalia.toml", THEME)
    return Config(write(tmp_path / "config.toml", text))


def test_split_keeps_the_configuration_comments_and_existing_includes(tmp_path, no_umbriel):
    cfg = split_config(tmp_path)
    merged = cfg.merged()
    plan = split.plan(cfg, ASSIGN)
    assert [d.status for d in plan.changes.files] == ["changed", "new", "new", "new", "new"]
    assert not cfg.dirty
    new = split.apply(cfg, plan)
    assert cfg.merged() == merged
    assert [f.path.name for f in new] == ["keybinds.toml", "outputs.toml", "rules.toml", "appearance.toml"]
    assert all(cfg.editable(f) for f in new) and not cfg.editable(by_name(cfg, "noctalia.toml"))
    assert cfg.main.get(("include", "files")) == ["noctalia.toml", "keybinds.toml", "outputs.toml", "rules.toml",
                                                  "appearance.toml"]
    main = cfg.main.as_string()
    assert main.startswith("# My configuration\n") and "[not a header]" in main and "--- keys ---" not in main
    assert new[0].as_string() == '# --- keys ---\n[keybinds]\n"Mod+A" = "spawn a" # trailing\n# "Mod+B" = "spawn b"\n'
    assert new[2].as_string().startswith("# first rule\n[[window_rule]]\n")
    assert [r["match"] for r in new[2].get(("window_rule",))] == [{"app_id": "foot"}, {"app_id": "kitty"}]
    assert "[also not a header]" in new[3].get(("appearance", "note"))

    result = cfg.save(accept_warnings=True)
    assert result.ok, result.message
    assert plain(Config(cfg.main.path).merged()) == merged
    assert (tmp_path / "noctalia.toml").read_text() == THEME


def test_split_is_undone_and_redone_as_one_step(tmp_path):
    cfg = split_config(tmp_path)
    split.apply(cfg, split.plan(cfg, ASSIGN))
    texts = {f.path.name: f.as_string() for f in cfg.files}
    assert cfg.undo()
    assert cfg.main.as_string() == FULL and not cfg.dirty and len(cfg.files) == 2
    assert cfg.redo()
    assert {f.path.name: f.as_string() for f in cfg.files} == texts
    assert cfg.undo() and not (tmp_path / "keybinds.toml").exists()


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")
def test_split_validates_like_before(tmp_path):
    text = FULL.replace('note = """\n[also not a header]\n"""\n', "")
    cfg = split_config(tmp_path, text.replace("[keybinds]\n", '[keybinds]\n"Mod+Z" = "close-window"\n'))  # a warning
    before = cfg.check()
    split.apply(cfg, split.plan(cfg, ASSIGN))
    after = cfg.check()
    assert after.ok == before.ok
    assert sorted(d.message for d in after.diagnostics) == sorted(d.message for d in before.diagnostics)
    moved = [d for d in after.diagnostics if "Mod+Z" in d.message]
    assert moved and Path(moved[0].file).name == "keybinds.toml", after.diagnostics
    assert cfg.save(accept_warnings=True).ok
    assert sorted(d.message for d in Config(cfg.main.path).check().diagnostics) == sorted(
        d.message for d in before.diagnostics)


def test_split_leaves_what_includes_hold_and_refuses_bad_names(tmp_path):
    cfg = split_config(tmp_path, FULL + '\n[colors]\nforeground = "#FFFFFFFF"\n')
    reasons = split.sections(cfg)
    assert reasons["colors"] and reasons["keybinds"] is None and "include" not in reasons
    write(tmp_path / "taken.toml", "")
    for assignment in ({"colors": "c.toml"}, {"layout": "taken.toml"}, {"layout": "sub/l.toml"},
                       {"layout": "noctalia.toml"}, {"layout": "l.conf"}, {}):
        with pytest.raises(split.SplitError):
            split.plan(cfg, assignment)
    assert not cfg.dirty


def test_split_of_a_config_without_includes(tmp_path):
    cfg = split_config(tmp_path, 'x.y = 1\n\n[layout]\ngap = 2\n\n[keybinds]\n"Mod+A" = "spawn a"')
    assert split.sections(cfg)["x"]
    split.apply(cfg, split.plan(cfg, {"keybinds": "keybinds.toml"}))
    assert tomllib.loads(cfg.main.as_string())["include"]["files"] == ["keybinds.toml"]
    assert cfg.effective(("keybinds", "Mod+A")) == "spawn a"


def test_default_file_names_follow_the_sidebar_pages(tmp_path):
    pages = [("outputs", ("output",)), ("window_rule", ("window_rule",)), ("layer_rule", ("layer_rule",)),
             ("appearance", ("appearance", "colors"))]
    assert [split.default_file(s, pages) for s in ("output", "window_rule", "layer_rule", "colors", "drm")] == \
        ["outputs.toml", "rules.toml", "rules.toml", "appearance.toml", "drm.toml"]
