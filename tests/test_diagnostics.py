"""Diagnostics of `umbriel config validate` placed at their option and line (5a).

The fixtures in tests/fixtures/diagnostics are real: the TOML files and what
`umbriel 0.1.0` printed for them (`validate --json`, the text output, and a
parse error), run with relative paths from that directory.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from umbrielmod import diagnostics as dg
from umbrielmod import umbriel
from umbrielmod.config import Config
from umbrielmod.schema import Schema

FIX = Path(__file__).parent / "fixtures" / "diagnostics"

SCHEMA = Schema({"version": "test", "options": [
    {"path": "general", "type": "table"},
    {"path": "general.autostart", "type": "string_array", "default": []},
    {"path": "general.mod_key", "type": "enum", "default": "Super", "values": ["Super", "Alt"]},
    {"path": "output", "type": "map"},
    {"path": "output.<name>", "type": "table"},
    {"path": "output.<name>.mode", "type": "string", "format": "output_mode"},
    {"path": "output.<name>.scale", "type": "float", "min": 0.25, "max": 4.0},
    {"path": "output.<name>.transform", "type": "enum", "values": ["normal", "90"]},
    {"path": "input", "type": "table"},
    {"path": "input.keyboard", "type": "table"},
    {"path": "input.keyboard.repeat_rate", "type": "int", "min": 0, "max": 1000, "default": 25},
    {"path": "animation", "type": "table"},
    {"path": "animation.beziers", "type": "map"},
    {"path": "animation.beziers.<name>", "type": "float_array", "format": "bezier"},
    {"path": "keybinds", "type": "map"},
    {"path": "keybinds.<name>", "type": "string_or_table", "format": "action"},
    {"path": "window_rule", "type": "array_of_tables"},
    {"path": "window_rule[].opacity", "type": "float", "min": 0.0, "max": 1.0},
    {"path": "window_rule[].match", "type": "table"},
    {"path": "window_rule[].match.app_id", "type": "string_or_string_array", "format": "regex"},
    {"path": "include", "type": "table"},
    {"path": "include.files", "type": "string_array", "format": "path"},
    {"path": "layout", "type": "table"},
    {"path": "layout.gap", "type": "int", "min": 0, "max": 500, "default": 8},
]})


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _located(fixture: str = "validate.json") -> list[dg.Located]:
    validation = umbriel.parse_validate_json(_read(fixture))
    return dg.locate(validation, read_text=lambda f: (FIX / f).read_text(encoding="utf-8"), schema=SCHEMA)


# --------------------------------------------------------------------------- keys by line


def test_key_lines_tables_keys_and_arrays_of_tables():
    lines = dict(dg.key_lines(_read("config.toml")))
    assert lines[2] == ("general",)
    assert lines[3] == ("general", "foo_unknown")
    assert lines[4] == ("general", "quoted.key")  # a quoted key with a dot stays one key
    assert lines[7] == ("output", "HDMI-A-1", "mode")
    assert lines[17] == ("animation", "beziers", "wobbly")
    assert lines[20] == ("keybinds", "Super+Q")
    assert lines[22] == ("window_rule", 0)
    assert lines[24] == ("window_rule", 0, "opacity")
    assert lines[27] == ("window_rule", 1, "match")
    assert lines[28] == ("window_rule", 1, "bogus")
    assert lines[31] == ("include", "files")
    assert 1 not in lines  # comment


def test_key_lines_subtables_of_entries_multiline_values_and_broken_text():
    text = ('[[rule]]\na = 1\n[rule.sub]\nb = """\nc = 1\n"""\n[[rule]]\n[rule.sub]\nd = [\n  "x = 1",\n]\n'
            "e = = 2\n[broken\nf . g = 3\n")
    lines = dict(dg.key_lines(text))
    assert lines[3] == ("rule", 0, "sub")
    assert lines[4] == ("rule", 0, "sub", "b")
    assert 5 not in lines  # inside the multi-line string
    assert lines[8] == ("rule", 1, "sub")
    assert lines[9] == ("rule", 1, "sub", "d")
    assert 10 not in lines  # an array element, not a key
    assert lines[12] == ("rule", 1, "sub", "e")  # broken value, key still known
    assert 13 not in lines
    assert lines[14] == ("rule", 1, "sub", "f", "g")
    assert dg.path_at(text, 10) == ("rule", 1, "sub", "d")  # continuation line → its key
    assert dg.path_at("", 3) is None


def test_message_paths():
    sections = SCHEMA.sections() + ["keybinds"]
    assert dg.message_path("unknown key general.foo_unknown", sections) == ("general", "foo_unknown")
    assert dg.message_path('ignoring output.HDMI-A-1.mode (expected "WIDTHxHEIGHT")', sections) == \
        ("output", "HDMI-A-1", "mode")
    assert dg.message_path("window_rule[1].opacity = 7 out of range, clamped to 1", sections) == \
        ("window_rule", 1, "opacity")
    assert dg.message_path("invalid regex in window_rule[2].match.app_id: Unexpected", sections) == \
        ("window_rule", 2, "match", "app_id")
    assert dg.message_path("ignoring keybind 'Super+Q' (unknown action 'x')", sections) == ("keybinds", "Super+Q")
    assert dg.message_path("ignoring general (expected table)", sections) == ("general",)
    assert dg.message_path("invalid bezier curve 'wobbly'", sections) is None
    # a section word alone counts: the include table, not the file name
    assert dg.message_path("include not found: missing.toml (from config.toml)", sections) == ("include",)
    assert dg.parse_path("a[0][2].b") == ("a", 0, 2, "b")
    assert dg.render_path(("window_rule", 3, "match", "app_id")) == "window_rule[3].match.app_id"


# --------------------------------------------------------------------------- locating real output


def test_locate_real_json_output():
    found = {(it.diag.file, it.diag.line): it for it in _located()}
    assert len(found) == 14

    def at(file, line):
        return found[(file, line)]

    mode = at("config.toml", 7)
    assert mode.path == ("output", "HDMI-A-1", "mode") and mode.schema_path == "output.<name>.mode"
    assert mode.section == "output" and not mode.is_error
    assert at("config.toml", 14).schema_path == "input.keyboard.repeat_rate"
    # unknown keys: a path, but no schema option
    assert at("config.toml", 3).path == ("general", "foo_unknown") and at("config.toml", 3).schema_path is None
    assert at("config.toml", 4).path == ("general", "quoted.key")
    # no key in the message: the line tells
    assert at("config.toml", 17).path == ("animation", "beziers", "wobbly")
    assert at("config.toml", 17).schema_path == "animation.beziers.<name>"
    assert at("config.toml", 31).path == ("include", "files")
    assert at("config.toml", 20).path == ("keybinds", "Super+Q")
    # Umbriel counts window_rule entries of all files (includes first): the file's own index wins
    assert at("config.toml", 24).path == ("window_rule", 0, "opacity")
    assert at("config.toml", 24).schema_path == "window_rule[].opacity"
    assert at("extra.toml", 3).path == ("window_rule", 0, "opacity")
    # the key inside the inline table comes from the message
    assert at("config.toml", 27).path == ("window_rule", 1, "match", "app_id")
    assert at("config.toml", 27).schema_path == "window_rule[].match.app_id"
    assert at("config.toml", 28).path == ("window_rule", 1, "bogus") and at("config.toml", 28).schema_path is None
    assert at("extra.toml", 6).path == ("layout", "nonsense")


def test_text_output_places_the_same():
    """Versions without --json: the text output gives the same places."""
    text = umbriel.parse_validate_text(_read("validate.txt"), 1)
    from_text = dg.locate(text, read_text=lambda f: (FIX / f).read_text(encoding="utf-8"), schema=SCHEMA)
    assert [(it.path, it.diag.line) for it in from_text] == [(it.path, it.diag.line) for it in _located()]


def test_parse_error_keeps_line_and_column():
    (it,) = _located("validate-broken.json")
    assert it.is_error and (it.diag.line, it.diag.column) == (3, 11)
    assert it.path == ("general", "mod_key") and it.schema_path == "general.mod_key"


def test_without_location_or_text_the_message_decides():
    diags = [umbriel.Diagnostic("warning", "ignoring output.DP-1.mode (expected x)"),
             umbriel.Diagnostic("error", "No such file or directory: 'umbriel'"),
             umbriel.Diagnostic("warning", "unknown key layout.nonsense", "gone.toml", 6, 12)]
    located = dg.locate(diags, read_text=lambda f: None, schema=SCHEMA)
    assert located[0].path == ("output", "DP-1", "mode") and located[0].schema_path == "output.<name>.mode"
    assert located[1].path is None and located[1].section is None
    assert located[2].path == ("layout", "nonsense")
    # without a schema every dotted word may be a key, single words are not
    plain = dg.locate(diags)
    assert plain[0].path == ("output", "DP-1", "mode") and plain[0].schema_path is None
    assert plain[1].path is None


def test_reading_errors_do_not_break_locating():
    def boom(_file):
        raise OSError("gone")

    (it,) = dg.locate([umbriel.Diagnostic("warning", "unknown key layout.x", "a.toml", 1, 1)], read_text=boom,
                      schema=SCHEMA)
    assert it.path == ("layout", "x")


# --------------------------------------------------------------------------- lookups


def test_lookups_for_rows_pages_and_files():
    items = dg.Diagnostics(_located(), main="config.toml")
    assert len(items) == 14 and items
    assert [it.diag.line for it in items.for_option(("output", "HDMI-A-1", "mode"))] == [7]
    # keys without index match in every file, indices only in their own file
    assert [it.diag.line for it in items.for_option(("layout", "nonsense"), "config.toml")] == [6]
    assert [it.diag.file for it in items.for_option(("window_rule", 0, "opacity"), "config.toml")] == ["config.toml"]
    assert [it.diag.file for it in items.for_option(("window_rule", 0, "opacity"), "extra.toml")] == ["extra.toml"]
    assert len(items.for_option(("window_rule", 0, "opacity"))) == 2
    assert [it.diag.line for it in items.under(("window_rule", 1), "config.toml")] == [27, 28]
    assert [it.diag.line for it in items.under(("output",))] == [7, 8, 11]
    assert len(items.for_sections(["general", "include"])) == 3
    assert [it.diag.line for it in items.for_file("extra.toml")] == [3, 6]
    assert items.is_main("config.toml") and not items.is_main("extra.toml")
    assert dg.count_label(items.for_sections(["output"])) == (3, "warning")
    assert dg.count_label(_located("validate-broken.json")) == (1, "error")
    assert items == dg.Diagnostics(_located()) and items != dg.Diagnostics()
    assert dg.short_location(umbriel.Diagnostic("warning", "x", "/c/umbriel/a.toml", 3, 4), "/c/umbriel") == "a.toml:3"
    assert dg.short_location(umbriel.Diagnostic("warning", "x")) == ""


# --------------------------------------------------------------------------- the real binary


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")
def test_fixture_matches_installed_umbriel(tmp_path):
    """The recorded output still matches what the installed Umbriel says."""
    proc = subprocess.run(["umbriel", "config", "validate", "--json", "-c", "config.toml"], cwd=FIX,
                          capture_output=True, text=True, timeout=30)
    live = json.loads(proc.stdout)
    recorded = json.loads(_read("validate.json"))
    assert [(d["file"], d["line"], d["severity"]) for d in live["diagnostics"]] == \
        [(d["file"], d["line"], d["severity"]) for d in recorded["diagnostics"]]


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")
def test_config_check_paths_are_real_and_locatable(tmp_path):
    """Config.check validates a scratch copy; located paths refer to the real files."""
    root = tmp_path / "umbriel"
    root.mkdir()
    for name in ("config.toml", "extra.toml"):
        shutil.copy(FIX / name, root / name)
    cfg = Config(root / "config.toml")
    cfg.main.set(("layout", "gap"), 4)  # an unsaved edit shifts no reported line before it
    result = cfg.check()
    located = dg.locate(result, read_text=lambda f: Path(f).read_text(encoding="utf-8"), schema=SCHEMA)
    files = {Path(it.file).name for it in located}
    assert files == {"config.toml", "extra.toml"}
    assert all(Path(it.file).parent == root for it in located)
    assert any(it.path == ("window_rule", 0, "opacity") and it.file.endswith("extra.toml") for it in located)



def test_config_check_with_overrides_reads_no_toml_document(tmp_path, monkeypatch):
    """LiveCheck runs Config.check in a thread while the main loop edits: with
    the overrides taken on the main thread it must not touch a TOML document
    (``doc``, ``as_string()``), also not for includes outside the config dir."""
    from umbrielmod.config import TomlFile

    root, other = tmp_path / "umbriel", tmp_path / "noctalia"
    root.mkdir()
    other.mkdir()
    (root / "config.toml").write_text(
        'include.files = ["extra.toml", "../noctalia/colors.toml"]\n[layout]\ngap = 2\n', encoding="utf-8")
    (root / "extra.toml").write_text("[general]\nmod_key = \"Super\"\n", encoding="utf-8")
    (other / "colors.toml").write_text("[colors]\nfocused = \"#ffffff\"\n", encoding="utf-8")
    cfg = Config(root / "config.toml")
    cfg.main.set(("layout", "gap"), 4)
    cfg.files[2].set(("colors", "focused"), "#000000")
    overrides = {f.real_path: f.as_string() for f in cfg.dirty_files()}  # what LiveCheck takes on the main loop

    def touched(*_a, **_k):
        raise AssertionError("Config.check read a TOML document")

    monkeypatch.setattr(TomlFile, "doc", property(touched), raising=False)  # wins over the instance attribute
    monkeypatch.setattr(TomlFile, "as_string", touched)
    seen = {}

    def check(path):
        main = Path(path)
        seen["main"] = main.read_text(encoding="utf-8")
        outside = next(p for p in main.parent.parent.rglob("colors.toml"))
        seen["outside"] = outside.read_text(encoding="utf-8")
        seen["include"] = main.read_text(encoding="utf-8").split("\n")[0]
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", check)
    assert cfg.check(overrides).ok
    assert "gap = 4" in seen["main"]
    assert "#000000" in seen["outside"]  # the edited outside file, pinned to its scratch copy
    assert str(other) not in seen["include"]


def test_includes_are_assigned_in_one_step(tmp_path, monkeypatch):
    """A validation in a thread never sees a half-built list of files."""
    root = tmp_path / "umbriel"
    root.mkdir()
    (root / "config.toml").write_text('include.files = ["a.toml", "b.toml"]\n', encoding="utf-8")
    (root / "a.toml").write_text("", encoding="utf-8")
    (root / "b.toml").write_text("", encoding="utf-8")
    cfg = Config(root / "config.toml")
    before = cfg.files
    walk, during = Config._walk, []

    def watched(self, *a, **k):
        during.append(self.files)
        return walk(self, *a, **k)

    monkeypatch.setattr(Config, "_walk", watched)
    cfg.resolve_includes()
    assert all(files is before and len(files) == 3 for files in during)
    assert cfg.files is not before and [f.path.name for f in cfg.files] == ["config.toml", "a.toml", "b.toml"]

@pytest.mark.gtk
def test_sections_map_to_their_page():
    from umbrielmod.window import page_for_section

    assert page_for_section("general") == "general"
    assert page_for_section("include") == "general"
    assert page_for_section("colors") == "appearance"
    assert page_for_section("output") == "outputs"
    assert page_for_section("keybinds") == "keybinds"
    assert page_for_section("window_rule") == "window_rule"
    assert page_for_section("effects") == "shaders"
    assert page_for_section("layer_rule") == "layer_rule"
    assert page_for_section("global_shortcuts") == "global_shortcuts"
    # every page with its own editor is known here, so its findings do not end up in the raw editor
    from umbrielmod.window import FACTORY_SECTIONS, PAGES
    factories = {spec for _p, _t, _i, spec, _d in PAGES if isinstance(spec, str)} - {"raw", "backups", "testdrive", "permissions"}
    assert factories == set(FACTORY_SECTIONS)
    assert page_for_section(None) == "raw" and page_for_section("no_such_section") == "raw"


@pytest.mark.gtk
def test_only_sections_without_a_page_go_to_general():
    """Each section has one page; the General page only takes sections no page lists
    (it used to take nearly all, so their options and findings showed twice)."""
    from umbrielmod.window import unassigned_sections

    sections = ["general", "layout", "input", "output", "keybinds", "window_rule", "layer_rule", "global_shortcuts",
                "something_new"]
    # [global_shortcuts] has its own page since Umbriel 1.0
    assert unassigned_sections(sections) == ["something_new"]


# --------------------------------------------------------------------------- findings with and without a row

ROWLESS = """\
[general]
autostart = ["kitty"]
bogus = 1

[output.HDMI-A-1]
scale = 1.5
render_scale = 2

[[window_rule]]
opacity = 7
supersample = 2
[window_rule.match]
app_id = "^foot$"

[[layer_rule]]
supersample = true
"""


def _rowless(text: str = ROWLESS, file: str = "/c/config.toml") -> list[dg.Located]:
    diags = [umbriel.Diagnostic("warning", message, file, line, 1) for message, line in (
        ("unknown key general.bogus", 3),
        ("unknown key output.HDMI-A-1.render_scale", 7),
        ("window_rule[0].opacity = 7 out of range, clamped to 1", 10),
        ("unknown key window_rule[0].supersample", 11),
        ("unknown key layer_rule[0].supersample", 16),
    )]
    return dg.locate(diags, read_text=lambda f: text, schema=SCHEMA)


def test_split_by_row_keeps_every_finding_and_only_exact_rows_count():
    items = _rowless()
    by_path = {dg.render_path(it.path): it for it in items}
    assert set(by_path) == {"general.bogus", "output.HDMI-A-1.render_scale", "window_rule[0].opacity",
                            "window_rule[0].supersample", "layer_rule[0].supersample"}
    # what the pages show: option rows of known keys, and the rule entries (collapsed, with a marker)
    rows = [dg.RowKey(("general", "autostart"), "/c/config.toml"),
            dg.RowKey(("output", "HDMI-A-1", "scale"), "/c/config.toml"),
            dg.RowKey(("window_rule", 0), "/c/config.toml"),
            dg.RowKey(("window_rule", 0, "opacity"), "/c/config.toml"),
            dg.RowKey(("window_rule", 0, "match", "app_id"), "/c/config.toml"),
            dg.RowKey(("layer_rule", 0), "/c/config.toml")]
    shown, unrowed = dg.split_by_row(items, rows)
    # the badge counts all of them; each is either at its row or listed on its own
    assert len(shown) + len(unrowed) == len(items) and set(shown).isdisjoint(unrowed)
    assert [dg.render_path(it.path) for it in shown] == ["window_rule[0].opacity"]
    # a rule entry around a key is no row of that key: its finding is listed (and the entry marked)
    assert {dg.render_path(it.path) for it in unrowed} == {
        "general.bogus", "output.HDMI-A-1.render_scale", "window_rule[0].supersample", "layer_rule[0].supersample"}
    # the entry itself is a row: a finding about the whole rule is shown there
    whole = dg.Located(umbriel.Diagnostic("warning", "window_rule[0] matches nothing"), ("window_rule", 0))
    assert dg.has_row(whole, rows)


def test_split_by_row_per_file_for_entries_of_arrays_of_tables():
    item = dg.Located(umbriel.Diagnostic("warning", "x", "/c/extra.toml", 2, 1), ("window_rule", 0, "opacity"))
    assert not dg.has_row(item, [dg.RowKey(("window_rule", 0, "opacity"), "/c/config.toml")])
    assert dg.has_row(item, [dg.RowKey(("window_rule", 0, "opacity"), "/c/extra.toml")])
    # other keys merge across files: any row of the key shows it
    plain = dg.Located(umbriel.Diagnostic("warning", "x", "/c/extra.toml", 2, 1), ("layout", "gap"))
    assert dg.has_row(plain, [dg.RowKey(("layout", "gap"), "/c/config.toml")])
    # without a path no row can show it
    assert dg.split_by_row([dg.Located(umbriel.Diagnostic("error", "broken"))], []) == (
        [], [dg.Located(umbriel.Diagnostic("error", "broken"))])


def test_removable_only_for_plain_unknown_keys_of_their_file():
    items = {dg.render_path(it.path): it for it in _rowless()}
    assert dg.removable(items["general.bogus"], ROWLESS)
    assert dg.removable(items["output.HDMI-A-1.render_scale"], ROWLESS)
    assert dg.removable(items["window_rule[0].supersample"], ROWLESS)
    assert dg.removable(items["layer_rule[0].supersample"], ROWLESS)
    # a known key out of range: the row has a reset; nothing to remove here
    assert not dg.removable(items["window_rule[0].opacity"], ROWLESS)
    # gone from the text (removed already, or edited since)
    assert not dg.removable(items["general.bogus"], ROWLESS.replace("bogus = 1\n", ""))


def test_removable_refuses_tables_dotted_and_inline_keys_and_unlocated_findings():
    def item(message: str, path: tuple, line: int | None = 1, file: str | None = "/c/config.toml"):
        return dg.Located(umbriel.Diagnostic("warning", message, file, line, 1), path)

    table = "[general]\nautostart = []\n\n[fancy]\nx = 1\n"
    assert not dg.removable(item("unknown key fancy", ("fancy",), 4), table)  # everything below would go
    dotted = "[general]\nfancy.x = 1\n"
    assert not dg.removable(item("unknown key general.fancy.x", ("general", "fancy", "x"), 2), dotted)
    inline = "[general]\nfancy = { x = 1 }\n"
    assert not dg.removable(item("unknown key general.fancy.x", ("general", "fancy", "x"), 2), inline)
    assert dg.removable(item("unknown key general.fancy", ("general", "fancy"), 2), inline)
    plain = "[general]\nbogus = 1\n"
    # indices of a message without a place count all files together: not this file's
    assert not dg.removable(item("unknown key general.bogus", ("general", "bogus"), None), plain)
    assert not dg.removable(item("unknown key general.bogus", ("general", "bogus"), 2, None), plain)
    # Umbriel's own wording (`unknown key 'gap'`) counts as well; other findings do not
    assert dg.removable(item("unknown key 'bogus'", ("general", "bogus"), 2), plain)
    assert not dg.removable(item("ignoring general.bogus (expected boolean)", ("general", "bogus"), 2), plain)
