"""Regression tests for the configuration core: validation with warnings,
changes on disk, includes in the scratch copy, read-only links, inline arrays,
renaming sub-tables, keybind conflicts across files, map names, backups.

The window logic runs on small stand-ins (see tests/test_data_loss.py), so no
display is needed.
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
import tomlkit

from umbrielmod import config, umbriel
from umbrielmod.config import Config, TomlFile

try:  # GTK modules; without PyGObject the tests marked `gtk` are skipped
    from umbrielmod.pages.keybinds import bind_sources, describe_ref, find_conflicts, find_conflicts_in
    from umbrielmod.pages.outputs import connected_output_options
    from umbrielmod.pages.schema_page import MapGroup
    from umbrielmod.window import MainWindow
except (ImportError, ValueError):
    pass

from test_data_loss import fake_main_window  # noqa: E402  (the same stand-in window)

REAL_CHECK = umbriel.check  # the real one, for the tests that need it past the stand-in of ``isolated``


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x")):
        monkeypatch.setenv(var, str(tmp_path / name))
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(tmp_path / "etc"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "share"))
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def warn_on_first_line(path):
    return umbriel.Validation([umbriel.Diagnostic("warning", "unknown key bogus", path, 1, 1)])


# ------------------------------------------------------------------ B13 warnings do not block


def test_json_with_only_warnings_is_valid():
    out = ('{"diagnostics":[{"column":13,"file":"/c/config.toml","line":1,"message":"unknown key x",'
           '"severity":"warning"}],"path":"/c/config.toml","valid":false}')
    result = umbriel.parse_validate_json(out)
    assert result.ok and not result.errors
    assert result.warnings == [umbriel.Diagnostic("warning", "unknown key x", "/c/config.toml", 1, 13)]
    assert result.message("/c") == "warning: config.toml:1:13: unknown key x"
    assert result.for_file("/c/config.toml") == result.warnings


def test_json_with_errors_is_invalid():
    out = ('{"diagnostics":[{"column":null,"file":null,"line":null,"message":"boom","severity":"error"}],'
           '"path":"/c/config.toml","valid":false}')
    result = umbriel.parse_validate_json(out)
    assert not result.ok and result.errors[0].message == "boom" and result.errors[0].file is None
    assert umbriel.parse_validate_json("error: unknown option '--json' for config validate") is None


def test_versions_without_json_fall_back_to_text(monkeypatch):
    # the real validation, not monkeypatch.undo(): that would also drop conftest's own home and
    # XDG directories and the pkexec/sudo stand-ins on PATH
    monkeypatch.setattr(umbriel, "check", REAL_CHECK)
    calls = []

    def run(*args, **kw):
        calls.append(args)
        if "--json" in args:
            return subprocess.CompletedProcess(args, 1, "", "error: unknown option '--json' for config validate\n")
        return subprocess.CompletedProcess(args, 1, "", "warning: /c/config.toml:3:5: unknown key x\n"
                                                        "configuration invalid\n")

    monkeypatch.setattr(umbriel, "_run", run)
    result = umbriel.check("/c/config.toml")
    assert len(calls) == 2 and result.ok
    assert result.warnings == [umbriel.Diagnostic("warning", "unknown key x", "/c/config.toml", 3, 5)]
    assert umbriel.validate("/c/config.toml")[0]  # the preview validates with this too

    monkeypatch.setattr(umbriel, "_run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "crashed\n"))
    assert not umbriel.check("x").ok  # a failure without diagnostics is not a pass


def test_warnings_ask_before_saving_and_errors_block(tmp_path, monkeypatch):
    p = write(tmp_path / "u" / "config.toml", "[general]\n")
    monkeypatch.setattr(umbriel, "check", warn_on_first_line)
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    assert cfg.validate()[0]  # warnings alone do not make it invalid
    result = cfg.save()
    assert not result.ok and result.reason == "warnings" and p.read_text() == "[general]\n"
    assert result.validation.warnings[0].file == str(p)  # the real file, not the scratch copy
    assert "config.toml:1:1" in result.message
    assert cfg.save(accept_warnings=True).ok and "x = 1" in p.read_text()

    cfg.main.set(("general", "x"), 2)
    monkeypatch.setattr(umbriel, "check",
                        lambda path: umbriel.Validation([umbriel.Diagnostic("error", "bad", path, 2)]))
    result = cfg.save(accept_warnings=True)
    assert not result.ok and result.reason == "invalid" and "x = 1" in p.read_text()


@pytest.mark.gtk
def test_window_asks_about_warnings(tmp_path, monkeypatch):
    p = write(tmp_path / "u" / "config.toml", "[general]\n")
    monkeypatch.setattr(umbriel, "check", warn_on_first_line)
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    w = fake_main_window({}, "general", cfg)
    outcome = []
    assert not MainWindow.save(w, outcome.append)
    heading, responses, answer, details = w.asked[0]
    assert responses == ["cancel", "save"] and "config.toml:1:1: unknown key bogus" in details
    assert w.listed == [["unknown key bogus"]]  # 5a: the findings are listed with a "Show" button
    assert outcome == [] and "x = 1" not in p.read_text()
    answer("save")
    assert outcome == [True] and "x = 1" in p.read_text()

    cfg.main.set(("general", "x"), 2)
    MainWindow.save(w, outcome.append)
    w.asked[-1][2]("cancel")
    assert outcome == [True, False] and "x = 1" in p.read_text()


@pytest.mark.gtk
def test_window_shows_errors_with_file_and_line(tmp_path, monkeypatch):
    p = write(tmp_path / "u" / "config.toml", "[general]\n")
    monkeypatch.setattr(umbriel, "check",
                        lambda path: umbriel.Validation([umbriel.Diagnostic("error", "expected value", path, 4, 2)]))
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    w = fake_main_window({}, "general", cfg)
    outcome = []
    assert not MainWindow.save(w, outcome.append)
    assert w.errors == ["error: config.toml:4:2: expected value"] and outcome == [False] and not w.asked
    assert w.listed == [["expected value"]]


# ------------------------------------------------------------------ B5 changes on disk


def test_save_refuses_to_overwrite_changes_on_disk(tmp_path):
    p = write(tmp_path / "config.toml", "[general]\n")
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    p.write_text("[general]\n# edited elsewhere\n")
    result = cfg.save()
    assert not result.ok and result.reason == "conflict" and result.changed == [cfg.main]
    assert "edited elsewhere" in p.read_text()
    assert cfg.save(overwrite_external=True).ok and "x = 1" in p.read_text()


def colour_include(tmp_path) -> tuple[Path, Path, Config]:
    """A main file that includes a colour file another tool rewrites."""
    p = write(tmp_path / "config.toml", '[include]\nfiles = ["colors.toml"]\n\n[general]\n')
    colors = write(tmp_path / "colors.toml", '[colors]\nerror = "#ff0000"\n')
    return p, colors, Config(p)


def test_an_include_changed_elsewhere_is_no_conflict_when_it_is_not_written(tmp_path):
    p, colors, cfg = colour_include(tmp_path)
    cfg.main.set(("general", "x"), 1)
    colors.write_text('[colors]\nerror = "#00ff00"\n')  # new wallpaper
    assert cfg.conflicts() == []
    result = cfg.save()
    assert result.ok and result.reason == ""
    assert "x = 1" in p.read_text() and "#00ff00" in colors.read_text()
    assert cfg.file_for(colors).get(("colors", "error")) == "#00ff00"  # taken over after saving


def test_a_changed_file_that_would_be_written_is_a_conflict(tmp_path):
    p, colors, cfg = colour_include(tmp_path)
    cfg.main.set(("general", "x"), 1)
    colors.write_text('[colors]\nerror = "#00ff00"\n')
    p.write_text(p.read_text() + "# edited elsewhere\n")
    result = cfg.save()
    assert not result.ok and result.reason == "conflict" and result.changed == [cfg.main]


def test_main_file_rewritten_for_shaders_counts_as_written(tmp_path):
    p = write(tmp_path / "config.toml", "[general]\n")
    shader = write(tmp_path / "shaders" / "fx.glsl", "void main() {}\n")
    cfg = Config(p)
    cfg.set_raw(shader, "void main() { /* new */ }\n")
    p.write_text("[general]\n# edited elsewhere\n")
    result = cfg.save()
    assert not result.ok and result.reason == "conflict" and result.changed == [cfg.main]
    assert "edited elsewhere" in p.read_text()


@pytest.mark.gtk
def test_window_takes_over_changed_includes_and_keeps_the_edits(tmp_path):
    p, colors, cfg = colour_include(tmp_path)
    w = fake_main_window({}, "general", cfg)
    revealed, refreshed = [], []
    w.banner = SimpleNamespace(set_revealed=revealed.append)
    w.refresh_all = lambda: refreshed.append(True)
    cfg.main.set(("general", "x"), 1)
    colors.write_text('[colors]\nerror = "#00ff00"\n')
    MainWindow._check_external(w)
    assert revealed == [] and refreshed == [True]
    assert cfg.file_for(colors).get(("colors", "error")) == "#00ff00"
    assert cfg.main.get(("general", "x")) == 1 and cfg.main.dirty
    p.write_text(p.read_text() + "# edited elsewhere\n")  # now a file with unsaved edits changed
    MainWindow._check_external(w)
    assert revealed == [True] and cfg.main.get(("general", "x")) == 1


@pytest.mark.gtk
@pytest.mark.parametrize("response", ["overwrite", "reload", "cancel"])
def test_window_asks_about_changes_on_disk(tmp_path, response):
    p = write(tmp_path / "config.toml", "[general]\n")
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    p.write_text("[general]\n# edited elsewhere\n")
    w = fake_main_window({}, "general", cfg)
    reloaded = []
    w.reload = lambda force: (reloaded.append(force), cfg.reload())
    outcome = []
    assert not MainWindow.save(w, outcome.append)
    assert w.asked[0][1] == ["cancel", "reload", "overwrite"]
    w.asked[0][2](response)
    text = p.read_text()
    if response == "overwrite":
        assert outcome == [True] and "x = 1" in text
    else:
        assert outcome == [False] and "edited elsewhere" in text and "x = 1" not in text
        assert reloaded == ([True] if response == "reload" else [])


@pytest.mark.gtk
def test_file_events_right_after_saving_are_checked_later(tmp_path, monkeypatch):
    from gi.repository import GLib

    p = write(tmp_path / "config.toml", "[general]\n")
    cfg = Config(p)
    w = fake_main_window({}, "general", cfg)
    w._check_deferred = False
    w._deferred_check = lambda: MainWindow._deferred_check(w)
    w._check_external = lambda: MainWindow._check_external(w)
    w.refresh_all = lambda: None
    later = []
    monkeypatch.setattr(GLib, "timeout_add", lambda ms, fn: later.append((ms, fn)))
    w._ignore_monitor_until = GLib.get_monotonic_time() + 1_000_000
    p.write_text("[general]\n# by another program\n")
    MainWindow._check_external(w)
    MainWindow._check_external(w)  # a second event: still one check later
    assert len(later) == 1 and 0 < later[0][0] <= 1100
    assert cfg.main.text == "[general]\n"  # not yet
    w._ignore_monitor_until = 0
    later[0][1]()
    assert "another program" in cfg.main.text  # nothing unsaved: reloaded instead of dropped


# ------------------------------------------------------------------ B6 includes into the config dir


@pytest.mark.parametrize("style", ["absolute", "home"])
def test_absolute_include_into_the_config_dir_is_validated_with_its_edits(tmp_path, monkeypatch, style):
    monkeypatch.setenv("HOME", str(tmp_path))
    d = tmp_path / "u"
    inc = write(d / "sub" / "x.toml", '[colors]\nerror = "#000000ff"\n')
    entry = str(inc) if style == "absolute" else "~/u/sub/x.toml"
    p = write(d / "config.toml", f'[include]\nfiles = ["{entry}"]\n')
    seen = {}

    def check(path):
        root = Path(path).parent
        target = tomlkit.parse(Path(path).read_text())["include"]["files"][0]
        seen.update(root=root, target=Path(target), text=Path(target).read_text())
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", check)
    cfg = Config(p)
    cfg.file_for(inc).set(("colors", "error"), "#ff0000ff")
    assert cfg.validate()[0]
    assert seen["target"] == seen["root"] / "sub" / "x.toml"  # the scratch copy, not the old file
    assert "#ff0000ff" in seen["text"]
    assert "#000000ff" in inc.read_text()


# ------------------------------------------------------------------ B7 read-only links


def read_only_link(tmp_path) -> tuple[Path, Path]:
    """~/.config/umbriel/config.toml -> /etc/xdg/umbriel/config.toml (read-only)."""
    etc = tmp_path / "etc" / "xdg" / "umbriel"
    target = write(etc / "config.toml", "# packaged\n[general]\n")
    link = config.config_dir() / "config.toml"
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, link)
    os.chmod(target, 0o444)
    os.chmod(etc, 0o555)
    return link, target


@pytest.fixture
def ro_link(tmp_path):
    link, target = read_only_link(tmp_path)
    yield link, target
    os.chmod(target.parent, 0o755)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_link_to_a_read_only_file_can_become_an_own_copy(ro_link):
    link, target = ro_link
    cfg = Config(link)
    cfg.checkpoint(cfg.main)  # an undo step recorded under the link's old target
    cfg.main.set(("general", "x"), 1)
    result = cfg.save()
    assert not result.ok and result.reason == "blocked" and result.own_copy == [cfg.main]
    cfg.make_own_copy(cfg.main)
    assert not link.is_symlink() and link.read_text() == "# packaged\n[general]\n"
    assert os.access(link, os.W_OK)
    assert any(orig == link for _when, _f, orig in config.list_backups())  # backed up first
    assert cfg.save().ok
    assert "x = 1" in link.read_text() and "# packaged" in link.read_text()
    assert target.read_text() == "# packaged\n[general]\n"  # the target is never touched
    assert cfg.undo() and cfg.main.get(("general", "x")) is None  # undo still knows the file


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_read_only_link_as_include(ro_link, tmp_path):
    link, target = ro_link
    main = write(config.config_dir() / "main.toml", '[include]\nfiles = ["config.toml"]\n')
    cfg = Config(main)
    inc = cfg.file_for(link)
    inc.set(("general", "y"), 2)
    result = cfg.save()
    assert result.reason == "blocked" and result.own_copy == [inc]
    cfg.make_own_copy(inc)
    assert cfg.save().ok and "y = 2" in link.read_text() and "y = 2" not in target.read_text()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_read_only_file_without_link_is_only_reported(tmp_path):
    d = tmp_path / "ro"
    p = write(d / "config.toml", "[general]\n")
    os.chmod(d, 0o555)
    try:
        cfg = Config(p)
        cfg.main.set(("general", "x"), 1)
        result = cfg.save()
        assert result.reason == "blocked" and result.own_copy == [] and str(p) in result.message
    finally:
        os.chmod(d, 0o755)


@pytest.mark.gtk
@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_window_offers_an_own_copy(ro_link):
    link, target = ro_link
    cfg = Config(link)
    cfg.main.set(("general", "x"), 1)
    w = fake_main_window({}, "general", cfg)
    outcome = []
    assert not MainWindow.save(w, outcome.append)
    heading, responses, answer, details = w.asked[0]
    assert responses == ["cancel", "copy"] and str(target) in details
    answer("copy")
    assert outcome == [True] and "x = 1" in link.read_text() and not link.is_symlink()
    assert "x = 1" not in target.read_text()


# ------------------------------------------------------------------ B12 output mode row


@pytest.mark.gtk
def test_only_the_output_mode_gets_its_own_row():
    leaves = [SimpleNamespace(path=p) for p in
              ("output.<name>.mode", "output.<name>.layout.mode", "output.<name>.scale")]
    assert [o.path for o in connected_output_options(leaves)] == ["output.<name>.layout.mode", "output.<name>.scale"]


# ------------------------------------------------------------------ B15 inline arrays


INLINE = '''window_rule = [
  { match = { app_id = "a" }, opacity = 0.9 },  # first
  { match = { app_id = "b" }, opacity = 0.8 },
]
other = 1
'''


def inline_file(tmp_path) -> TomlFile:
    return TomlFile(write(tmp_path / "rules.toml", INLINE))


def apps(tf: TomlFile) -> list:
    return [r["match"]["app_id"] for r in tomlkit.parse(tf.as_string())["window_rule"]]


def test_inline_array_delete(tmp_path):
    tf = inline_file(tmp_path)
    tf.delete(("window_rule", 0))
    assert apps(tf) == ["b"] and "other = 1" in tf.as_string()


def test_inline_array_move(tmp_path):
    tf = inline_file(tmp_path)
    tf.move_table(("window_rule",), 1, 0)
    assert apps(tf) == ["b", "a"] and "# first" in tf.as_string()
    tf.move_table(("window_rule",), 0, 5)  # out of range: nothing happens
    assert apps(tf) == ["b", "a"]


def test_inline_array_append_stays_valid(tmp_path):
    tf = inline_file(tmp_path)
    i = tf.append_table(("window_rule",), {"opacity": 0.5})
    tf.set(("window_rule", i, "match", "app_id"), "c")
    assert i == 2 and apps(tf) == ["a", "b", "c"]
    assert tomlkit.parse(tf.as_string())["window_rule"][2]["opacity"] == 0.5
    assert "# first" in tf.as_string()


# ------------------------------------------------------------------ B16 renaming sub-tables


SUBTABLES = '''[keybinds]
"Mod+A" = "spawn a"

# comment about X
[keybinds."Mod+X"]
action = "spawn x"
repeat = false  # no repeat

[keybinds."Mod+Y"]
action = "spawn y"
'''


def test_rename_sub_table_keeps_comments_and_position(tmp_path):
    tf = TomlFile(write(tmp_path / "k.toml", SUBTABLES))
    tf.rename(("keybinds", "Mod+X"), "Mod+Z", {"action": "spawn z", "repeat": False})
    text = tf.as_string()
    assert '# comment about X\n[keybinds."Mod+Z"]\naction = "spawn z"\nrepeat = false  # no repeat\n' in text
    assert text.index("Mod+Z") < text.index("Mod+Y")
    assert tomlkit.parse(text)["keybinds"].unwrap() == {
        "Mod+A": "spawn a", "Mod+Z": {"action": "spawn z", "repeat": False}, "Mod+Y": {"action": "spawn y"}}


def test_rename_sub_table_to_a_plain_value(tmp_path):
    tf = TomlFile(write(tmp_path / "k.toml", SUBTABLES))
    tf.rename(("keybinds", "Mod+X"), "Mod+X", "spawn x")  # same key, options back to defaults
    tf.rename(("keybinds", "Mod+Y"), "Mod+W", "spawn w")
    assert tomlkit.parse(tf.as_string())["keybinds"].unwrap() == {
        "Mod+A": "spawn a", "Mod+X": "spawn x", "Mod+W": "spawn w"}
    with pytest.raises(KeyError):
        tf.rename(("keybinds", "Mod+X"), "Mod+A")


# ------------------------------------------------------------------ B17 conflicts across files


@pytest.mark.gtk
def test_keybind_conflicts_across_included_files(tmp_path):
    d = tmp_path / "u"
    write(d / "binds" / "extra.toml", '[keybinds]\n"Shift+Mod+Q" = "a"\n"Mod+W" = "b"\n')
    p = write(d / "config.toml", '[include]\nfiles = ["binds/extra.toml"]\n\n[keybinds]\n"Mod+Shift+Q" = "c"\n')
    cfg = Config(p)
    sources = bind_sources(cfg)
    assert [label for label, _b in sources] == ["config.toml", "binds/extra.toml"]
    conflicts = find_conflicts_in(sources)
    assert conflicts[("config.toml", "Mod+Shift+Q")] == [("binds/extra.toml", "Shift+Mod+Q")]
    assert ("binds/extra.toml", "Mod+W") not in conflicts
    assert describe_ref(("binds/extra.toml", "Shift+Mod+Q"), "config.toml") == "Shift+Mod+Q (binds/extra.toml)"
    assert find_conflicts(cfg.main.get(("keybinds",))) == {}  # within the main file alone: none


# ------------------------------------------------------------------ B18 map names


@pytest.mark.gtk
def test_map_entry_with_an_existing_name_is_refused(tmp_path):
    d = tmp_path / "u"
    write(d / "inc.toml", "[animation.beziers]\nfrom_include = [0, 0, 1, 1]\n")
    p = write(d / "config.toml", '[include]\nfiles = ["inc.toml"]\n\n[animation.beziers]\nsnappy = [0.2, 0, 0, 1]\n')
    cfg = Config(p)
    toasts = []
    g = SimpleNamespace(tf=cfg.main, path=("animation", "beziers"), value_opt=SimpleNamespace(is_container=False),
                        fields=[], refresh=lambda: None,
                        ctx=SimpleNamespace(cfg=cfg, toast=toasts.append, edit=lambda tf, fn: fn()))
    g.value_opt = None
    before = cfg.main.as_string()
    assert not MapGroup._create(g, "snappy")
    assert not MapGroup._create(g, "from_include")
    assert cfg.main.as_string() == before and len(toasts) == 2 and "inc.toml" in toasts[1]
    assert MapGroup._create(g, "new")
    assert cfg.main.has(("animation", "beziers", "new"))


# ------------------------------------------------------------------ B19 backup names


def test_backups_within_the_same_second_are_all_kept(tmp_path):
    p = write(config.config_dir() / "config.toml", "one\n")
    first = config.backup_file(p, "20200102-120000-000001")
    p.write_text("two\n")
    second = config.backup_file(p, "20200102-120000-000001")  # same stamp: must not overwrite
    p.write_text("three\n")
    third = config.backup_file(p)
    assert len({first, second, third}) == 3
    assert first.read_text() == "one\n" and second.read_text() == "two\n"
    write(config.backup_dir() / "20200101-000000__config.toml", "old format\n")
    found = config.list_backups()
    assert [f for _when, f, _orig in found][:3] == [third, second, first]  # newest first
    assert found[-1][1].name == "20200101-000000__config.toml"


def test_backup_pruning_keeps_the_newest(tmp_path):
    p = write(config.config_dir() / "config.toml", "x\n")
    made = [config.backup_file(p, f"20261205-12000{i}-000000", keep=2) for i in range(4)]
    assert sorted(f.name for f in config.backup_dir().iterdir()) == sorted(f.name for f in made[2:])


# ------------------------------------------------------------------ small things


def test_undo_to_text_that_does_not_parse_keeps_the_stacks_consistent(tmp_path):
    p = write(tmp_path / "config.toml", "[general\n")  # broken on disk
    cfg = Config(p)
    assert cfg.main.error
    cfg.checkpoint(cfg.main)  # the raw editor records the broken text before applying a fix
    cfg.main.set_text("[general]\n")
    assert cfg.undo() is False  # nothing restorable, and no ValueError
    assert cfg.undo_stack == [] and cfg.redo_stack == [] and cfg.main.as_string() == "[general]\n"


def test_pending_shader_files_are_validated(tmp_path, monkeypatch):
    p = write(tmp_path / "u" / "config.toml", "[general]\n")
    shader = write(tmp_path / "u" / "shaders" / "x.glsl", "old\n")
    seen = {}

    def check(path):
        seen["shader"] = (Path(path).parent / "shaders" / "x.glsl").read_text()
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", check)
    cfg = Config(p)
    cfg.set_raw(shader, "new\n")
    assert cfg.validate()[0] and seen["shader"] == "new\n"
    assert shader.read_text() == "old\n"


def test_new_key_can_be_deleted_before_saving(tmp_path):
    tf = TomlFile(write(tmp_path / "g.toml", '[general]\nautostart = ["kitty"]\n\n[keybinds]\n"Mod+X" = "a"\n'))
    tf.set(("general", "zz"), 1)  # inserted before the blank line, not at the end
    assert tf.as_string().startswith('[general]\nautostart = ["kitty"]\nzz = 1\n')
    tf.delete(("general", "zz"))  # raised KeyError
    assert tf.get(("general",)) == {"autostart": ["kitty"]}
    tf.rename(("keybinds", "Mod+X"), "Mod+Y")
    tf.set(("keybinds", "Mod+Z"), "b")
    tf.delete(("keybinds", "Mod+Z"))
    assert tf.get(("keybinds",)) == {"Mod+Y": "a"}


SPLIT_BINDS = """\
[keybinds]
"Mod+Return" = "spawn kitty" # terminal
"Mod+Q" = "window-close"

[layout]
gap = 4

[keybinds."Mod+P"]
action = "x"
"""


def load_text(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    return config.TomlFile(p)


@pytest.mark.parametrize("old, new", [("Mod+Return", "Mod+T"), ("Mod+P", "Mod+O")])
def test_rename_in_a_table_split_over_the_file(tmp_path, old, new):
    f = load_text(tmp_path, SPLIT_BINDS)
    before = dict(f.get(("keybinds",)))
    f.rename(("keybinds", old), new)
    after = tomllib.loads(f.as_string())
    assert after["keybinds"] == {new if k == old else k: v for k, v in before.items()}
    assert after["layout"] == {"gap": 4}
    assert ("# terminal" in f.as_string()) and "gap = 4" in f.as_string()


def test_rename_with_a_new_value_in_a_split_table(tmp_path):
    f = load_text(tmp_path, SPLIT_BINDS)
    f.rename(("keybinds", "Mod+Return"), "Mod+T", {"action": "spawn foot", "repeat": False})
    f.rename(("keybinds", "Mod+P"), "Mod+O", "y")
    assert tomllib.loads(f.as_string())["keybinds"] == {
        "Mod+T": {"action": "spawn foot", "repeat": False}, "Mod+Q": "window-close", "Mod+O": "y"}


def test_new_key_in_a_split_table(tmp_path, capsys):
    f = load_text(tmp_path, SPLIT_BINDS)
    f.set(("keybinds", "Mod+N"), "new")
    f.set(("keybinds", "Mod+M"), {"action": "table"})
    binds = tomllib.loads(f.as_string())["keybinds"]
    assert binds["Mod+N"] == "new" and binds["Mod+M"] == {"action": "table"} and len(binds) == 5
    assert capsys.readouterr().err == ""  # nothing is missing in tomlkit


def test_dotted_keys_at_the_top_level(tmp_path):
    f = load_text(tmp_path, 'environment.A = "1" # keep\nenvironment.B = "2"\n\n[layout]\ngap = 4\n')
    f.set(("environment", "C"), "3")
    f.rename(("environment", "A"), "Z")
    assert tomllib.loads(f.as_string()) == {"environment": {"B": "2", "C": "3", "Z": "1"}, "layout": {"gap": 4}}
