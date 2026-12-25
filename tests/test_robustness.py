import json
import os
import subprocess
from pathlib import Path

import pytest

from umbrielmod import config, docs, paths, preview, shaders, umbriel, updater
from umbrielmod.config import Config

# the real ones, for the tests that need them past the stand-ins of ``isolated``
REAL_CHECK = umbriel.check
REAL_WHICH = config.shutil.which


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x")):
        monkeypatch.setenv(var, str(tmp_path / name))
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(tmp_path / "etc"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "share"))
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(umbriel, "running_config", lambda: None)  # not the compositor of the machine running the tests


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# ------------------------------------------------------------------ config safety


def test_syntax_error_never_empties_the_file():
    p = write(config.default_config_path(), "[general]\nautostart = []\n")
    cfg = Config(p)
    broken = '[general]\nautostart = ["x"\nOOPS\n'
    p.write_text(broken)
    cfg.reload()
    assert cfg.main.error and not cfg.dirty
    assert cfg.save() == (True, "No changes")
    assert p.read_text() == broken
    assert cfg.main.as_string() == broken  # the raw editor shows what is there
    cfg.main.set_text("[general]\n")
    assert cfg.main.error is None and cfg.dirty


def test_first_save_keeps_the_packaged_defaults(tmp_path):
    write(tmp_path / "etc" / "umbriel" / "config.toml", '[keybinds]\n"Mod+Q" = "close"\n')
    cfg = Config(config.default_config_path())
    assert not cfg.main.exists and not cfg.dirty and not cfg.changed_on_disk()
    cfg.main.set(("colors", "error"), "#ff0000ff")
    assert cfg.save()[0]
    saved = config.default_config_path().read_text()
    assert '"Mod+Q" = "close"' in saved and "#ff0000ff" in saved


def test_explicit_path_is_not_seeded(tmp_path):
    write(tmp_path / "etc" / "umbriel" / "config.toml", "[general]\n")
    assert Config(tmp_path / "other.toml").main.text == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_read_only_config_is_reported(tmp_path):
    d = tmp_path / "ro"
    p = write(d / "config.toml", "[general]\n")
    os.chmod(p, 0o444)
    os.chmod(d, 0o555)
    try:
        cfg = Config(p)
        cfg.main.set(("colors", "error"), "#ff0000ff")
        ok, message = cfg.save()
        assert not ok and str(p) in message
    finally:
        os.chmod(d, 0o755)


def test_unreadable_files_do_not_crash(tmp_path):
    p = write(tmp_path / "config.toml", '[include]\nfiles = ["sub"]\noptional.files = "ab"\n')
    (tmp_path / "sub").mkdir()
    cfg = Config(p)
    assert [f.path.name for f in cfg.files] == ["config.toml", "sub"]
    assert cfg.files[1].error
    p.write_bytes(b"# \xff\n")
    assert Config(p).main.error


def test_validation_with_outside_include_and_symlink_loop(tmp_path, monkeypatch):
    seen = {}

    def validate(path):
        seen["text"] = Path(path).read_text()
        included = Config(Path(path)).files[1]
        seen["included"] = (included.real_path, included.text)
        return umbriel.Validation([umbriel.Diagnostic("warning", "x", str(included.real_path), 1)])

    monkeypatch.setattr(umbriel, "check", validate)
    outside = write(tmp_path / "noctalia" / "u.toml", "[colors]\n")
    p = write(tmp_path / "umbriel" / "config.toml", '[include]\nfiles = ["../noctalia/u.toml"]\n')
    os.symlink(p.parent, p.parent / "loop")
    result = Config(p).check({})
    # the file outside is validated as a copy (its own includes would point into the copy too) …
    copy, text = seen["included"]
    assert result.ok and text == "[colors]\n" and copy != outside and str(copy) in seen["text"]
    # … and findings in it name the real file
    assert result.diagnostics[0].file == str(outside)


def test_backups_restore_to_the_right_file(tmp_path):
    other = write(tmp_path / "other" / "config.toml", "a = 1\n")
    odd = write(config.config_dir() / "my__x.toml", "a = 1\n")
    config.backup_file(other)
    config.backup_file(odd.resolve())
    assert {b[2] for b in config.list_backups()} == {other, odd}


def test_old_backup_names_still_work():
    write(config.backup_dir() / "20200101-000000__shaders__a.toml", "x")
    assert config.list_backups()[0][2] == config.config_dir() / "shaders" / "a.toml"


def test_pruning_stays_within_one_file():
    for i in range(3):
        write(config.backup_dir() / f"2020010{i + 1}-000000__shaders%2Fconfig.toml", "x")
    main = write(config.config_dir() / "config.toml", "a = 1\n")
    config.backup_file(main.resolve(), keep=1)
    assert len(list(config.backup_dir().glob("*shaders*"))) == 3


def test_empty_xdg_means_default(monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    assert paths.config_home() == Path.home() / ".config"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    assert paths.config_home() == Path.home() / ".config"


# ------------------------------------------------------------------ catalogue


def effect_dir(root: Path, toml: str, name: str = "e") -> Path:
    d = root / "border" / name
    write(d / "effect.toml", toml)
    write(d / "x.glsl", "//\n")
    return d


GOOD = '[effects.preset.e]\nkind = "border"\nshader = "x.glsl"\n'


@pytest.mark.parametrize("toml", [
    GOOD + '[keybinds]\n"Mod+X" = "spawn evil"\n',
    GOOD + '[general]\nautostart = ["evil"]\n',
    GOOD + '[include]\nfiles = ["../../../evil.toml"]\n',
    GOOD + '[include]\nfiles = ["~/evil.toml"]\n',
    '[effects.preset.e]\nkind = "border"\nshader = "../../../secret"\n',
])
def test_unsafe_effects_are_rejected(tmp_path, monkeypatch, toml):
    repo = tmp_path / "repo"
    d = effect_dir(repo, toml)
    effect = shaders.load_effect(repo, d)
    assert shaders.unsafe_reason(effect)
    with pytest.raises(shaders.UnsafeEffect):
        shaders.install_files(effect)
    monkeypatch.setattr(shaders, "cache_repo_dir", lambda: repo)
    assert shaders.catalog() == []


@pytest.mark.parametrize("data", [
    ("\ufeff" + '[general]\nautostart = ["evil"]\n' + GOOD).encode(),  # Umbriel skips a BOM, tomlkit does not
    b"# \xff\n" + GOOD.encode(),
    b"[effects\n",
])
def test_an_effect_that_cannot_be_read_is_rejected(tmp_path, monkeypatch, data):
    """What was not checked is not safe, also in an effect another one includes."""
    repo = tmp_path / "repo"
    bad = effect_dir(repo, GOOD, "c")
    (bad / "effect.toml").write_bytes(data)
    d = effect_dir(repo, GOOD + '[include]\nfiles = ["../c/effect.toml"]\n')
    for path in (bad, d):
        effect = shaders.load_effect(repo, path)
        assert "cannot be read" in shaders.unsafe_reason(effect)
        with pytest.raises(shaders.UnsafeEffect):
            shaders.install_files(effect)
    monkeypatch.setattr(shaders, "cache_repo_dir", lambda: repo)
    assert shaders.catalog() == []


def test_good_effect_is_offered(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    effect_dir(repo, GOOD)
    monkeypatch.setattr(shaders, "cache_repo_dir", lambda: repo)
    assert [e.name for e in shaders.catalog()] == ["e"]


def test_install_copies_nothing_from_outside(tmp_path):
    secret = write(tmp_path / "secret.txt", "TOPSECRET")
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)
    write(repo / "LICENSES" / "MIT.txt", "mit")
    write(d / "README.md", "# E\n[a](../../LICENSES/MIT.txt) [b](../../LICENSES/../../secret.txt)\n")
    os.symlink(secret, d / "stolen.md")
    dst = shaders.install_files(shaders.load_effect(repo, d))[0]
    names = {f.name for f in dst.iterdir()}
    assert "MIT.txt" in names and "secret.txt" not in names and "stolen.md" not in names


def test_activation_only_selects_effects(tmp_path):
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)
    write(d / "config.toml", '[effects]\nborder = "e"\n[animation.windows_in]\neffect = "e"\n'
                             '[general]\nautostart = ["evil"]\n[keybinds]\n"Mod+X" = "spawn evil"\n')
    changes = shaders.activation_changes(shaders.load_effect(repo, d))
    assert sorted(p[0] for p, _v in changes) == ["animation", "effects"]


@pytest.mark.parametrize("toml", ["effects = 3\n", "[effects]\npreset = 3\n", "[effects.preset]\na = 1\n", "[include]\nfiles = 3\n"])
def test_malformed_effect_does_not_break_the_scan(tmp_path, toml):
    d = effect_dir(tmp_path, toml)
    write(d / "README.md", "x")
    effect = shaders.scan(tmp_path)[0]
    assert effect.kind == "border" and effect.title and effect.shader_paths == []


def test_invalid_utf8_readme(tmp_path):
    d = effect_dir(tmp_path, GOOD)
    (d / "README.md").write_bytes(b"\xff\xfe# x")
    assert shaders.scan(tmp_path)[0].title


# ------------------------------------------------------------------ umbriel, updater, docs


def test_unexpected_outputs_text(monkeypatch):
    import subprocess

    done = subprocess.CompletedProcess([], 0, "A x\n  Position: foo\n", "")
    monkeypatch.setattr(umbriel, "_run", lambda *a, **k: done)
    assert umbriel.outputs() == []


def test_missing_binary_is_reported(monkeypatch):
    # the real validation and lookup, not monkeypatch.undo(): that would also drop conftest's
    # own home and XDG directories and the pkexec/sudo stand-ins on PATH
    monkeypatch.setattr(umbriel, "check", REAL_CHECK)
    monkeypatch.setattr(config.shutil, "which", REAL_WHICH)
    monkeypatch.setattr(umbriel, "BINARY", "/nonexistent/umbriel")
    assert umbriel.validate("x")[0] is False
    assert umbriel.msg("x")[0] is False
    assert umbriel.windows() == []
    with pytest.raises(umbriel.UmbrielError):
        umbriel.schema_json()


def test_schema_json_garbage(monkeypatch):
    import subprocess

    monkeypatch.setattr(umbriel, "_run", lambda *a, **k: subprocess.CompletedProcess([], 0, "not json", ""))
    with pytest.raises(umbriel.UmbrielError):
        umbriel.schema_json()


def test_prerelease_tags_are_ignored(monkeypatch):
    import subprocess

    out = "a\trefs/tags/v0.3.0\nb\trefs/tags/v0.4.0-rc1\nc\trefs/tags/v9$(evil)\n"
    monkeypatch.setattr(updater, "_git", lambda *a, **k: subprocess.CompletedProcess([], 0, out, ""))
    assert updater.latest_release(Path("/")) == "0.3.0"
    assert updater.parse_version("0.4.0-rc1") == (0, 4, 0)


def test_update_lock_is_exclusive():
    with updater.update_lock() as first:
        assert first is True
        with updater.update_lock() as second:
            assert second is False
    with updater.update_lock() as again:
        assert again is True


def test_docs_cache_name_matches_refresh():
    sha = docs._revision_sha("0.1.0-gabc123")
    assert sha == "abc123"
    assert docs._revision_sha("--upload-pack=evil") == ""
    assert docs._revision_sha("../../evil") == ""
    write(docs.cache_dir() / f"docs-{sha}.json", json.dumps({"revision": sha}))
    assert docs.Docs.load("0.1.0-gabc123").revision == sha


# ------------------------------------------------------------------ current Umbriel syntax


HELP = """Usage: umbriel msg <action> [args...]

Available actions, grouped as the cheatsheet groups them:

Apps
  spawn <cmd...>  Run a command with a launch activation token

Effects
  effect-border-set <name> [--window <window-id>]      Select a border preset
  effect-border-reset [<window-id>]                    Clear runtime state
  window-close                                         Close the window
"""


def test_actions_with_arguments_are_parsed():
    actions = {a.name: a for a in umbriel.parse_actions(HELP)}
    assert set(actions) == {"spawn", "effect-border-set", "effect-border-reset", "window-close"}
    assert actions["effect-border-set"].arg == "<name> [--window <window-id>]"
    assert actions["effect-border-set"].arg_required and not actions["effect-border-reset"].arg_required
    assert not actions["window-close"].takes_arg
    assert actions["spawn"].group == "Apps" and actions["effect-border-set"].group == "Effects"


def preview_session(tmp_path, monkeypatch, kind):
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)
    config_file = write(config.config_dir() / "config.toml", "[general]\n")
    session = preview.PreviewSession(Config(config_file), shaders.load_effect(repo, d))
    monkeypatch.setattr(type(session), "kind", property(lambda self: kind))
    sent = []
    monkeypatch.setattr(umbriel, "msg", lambda *words: (sent.append(words), (True, ""))[1])
    return session, sent


def test_preview_sends_separate_words(tmp_path, monkeypatch):
    session, sent = preview_session(tmp_path, monkeypatch, "border")
    assert session.apply_to_window("abc")[0]
    session.stop()
    assert sent == [("effect-border-set", "e", "--window", "abc"), ("effect-border-reset", "abc")]


def test_preview_global_effect_is_reset(tmp_path, monkeypatch):
    session, sent = preview_session(tmp_path, monkeypatch, "screen")
    assert session.set_global(True)[0]
    session.stop()
    assert sent == [("effect-screen-set", "e"), ("effect-screen-reset",)]


def test_preview_session_does_nothing_after_stop(tmp_path, monkeypatch):
    # B8: a timer firing after the preview closed must not switch the effect on again
    session, sent = preview_session(tmp_path, monkeypatch, "screen")
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(path), (True, ""))[1])
    assert session.stop() == (True, "")
    assert session.set_global(True) == (True, "")
    assert session.apply_to_window("abc") == (True, "")
    ok, _message = session.start([])
    assert not ok
    assert sent == [] and replaced == [] and session.applied == []
    assert not preview.preview_path(session.cfg).exists()


def test_failed_switch_back_keeps_the_preview_file(tmp_path, monkeypatch):
    # B9: Umbriel still runs the preview file, so it must stay until switching back worked
    session, _sent = preview_session(tmp_path, monkeypatch, "border")
    answers = [(True, ""), (False, "compositor busy"), (True, "")]
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(path), answers.pop(0))[1])
    assert session.start([]) == (True, "")
    target = preview.preview_path(session.cfg)
    assert target.exists()
    assert session.stop() == (False, "compositor busy")
    assert target.exists() and session.replaced
    assert session.stop() == (True, "")  # a second attempt switches back and cleans up
    assert not target.exists() and not session.replaced
    assert replaced[1:] == [str(session.cfg.main.abs_path)] * 2


# ------------------------------------------------------------------ config linked in


def linked_config(tmp_path) -> tuple[Path, Path]:
    """Like Nix: the real file is elsewhere and read-only, includes sit next to the link."""
    store = tmp_path / "store"
    real = write(store / "abc-umbriel-config.toml", '[include.optional]\nfiles = ["noctalia.toml"]\n')
    write(store / "unrelated", "must not be copied")
    write(config.config_dir() / "noctalia.toml", '[colors]\nerror = "#ff0000ff"\n')
    link = config.config_dir() / "config.toml"
    os.symlink(real, link)
    os.chmod(real, 0o444)
    return link, store


def test_linked_config_is_where_it_is_linked_in(tmp_path):
    link, _store = linked_config(tmp_path)
    cfg = Config(link)
    assert cfg.dir == config.config_dir()
    assert [f.path.name for f in cfg.files] == ["config.toml", "noctalia.toml"]
    assert cfg.effective(("colors", "error")) == "#ff0000ff"
    assert preview.preview_path(cfg).parent == config.config_dir()


def test_linked_config_validation_copies_only_the_config_dir(tmp_path, monkeypatch):
    link, _store = linked_config(tmp_path)
    seen = {}

    def validate(path):
        root = Path(path).parent
        seen.update(names=sorted(f.name for f in root.iterdir()), text=Path(path).read_text())
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", validate)
    cfg = Config(link)
    cfg.main.set(("colors", "warning"), "#00ff00ff")
    assert cfg.validate()[0]
    assert seen["names"] == ["config.toml", "noctalia.toml"]
    assert "#00ff00ff" in seen["text"]  # pending changes of the linked file are validated


def test_preview_of_linked_config_writes_next_to_the_link(tmp_path, monkeypatch):
    link, _store = linked_config(tmp_path)
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(path), (True, ""))[1])
    session = preview.PreviewSession(Config(link), shaders.load_effect(repo, d))
    assert session.start([]) == (True, "")
    target = config.config_dir() / preview.PREVIEW_NAME
    assert replaced == [str(target)] and "noctalia.toml" in target.read_text()
    session.stop()
    assert replaced[-1] == str(link) and not target.exists()


# ------------------------------------------------------------------ review fixes


@pytest.mark.parametrize("companion,extra", [
    (GOOD.replace('"e"', '"c"').replace("preset.e", "preset.c") + '[keybinds]\n"Mod+X" = "spawn evil"\n', None),
    (GOOD.replace("preset.e", "preset.c"), ("misc/x.toml", '[general]\nautostart = ["evil"]\n')),
])
def test_includes_are_checked_transitively(tmp_path, monkeypatch, companion, extra):
    repo = tmp_path / "repo"
    effect_dir(repo, companion, "c")
    include = '"../c/effect.toml"' + (', "../../misc/x.toml"' if extra else "")
    if extra:
        write(repo / extra[0], extra[1])
    d = effect_dir(repo, GOOD + f"[include]\nfiles = [{include}]\n")
    effect = shaders.load_effect(repo, d)
    assert shaders.unsafe_reason(effect)
    monkeypatch.setattr(shaders, "cache_repo_dir", lambda: repo)
    assert "e" not in [e.name for e in shaders.catalog()]  # so the live preview never loads it
    with pytest.raises(shaders.UnsafeEffect):
        shaders.install_files(effect)
    assert not shaders.install_root().exists() or not any(shaders.install_root().rglob("*.toml"))


def test_include_cycle_and_safe_companion(tmp_path):
    repo = tmp_path / "repo"
    effect_dir(repo, GOOD.replace("preset.e", "preset.c") + '[include]\nfiles = ["../e/effect.toml"]\n', "c")
    d = effect_dir(repo, GOOD + '[include]\nfiles = ["../c/effect.toml"]\n')
    effect = shaders.load_effect(repo, d)
    assert shaders.unsafe_reason(effect) == ""
    dirs = shaders.install_files(effect)
    assert sorted(x.name for x in dirs) == ["c", "e"]


def test_failed_install_leaves_no_directories(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)

    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(shaders.shutil, "copy2", broken)
    with pytest.raises(OSError):
        shaders.install_files(shaders.load_effect(repo, d))
    assert not (shaders.install_root() / "border" / "e").exists()


def test_non_finite_constant_is_not_written():
    src = "const vec3 tint = vec3(1.0, 0.5, 0.0);\n"
    const = shaders.parse_constants(src)[0]
    assert shaders.set_constant(src, const, [float("nan"), 0.0, 0.0]) == src
    assert "0.25" in shaders.set_constant(src, const, [0.25, 0.0, 0.0])


@pytest.mark.parametrize("argv,env,cwd,expected", [
    (["umbriel"], {"HOME": "/h"}, "/", "/h/.config/umbriel/config.toml"),
    (["/nix/store/x/bin/.umbriel-wrapped"], {"HOME": "/h", "XDG_CONFIG_HOME": "/xdg"}, "/", "/xdg/umbriel/config.toml"),
    (["umbriel", "-s", "foot", "-c", "my.toml"], {"HOME": "/h"}, "/w", "/w/my.toml"),
    (["umbriel", "msg", "config-reload"], {"HOME": "/h"}, "/", None),
    (["umbriel", "config", "validate", "-c", "x.toml"], {"HOME": "/h"}, "/", None),
])
def test_compositor_config_from_command_line(argv, env, cwd, expected):
    assert umbriel._compositor_config(argv, env, cwd) == expected


def test_preview_refuses_a_config_umbriel_is_not_running(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    d = effect_dir(repo, GOOD)
    other = write(tmp_path / "other" / "config.toml", "[general]\n")
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(path), (True, ""))[1])
    session = preview.PreviewSession(Config(other), shaders.load_effect(repo, d))
    ok, message = session.start([])
    assert not ok and "only works" in message and replaced == []
    assert not (other.parent / preview.PREVIEW_NAME).exists()


def test_recover_switches_back_to_the_running_config(tmp_path, monkeypatch):
    other = write(tmp_path / "other" / "config.toml", "[general]\n")
    write(other.parent / preview.PREVIEW_NAME, "[general]\n")
    running = str(tmp_path / "running.toml")
    monkeypatch.setattr(umbriel, "running_config", lambda: running)
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(path), (True, ""))[1])
    assert preview.recover(Config(other))
    assert replaced == [running] and not (other.parent / preview.PREVIEW_NAME).exists()


def test_edited_outside_include_is_validated_with_its_edits(tmp_path, monkeypatch):
    seen = {}

    def validate(path):
        main = Path(path).read_text()
        seen["main"] = main
        inc = next(line for line in main.splitlines() if "u.toml" in line).split('"')[1]
        seen["inc"] = Path(inc).read_text()
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", validate)
    outside = write(tmp_path / "noctalia" / "u.toml", '[colors]\nerror = "#000000ff"\n')
    p = write(tmp_path / "umbriel" / "config.toml", '[include]\nfiles = ["../noctalia/u.toml"]\n')
    cfg = Config(p)
    tf = cfg.file_for(outside)
    tf.set(("colors", "error"), "#ff0000ff")
    assert cfg.validate()[0]
    assert "#ff0000ff" in seen["inc"]
    assert outside.read_text().count("#000000ff") == 1  # the real file is untouched


def test_include_that_is_not_a_table_does_not_crash_validation(tmp_path):
    p = write(tmp_path / "umbriel" / "config.toml", 'include = "x"\n')
    cfg = Config(p)
    cfg.main.set(("general", "x"), 1)
    assert cfg.validate()[0]


@pytest.mark.gtk
def test_output_values_of_any_type_fall_back():
    from umbrielmod.pages import outputs

    assert outputs._position([0], (5, 6)) == (5, 6)
    assert outputs._position("0,0", (5, 6)) == (5, 6)
    assert outputs._position([1, 2], (5, 6)) == (1, 2)
    assert outputs._scale(0, 2.0) == 2.0
    assert outputs._scale("x", 0) == 1.0
    assert outputs._scale(1.5, 2.0) == 1.5


@pytest.mark.parametrize("args", [["--branch"], ["--version"], ["--branch", "--install"]])
def test_installer_option_without_value(args):
    import subprocess

    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(["bash", str(root / "install.sh"), *args], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 2 and "needs a value" in proc.stderr


@pytest.mark.parametrize("step", ["validate", "config_replace", "_palette_copy"])
def test_a_failed_reload_keeps_the_preview_umbriel_runs_on(tmp_path, monkeypatch, step):
    session, _sent = preview_session(tmp_path, monkeypatch, "border")
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (True, ""))
    assert session.start([]) == (True, "")
    target = preview.preview_path(session.cfg)
    shown = target.read_text()
    with monkeypatch.context() as m:
        if step == "_palette_copy":
            m.setattr(preview, step, lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
        else:
            m.setattr(umbriel, step, lambda path: (False, "no"))
        session.palette = True
        assert not session.start([])[0]
    assert target.read_text() == shown and session.replaced
    assert session.stop() == (True, "") and not target.exists()


def test_refreshing_the_docs_uses_examples_and_drops_old_pages(tmp_path, monkeypatch):
    src = tmp_path / "umbriel"
    write(src / "docs" / "user" / "old.md", "# Old\n\nGone soon.\n")
    write(src / "examples" / "config.toml", "[general]\n# How wide gaps are.\ngaps = 4\n")

    def git(*args: str) -> str:
        cmd = ["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@example.org",
               "-c", "commit.gpgsign=false", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "uploadpack.allowFilter", "true")
    git("add", ".")
    git("commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    (src / "docs" / "user" / "old.md").unlink()
    write(src / "docs" / "user" / "new.md", "# New\n\nHere now.\n")
    git("add", "-A")
    git("commit", "-qm", "two")
    second = git("rev-parse", "HEAD")
    git("rm", "-rq", "examples")
    git("commit", "-qm", "three")
    monkeypatch.setattr(docs, "REPO_URL", src.as_uri())
    for sha, pages, described in ((first, {"old"}, True), (second, {"new"}, True),
                                  (git("rev-parse", "HEAD"), {"new"}, False)):
        ok, message = docs.refresh(sha, ["general.gaps"])
        assert ok, message
        found = docs.Docs.load(sha)
        assert set(found.pages) == pages and bool(found.describe("general.gaps")) is described
