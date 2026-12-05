"""The global search (index, ranking) and the "Changed only" filter; no GTK needed."""

from __future__ import annotations

from pathlib import Path

from umbrielmod import search
from umbrielmod.config import Config
from umbrielmod.docs import Docs
from umbrielmod.schema import Schema, humanize

SCHEMA = Schema({"options": [
    {"path": "layout", "type": "table"},
    {"path": "layout.gap", "type": "int", "default": 4},
    {"path": "layout.gaps_out", "type": "int", "default": 8},
    {"path": "layout.tab_bar", "type": "table"},
    {"path": "layout.tab_bar.height", "type": "int", "default": 20},
    {"path": "appearance", "type": "table"},
    {"path": "appearance.border_width", "type": "int", "default": 2},
    {"path": "input", "type": "table"},
    {"path": "input.touchpad", "type": "table"},
    {"path": "input.touchpad.tap", "type": "bool", "default": True},
    {"path": "window_rule", "type": "array_of_tables"},
    {"path": "window_rule[].opacity", "type": "float"},
    {"path": "window_rule[].gap", "type": "int"},
    {"path": "animation", "type": "table"},
    {"path": "animation.beziers", "type": "map"},
    {"path": "animation.beziers.<name>", "type": "string"},
    {"path": "output", "type": "map"},
    {"path": "output.<name>.scale", "type": "float"},
]})
DOCS = Docs({"options": {"layout.gap": {"desc": "Space between tiled windows, in pixels."},
                         "input.touchpad.tap": {"desc": "Tap to click."}}})
PAGES = {"layout": "Layout", "appearance": "Appearance", "input": "Input", "window_rule": "Window rules",
         "animation": "Animations", "outputs": "Outputs"}
INFO = search.PageInfo(
    page_for_section=lambda s: "outputs" if s == "output" else s,
    page_title=lambda pid: PAGES.get(pid, pid),
    group_title=lambda path: {"window_rule": "Window rules", "layout": "Layout"}.get(path, humanize(path.split(".")[-1])),
    pages=list(PAGES))
INDEX = search.option_entries(SCHEMA, DOCS, INFO, humanize) + search.page_entries(INFO)


def keys(query: str) -> list[str]:
    return [e.key for e in search.search(INDEX, query)]


def entry(key: str) -> search.Entry:
    return next(e for e in INDEX if e.key == key)


# --------------------------------------------------------------------------- index


def test_index_has_every_option_where_its_page_shows_it():
    gap = entry("layout.gap")
    assert (gap.kind, gap.title, gap.page, gap.section, gap.path) == ("option", "Gap", "layout", "Layout",
                                                                     ("layout", "gap"))
    assert gap.where == "Layout"  # the section only when it says more than the page
    tap = entry("input.touchpad.tap")
    assert tap.where == "Input › Touchpad" and tap.description == "Tap to click."
    # an option of a list entry goes to the list, not to a row of its own
    opacity = entry("window_rule[].opacity")
    assert opacity.path == () and opacity.group == "window_rule" and opacity.page == "window_rule"
    assert entry("output.<name>.scale").page == "outputs"
    # lists and maps can be found themselves; plain tables cannot
    assert entry("animation.beziers").kind == "collection" and entry("animation.beziers").group == "animation.beziers"
    assert not [e for e in INDEX if e.kind != "page" and e.key in ("layout", "layout.tab_bar", "animation.beziers.<name>")]
    assert entry("animation").kind == "page"
    # a list that is a page of its own is found as that page, not twice
    assert [(e.kind, e.key) for e in INDEX if e.key == "window_rule"] == [("page", "window_rule")]


def test_keybinds_and_rules_are_found_with_their_file(tmp_path: Path):
    (tmp_path / "extra.toml").write_text('[keybinds]\n"Mod+W" = "close"\n\n[[window_rule]]\nmatch.app_id = "foot"\n')
    cfg = Config(_write(tmp_path / "config.toml", '[keybinds]\n"Mod+Return" = { action = "spawn kitty" }\n\n'
                        '[[window_rule]]\nmatch.app_id = "kitty"\n\n[include]\nfiles = ["extra.toml"]\n'))
    binds = search.keybind_entries(cfg, "Keybinds", lambda action: "Run" if action.startswith("spawn") else "")
    assert [(e.key, e.title, e.section, e.extra) for e in binds] == [
        ("Mod+Return", "Run", "", "spawn kitty"), ("Mod+W", "close", "extra.toml", "close")]
    rules = search.rule_entries(cfg, "window_rule", "window_rule", "Window rules",
                                lambda _s, e: (e["match"]["app_id"], ""))
    # in the order Umbriel applies them: the include's first
    assert [(e.title, e.section, e.path) for e in rules] == [("foot", "extra.toml", ("window_rule", 0)),
                                                             ("kitty", "", ("window_rule", 0))]
    assert rules[0].file == str((tmp_path / "extra.toml").resolve())
    assert [e.title for e in search.search(binds + rules, "foot")] == ["foot"]
    assert [e.key for e in search.search(binds + rules, "kitty")] == ["window_rule", "Mod+Return"]


def _write(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


# --------------------------------------------------------------------------- ranking


def test_exact_key_then_prefix_then_title_then_description():
    assert search.rank(entry("layout.gap"), "layout.gap") == search.EXACT
    assert search.rank(entry("layout.gaps_out"), "layout.gap") == search.PREFIX
    assert search.rank(entry("layout.gap"), "Gap") == search.PREFIX  # a whole segment of the key
    assert search.rank(entry("appearance.border_width"), "border w") == search.PREFIX  # border_w…
    assert search.rank(entry("appearance.border_width"), "width border") == search.TITLE
    assert search.rank(entry("layout.gap"), "tiled windows") == search.DESCRIPTION
    assert search.rank(entry("layout.gap"), "touchpad") is None
    assert keys("layout.gap") == ["layout.gap", "layout.gaps_out"]
    # the whole segment before a segment that only starts with it; options before pages and lists
    assert keys("gap")[:3] == ["layout.gap", "window_rule[].gap", "layout.gaps_out"]


def test_keys_as_people_type_them():
    assert search.rank(entry("window_rule[].opacity"), "window_rule.opacity") == search.EXACT
    assert search.rank(entry("output.<name>.scale"), "output.scale") == search.EXACT
    assert search.rank(entry("layout.tab_bar.height"), "tab bar") == search.PREFIX
    assert keys("touchpad")[0] == "input.touchpad.tap"


def test_matching_ignores_case_accents_and_word_order():
    assert search.matches("UBERSICHT", "Übersicht der Arbeitsflächen")
    assert search.matches("windows tiled", "Space between tiled windows")
    assert not search.matches("tiled floating", "Space between tiled windows")
    assert search.matches("", "anything")


def test_an_empty_search_finds_nothing():
    assert search.search(INDEX, "") == []
    assert search.search(INDEX, "   ") == []
    assert keys("no such thing") == []


def test_the_result_list_is_limited():
    many = [search.Entry("option", f"a.k{i}", f"K{i}", "p", "P") for i in range(100)]
    assert len(search.search(many, "a.k")) == 60
    assert len(search.search(many, "a.k", limit=5)) == 5


# --------------------------------------------------------------------------- "Changed only"


def test_changed_means_set_unsaved_or_overridden(tmp_path: Path):
    (tmp_path / "extra.toml").write_text("[input.touchpad]\ntap = false\n")
    cfg = Config(_write(tmp_path / "config.toml", '[layout]\ngap = 4\n\n[include]\nfiles = ["extra.toml"]\n'))
    changes = search.Changes(cfg)
    assert changes.why(("layout", "gap")) == "set"  # set, even to the default
    assert changes.why(("input", "touchpad", "tap")) == "set"  # in an include
    assert changes.why(("layout", "gaps_out")) is None
    # an unsaved value, and a key removed but not saved yet
    cfg.main.set(("layout", "gaps_out"), 3)
    cfg.main.delete(("layout", "gap"))
    changes = search.Changes(cfg)
    assert changes.why(("layout", "gaps_out")) == "unsaved"
    assert changes.why(("layout", "gap")) == "unsaved"
    # a runtime override, also of a list covering its entries
    changes = search.Changes(cfg, {("appearance", "border_width"): 3, ("window_rule",): []})
    assert changes.why(("appearance", "border_width")) == "override"
    assert changes.changed(("window_rule", 0, "opacity"))
    assert changes.count([("layout", "gap"), ("layout", "gaps_out"), ("appearance", "border_width"),
                          ("layout", "tab_bar", "height")]) == 3


def test_page_paths_count_options_and_whole_lists():
    assert search.page_paths(SCHEMA, ["layout"]) == [("layout", "gap"), ("layout", "gaps_out"),
                                                     ("layout", "tab_bar", "height")]
    assert search.page_paths(SCHEMA, ["window_rule"]) == [("window_rule",)]
    assert ("animation", "beziers") in search.page_paths(SCHEMA, ["animation"])


def test_changes_with_a_file_that_does_not_parse(tmp_path: Path):
    cfg = Config(_write(tmp_path / "config.toml", "[layout\ngap = 4\n"))
    assert search.Changes(cfg).why(("layout", "gap")) is None
