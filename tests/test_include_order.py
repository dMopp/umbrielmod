"""The order in which Umbriel applies included files, and everything built on it.

docs/user/configuration.md, "Include": included files are applied in list
order, the including file last (recursively). Tables merge by key, rule lists
collect entries, scalars and plain arrays are replaced by the last file, and
``[]`` drops the entries of a rule list collected so far. The tests at the end
check UmbrielMod's prediction against the installed ``umbriel`` binary.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from umbrielmod import restart, shaders
from umbrielmod.config import Config, merge_files, merge_value


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def nested(tmp_path: Path, *, main: str = "", a: str = "", b: str = "", c: str = "", opt: str = "") -> Config:
    """config.toml includes a.toml and b.toml (and optional opt.toml); a.toml includes sub/c.toml."""
    write(tmp_path / "sub" / "c.toml", c)
    # the content first: a top-level key after [include] would land in that table
    write(tmp_path / "a.toml", a + '\n[include]\nfiles = ["sub/c.toml"]\n')
    write(tmp_path / "b.toml", b)
    if opt:
        write(tmp_path / "opt.toml", opt)
    return Config(write(tmp_path / "config.toml",
                        main + '\n[include]\nfiles = ["a.toml", "b.toml"]\n\n[include.optional]\nfiles = ["opt.toml"]\n'))


def names(files) -> list[str]:
    return [f.path.name for f in files]


# --------------------------------------------------------------------------- order


def test_apply_order_is_includes_first_and_the_including_file_last(tmp_path):
    cfg = nested(tmp_path, opt="[layout]\ngap = 1\n")
    assert names(cfg.files) == ["config.toml", "a.toml", "c.toml", "b.toml", "opt.toml"]  # as found
    assert names(cfg.apply_order()) == ["c.toml", "a.toml", "b.toml", "opt.toml", "config.toml"]


def test_a_missing_optional_include_changes_nothing(tmp_path):
    cfg = nested(tmp_path, main="[layout]\ngap = 3\n", b="[layout]\ngap = 9\n")
    assert names(cfg.apply_order()) == ["c.toml", "a.toml", "b.toml", "opt.toml", "config.toml"]
    assert not cfg.files[-1].exists
    assert cfg.effective(("layout", "gap")) == 3
    assert names(cfg.definers(("layout", "gap"))) == ["b.toml", "config.toml"]


def test_the_main_file_wins_over_its_includes(tmp_path):
    cfg = nested(tmp_path, main="[layout]\ngap = 3\n", a="[layout]\ngap = 7\n", c="[layout]\ngap = 8\n")
    assert cfg.effective(("layout", "gap")) == 3
    assert cfg.winner(("layout", "gap")) is cfg.main


def test_an_including_file_wins_over_what_it_includes(tmp_path):
    cfg = nested(tmp_path, a="[layout]\ngap = 7\n", c="[layout]\ngap = 8\n")
    assert cfg.effective(("layout", "gap")) == 7
    assert cfg.winner(("layout", "gap")).path.name == "a.toml"


def test_a_later_include_wins_over_an_earlier_one(tmp_path):
    cfg = nested(tmp_path, a="[layout]\ngap = 7\n", b="[layout]\ngap = 5\n", opt="[layout]\ngap = 4\n")
    assert cfg.effective(("layout", "gap")) == 4  # optional files come after files
    cfg = nested(tmp_path / "x", a="[layout]\ngap = 7\n", b="[layout]\ngap = 5\n")
    assert cfg.effective(("layout", "gap")) == 5


def test_tables_merge_by_key_and_plain_arrays_are_replaced(tmp_path):
    cfg = nested(tmp_path, main='[environment]\nB = "main"\n\n[general]\nautostart = ["kitty"]\n',
                 c='[environment]\nA = "c"\nB = "c"\n\n[general]\nautostart = ["foot", "waybar"]\n')
    assert cfg.effective(("environment",)) == {"A": "c", "B": "main"}
    assert cfg.effective(("general", "autostart")) == ["kitty"]
    assert cfg.effective(("layout", "gap"), 10) == 10


def test_include_tables_do_not_merge(tmp_path):
    # each file's [include] only says what that file reads
    cfg = nested(tmp_path)
    assert names(cfg.definers(("include", "files"))) == ["config.toml"]
    assert cfg.winner(("include", "files")) is cfg.main
    assert "include" not in cfg.merged()
    write(tmp_path / "plain.toml", "")
    cfg = Config(write(tmp_path / "only.toml", '[include]\nfiles = ["a.toml"]\n'))
    assert cfg.definers(("include", "optional", "files")) == []  # a.toml has its own include list


# --------------------------------------------------------------------------- rule lists


RULE = '[[window_rule]]\nmatch.app_id = "{0}"\nopacity = 0.9\n'


def test_rule_lists_collect_entries_in_apply_order(tmp_path):
    cfg = nested(tmp_path, main=RULE.format("main"), a=RULE.format("a"), b=RULE.format("b") + RULE.format("b2"),
                 c=RULE.format("c"))
    got = [(f.path.name, i) for f, i in cfg.collected(("window_rule",))]
    assert got == [("c.toml", 0), ("a.toml", 0), ("b.toml", 0), ("b.toml", 1), ("config.toml", 0)]
    assert [r["match"]["app_id"] for r in cfg.effective(("window_rule",))] == ["c", "a", "b", "b2", "main"]
    assert [r["match"]["app_id"] for r in cfg.merged()["window_rule"]] == ["c", "a", "b", "b2", "main"]


def test_an_empty_rule_list_drops_what_came_before(tmp_path):
    cfg = nested(tmp_path, main=RULE.format("main"), a=RULE.format("a"), b="window_rule = []\n",
                 c=RULE.format("c"))
    assert [(f.path.name, i) for f, i in cfg.collected(("window_rule",))] == [("config.toml", 0)]
    assert [r["match"]["app_id"] for r in cfg.effective(("window_rule",))] == ["main"]
    cfg = nested(tmp_path / "x", main="window_rule = []\n", a=RULE.format("a"))
    assert cfg.collected(("window_rule",)) == []
    assert cfg.effective(("window_rule",)) == []
    # entries after the empty list still add up
    cfg = nested(tmp_path / "y", main=RULE.format("main"), a="window_rule = []\n", b=RULE.format("b"),
                 c=RULE.format("c"))
    assert [f.path.name for f, _i in cfg.collected(("window_rule",))] == ["b.toml", "config.toml"]


def test_merge_value_follows_umbriel_deep_merge():
    # src/config/config_merge.cpp deepMerge
    assert merge_value({"a": 1, "t": {"x": 1}}, {"t": {"y": 2}}) == {"a": 1, "t": {"x": 1, "y": 2}}
    assert merge_value([{"r": 1}], [{"r": 2}]) == [{"r": 1}, {"r": 2}]
    assert merge_value([{"r": 1}], []) == []
    assert merge_value([1, 2], [3]) == [3]
    assert merge_value({"x": 1}, 5) == 5
    assert merge_value(5, {"x": 1}) == {"x": 1}
    assert merge_files([{"include": {"files": ["a"]}, "a": 1}, {"a": 2}]) == {"a": 2}


# --------------------------------------------------------------------------- consumers


def test_restart_follows_the_apply_order(tmp_path):
    cfg = nested(tmp_path, main="[general]\nxwayland = true\n", c="[general]\nxwayland = true\n")
    # the include changes, but the main file still sets the value
    cfg.files[2].set(("general", "xwayland"), False)
    assert restart.pending(cfg) == []
    # a rule list in an include adds to the main file's list instead of being replaced
    assert restart.changed_paths([{"window_rule": [{"a": 1}]}, {"window_rule": [{"b": 1}]}],
                                 [{"window_rule": []}, {"window_rule": [{"b": 1}]}]) == {("window_rule",)}


def test_palette_colours_use_the_winning_file(tmp_path):
    from umbrielmod.schema import Schema

    cfg = nested(tmp_path, main='[colors]\naccent_primary = "#111111ff"\n',
                 a='[colors]\naccent_primary = "#222222ff"\nwarning = "#333333ff"\n',
                 c='[colors]\nwarning = "#444444ff"\n')
    colours = dict(shaders.palette_colors(cfg, Schema({"options": []})))
    assert colours["accent_primary"] == "#111111ff"
    assert colours["warning"] == "#333333ff"


@pytest.mark.gtk
def test_keybinds_set_again_later_are_overridden_not_conflicting(tmp_path):
    from umbrielmod.pages.keybinds import bind_sources, find_conflicts_in, overridden_binds

    cfg = nested(tmp_path, main='[keybinds]\n"Mod+Q" = "close"\n',
                 a='[keybinds]\n"Mod+Q" = "kill"\n"Mod+W" = "a"\n', c='[keybinds]\n"Mod+W" = "c"\n')
    over = overridden_binds(cfg)
    assert over == {("a.toml", "Mod+Q"): "config.toml", ("sub/c.toml", "Mod+W"): "a.toml"}
    assert find_conflicts_in(bind_sources(cfg), over) == {}
    # a different spelling is a second bind, so a real conflict
    cfg = nested(tmp_path / "x", main='[keybinds]\n"Mod+Q" = "close"\n', a='[keybinds]\n"mod+q" = "kill"\n')
    conflicts = find_conflicts_in(bind_sources(cfg), overridden_binds(cfg))
    assert conflicts[("config.toml", "Mod+Q")] == [("a.toml", "mod+q")]


@pytest.mark.gtk
def test_option_rows_lock_only_what_an_include_decides(tmp_path):
    from umbrielmod.context import AppContext
    from umbrielmod.schema import Schema
    from umbrielmod.widgets import OptionBinding

    ctx = AppContext(None, Schema({"options": [{"path": "layout.gap", "type": "int"}]}), None)
    opt = ctx.schema.options["layout.gap"]
    # main file and include both set it: the main file wins, the row stays editable
    ctx.cfg = nested(tmp_path, main="[layout]\ngap = 3\n", a="[layout]\ngap = 7\n")
    b = OptionBinding(ctx, opt, ("layout", "gap"))
    assert b.foreign is None and b.shadowed is None and b.value() == 3
    # only includes set it: locked, showing the include that wins (a.toml over its own c.toml)
    ctx.cfg = nested(tmp_path / "x", a="[layout]\ngap = 7\n", c="[layout]\ngap = 8\n")
    b = OptionBinding(ctx, opt, ("layout", "gap"))
    assert b.foreign.path.name == "a.toml" and b.value() == 7
    # a row editing c.toml shows that a.toml overrides it
    c = next(f for f in ctx.cfg.files if f.path.name == "c.toml")
    b = OptionBinding(ctx, opt, ("layout", "gap"), c)
    assert b.foreign is None and b.shadowed.path.name == "a.toml" and b.value() == 8


# --------------------------------------------------------------------------- the real binary

needs_umbriel = pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")

BAD = '"not a boolean"'
# which of the files that set the value wins, by the documented rule
WINNER = {("a", "config"): "config", ("a", "c"): "a", ("a", "b"): "b", ("a", "b", "config"): "config"}


def _accepts(main: Path) -> bool:
    """Whether Umbriel accepts the configuration (each case below puts a wrongly
    typed general.xwayland or rule into exactly one file, so it is rejected only
    when that file's value is the one that applies)."""
    proc = subprocess.run(["umbriel", "config", "validate", "--json", "-c", str(main)], cwd=main.parent,
                          capture_output=True, text=True, timeout=30)
    return proc.returncode == 0


@needs_umbriel
@pytest.mark.parametrize("case", [
    # (file with the bad value, files with a good one)
    ("a", ["config"]),      # the main file overrides an include
    ("c", ["a"]),           # an including file overrides its include
    ("a", ["b"]),           # a later include overrides an earlier one
    ("config", ["a", "b"]),  # the main file's own bad value applies
    ("a", ["c"]),           # ...as does an include's over what it includes
    ("b", ["a"]),
])
def test_umbriel_agrees_on_who_wins(tmp_path, case):
    bad, good = case
    texts = {name: f"[general]\nxwayland = {BAD if name == bad else 'true'}\n" for name in [bad, *good]}
    cfg = nested(tmp_path, main=texts.get("config", ""), a=texts.get("a", ""), b=texts.get("b", ""),
                 c=texts.get("c", ""))
    predicted_ok = cfg.effective(("general", "xwayland")) is True
    assert predicted_ok == (bad not in WINNER[tuple(sorted([bad, *good]))])
    assert _accepts(cfg.main.path) == predicted_ok


@needs_umbriel
def test_umbriel_agrees_on_rule_lists(tmp_path):
    bad_rule = '[[window_rule]]\nmatch.app_id = "x"\nopacity = "no"\n'
    # an include's rule is collected: its error stays although the main file has rules too
    cfg = nested(tmp_path, main=RULE.format("main"), a=bad_rule)
    assert len(cfg.collected(("window_rule",))) == 2
    assert not _accepts(cfg.main.path)
    # an empty list in the main file drops it
    cfg = nested(tmp_path / "x", main="window_rule = []\n", a=bad_rule)
    assert cfg.collected(("window_rule",)) == []
    assert _accepts(cfg.main.path)
    # ...and so does one in a later include, while the main file's rules stay
    cfg = nested(tmp_path / "y", main=RULE.format("main"), a=bad_rule, b="window_rule = []\n")
    assert [f.path.name for f, _i in cfg.collected(("window_rule",))] == ["config.toml"]
    assert _accepts(cfg.main.path)
