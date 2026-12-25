import subprocess
from pathlib import Path

import pytest

from umbrielmod import config as cfgmod
from umbrielmod import shaders

GLSL = """\
// Flowering vine
#define ring_padding 8.0
#define ring_size (umbriel_border_hole.zw * umbriel_size)
const float VINE_SPEED = 0.75; // growth speed
const int PETALS = 5;
const vec3 LEAF_COLOR = vec3(0.2, 0.8, 0.3);
const vec3 GREY = vec3(0.5);
/*
const float HIDDEN = 1.0;
*/
float f() {
    const float quarter = 1.57;
    return quarter;
}
"""


def test_parse_constants():
    consts = {c.name: c for c in shaders.parse_constants(GLSL)}
    assert set(consts) == {"ring_padding", "VINE_SPEED", "PETALS", "LEAF_COLOR", "GREY"}
    assert consts["VINE_SPEED"].comment == "growth speed"
    assert consts["GREY"].values == [0.5, 0.5, 0.5]
    assert consts["LEAF_COLOR"].is_color


def test_set_constant_and_ring_padding():
    consts = {c.name: c for c in shaders.parse_constants(GLSL)}
    out = shaders.set_constant(GLSL, consts["VINE_SPEED"], [1.5])
    assert "const float VINE_SPEED = 1.5; // growth speed" in out
    out = shaders.set_constant(out, consts["LEAF_COLOR"], [1, 0, 0])
    assert "vec3(1.0, 0.0, 0.0)" in out
    assert "#define ring_padding 12.0" in shaders.sync_ring_padding(out, 12)


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    repo = tmp_path / "repo"
    border = repo / "border" / "vine"
    overlay = repo / "window" / "vine-overlay"
    for d in (border, overlay):
        d.mkdir(parents=True)
    (repo / "LICENSES").mkdir()
    (repo / "LICENSES" / "X-MIT.txt").write_text("MIT")
    (border / "effect.toml").write_text(
        '[include]\nfiles = ["../../window/vine-overlay/effect.toml"]\n\n'
        '[effects.preset."vine"]\nkind = "border"\nshader = "shader.glsl"\npadding = 8\noverlay = "vine-overlay"\n'
    )
    (border / "shader.glsl").write_text(GLSL)
    (border / "README.md").write_text("# Vine\n\nA growing vine.\n\nLicense: [MIT](../../LICENSES/X-MIT.txt).\n")
    (border / "config.toml").write_text(
        '[include]\nfiles = ["shaders/community/border/vine/effect.toml"]\n\n[effects]\nborder = "vine"\n'
    )
    (overlay / "effect.toml").write_text('[effects.preset."vine-overlay"]\nkind = "window"\nshader = "shader.glsl"\n')
    (overlay / "shader.glsl").write_text("void main() {}\n")
    cfg_dir = tmp_path / "cfg" / "umbriel"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.toml").write_text("[general]\nxwayland = true\n")
    return repo


def test_install_activate_uninstall(env: Path):
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    assert eff.kind == "border" and eff.name == "vine" and eff.title == "Vine"
    assert eff.summary == "A growing vine."
    dirs = shaders.install_files(eff)
    assert {d.name for d in dirs} == {"vine", "vine-overlay"}
    assert (shaders.install_root() / "border/vine/X-MIT.txt").exists()
    assert (shaders.install_root() / "border/vine/shader.glsl.orig").exists()

    cfg = cfgmod.Config()
    shaders.add_include(cfg, eff)
    shaders.apply_activation(cfg, eff)
    assert cfg.main.get(("include", "files")) == ["shaders/community/border/vine/effect.toml"]
    assert cfg.main.get(("effects", "border")) == "vine"
    # the border's own include pulls in the overlay
    assert {f.path.parent.name for f in cfg.includes()} == {"vine", "vine-overlay"}
    assert shaders.suggestions_for(cfg, "border") == ["vine"]

    assert shaders.references(cfg, {"vine"}) == [("effects", "border")]
    shaders.clear_references(cfg, {"vine"})
    shaders.remove_include(cfg, eff)
    assert cfg.main.get(("include",)) is None
    assert cfg.main.get(("effects",)) is None
    shaders.remove_files(eff)
    assert not (shaders.install_root() / "border").exists()


def test_include_of_a_config_elsewhere_points_at_the_installed_effect(env: Path, tmp_path):
    """B10: with `-c` the config lives elsewhere; the include must still reach the effect, once."""
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    shaders.install_files(eff)
    other = tmp_path / "elsewhere" / "config.toml"
    other.parent.mkdir()
    other.write_text("[general]\n")
    cfg = cfgmod.Config(other)
    shaders.add_include(cfg, eff)
    shaders.add_include(cfg, eff)  # a second click: no duplicate
    entries = cfg.main.get(("include", "files"))
    assert entries == [str(shaders.install_root() / "border/vine/effect.toml")]
    assert shaders.is_included(cfg, eff) and not any(f.error or not f.exists for f in cfg.includes())
    shaders.remove_include(cfg, eff)
    assert cfg.main.get(("include",)) is None


def test_parse_progress():
    assert shaders.parse_progress("Receiving objects:  50% (1/2), 1.00 MiB | 2.00 MiB/s") == pytest.approx(0.425)
    assert shaders.parse_progress("Resolving deltas: 100% (3/3), done.") == pytest.approx(0.95)
    assert shaders.parse_progress("Updating files: 100% (9/9), done.") == pytest.approx(1.0)
    assert shaders.parse_progress("remote: Compressing objects: 100% (9/9), done.") is None
    assert shaders.parse_progress("fatal: repository not found") is None


def _git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def test_sync_repo_reports_rising_progress(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    _git("init", "-q", "-b", "main", cwd=src)
    (src / "f.txt").write_text("x" * 100_000)
    _git("add", "f.txt", cwd=src)
    _git("commit", "-qm", "one", cwd=src)
    monkeypatch.setattr(shaders, "REPO_URL", f"file://{src}")
    seen: list[float] = []
    repo = tmp_path / "cache" / "repo"

    ok, _msg = shaders.sync_repo(repo, seen.append)
    assert ok and (repo / "f.txt").exists() and not repo.with_name("repo.new").exists()
    assert seen and seen == sorted(seen) and 0 <= seen[0] and seen[-1] <= 1

    (src / "f.txt").write_text("y")
    _git("commit", "-qam", "two", cwd=src)
    ok, _msg = shaders.sync_repo(repo, seen.append)
    assert ok and (repo / "f.txt").read_text() == "y"


def test_sync_repo_returns_git_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(shaders, "REPO_URL", f"file://{tmp_path}/missing")
    ok, msg = shaders.sync_repo(tmp_path / "cache" / "repo", lambda f: None)
    assert not ok and "missing" in msg and not (tmp_path / "cache" / "repo").exists()


def test_a_test_build_has_its_own_effects(env: Path, tmp_path):
    """"Edit for this build": its configuration is a copy; the effects of the real one stay as they are."""
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    shaders.install_files(eff)
    real = shaders.install_root() / "border/vine/shader.glsl"
    real.write_text("// tuned\n")
    copy = tmp_path / "builds" / "pr-1" / "config" / "config.toml"
    copy.parent.mkdir(parents=True)
    copy.write_text("[general]\n")
    cfg = cfgmod.Config(copy, test_build=True)
    assert not shaders.is_installed(eff, cfg) and shaders.installed(cfg) == []

    shaders.install_files(eff, cfg)
    shaders.add_include(cfg, eff)
    assert cfg.main.get(("include", "files")) == ["shaders/community/border/vine/effect.toml"]
    assert shaders.is_included(cfg, eff) and shaders.is_installed(eff, cfg)
    assert (copy.parent / "shaders/community/border/vine/shader.glsl").read_text() == GLSL

    shaders.remove_include(cfg, eff)
    shaders.remove_files(eff, cfg)
    assert not (copy.parent / "shaders/community/border").exists()
    assert real.read_text() == "// tuned\n"


def test_update_keeps_changed_preset_settings(env: Path):
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    installed = shaders.install_files(eff)[0] / "effect.toml"
    tf = cfgmod.TomlFile(installed)
    tf.set(("effects", "preset", "vine", "padding"), 20)
    tf.set(("effects", "preset", "vine", "light"), {"spread": 40})
    installed.write_text(tf.as_string())
    source = env / "border/vine/effect.toml"
    source.write_text(source.read_text() + "speed = 2.0\n")  # the new version

    shaders.install_files(eff)
    preset = cfgmod.TomlFile(installed).get(("effects", "preset", "vine"))
    assert preset["padding"] == 20 and preset["light"] == {"spread": 40}  # the user's
    assert preset["speed"] == 2.0  # the update's

    shaders.install_files(eff)  # and again
    assert cfgmod.TomlFile(installed).get(("effects", "preset", "vine", "padding")) == 20


def test_update_takes_new_values_the_user_did_not_change(env: Path):
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    installed = shaders.install_files(eff)[0] / "effect.toml"
    source = env / "border/vine/effect.toml"
    source.write_text(source.read_text().replace("padding = 8", "padding = 12"))
    shaders.install_files(eff)
    assert installed.read_text() == source.read_text()
    assert not installed.with_name("effect.toml.local").exists()


def test_update_backs_up_an_effect_installed_before_originals_were_kept(env: Path):
    """Without the original nobody can tell the user's values from old upstream ones."""
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    installed = shaders.install_files(eff)[0] / "effect.toml"
    installed.with_name("effect.toml.orig").unlink(missing_ok=True)
    tuned = installed.read_text().replace("padding = 8", "padding = 20")
    installed.write_text(tuned)
    shaders.install_files(eff)
    assert installed.with_name("effect.toml.local").read_text() == tuned


def shaders_page(monkeypatch, answers: list[bool]):
    """The page's install logic with a window whose saves succeed as ``answers`` say."""
    from types import SimpleNamespace

    from umbrielmod import umbriel
    from umbrielmod.context import AppContext
    from umbrielmod.pages.shaders import ShadersPage

    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    ctx = AppContext(cfgmod.Config(cfgmod.default_config_path()), None, None)
    ctx.toast = lambda text: None

    def save(done) -> None:
        done(answers.pop(0) and ctx.cfg.save(accept_warnings=True).ok)

    page = SimpleNamespace(ctx=ctx, window=SimpleNamespace(save=save, refresh_all=lambda: None),
                           nav=SimpleNamespace(get_visible_page=lambda: SimpleNamespace(get_tag=lambda: "root")))
    page._install_files = lambda *args: ShadersPage._install_files(page, *args)
    return page, lambda effect: ShadersPage._install(page, effect, False)


@pytest.mark.gtk
def test_a_cancelled_update_keeps_other_unsaved_edits(env: Path, monkeypatch):
    page, install = shaders_page(monkeypatch, [True, False])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    install(vine)
    cfg = page.ctx.cfg
    page.ctx.set(cfg.main, ("general", "xwayland"), False)
    install(vine)  # an update: nothing in the configuration changes; saving is cancelled
    assert cfg.main.get(("general", "xwayland")) is False and shaders.is_installed(vine, cfg)


@pytest.mark.gtk
def test_an_update_wins_over_unsaved_shader_text_and_keeps_it(env: Path, monkeypatch):
    page, install = shaders_page(monkeypatch, [True, True, True])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    install(vine)
    cfg = page.ctx.cfg
    glsl = shaders.installed_dir(vine, cfg) / "shader.glsl"
    mine = GLSL.replace("0.75", "2.5")
    cfg.set_raw(glsl, mine)
    newer = GLSL.replace("PETALS = 5", "PETALS = 7")
    (vine.dir / "shader.glsl").write_text(newer)
    install(vine)
    assert glsl.read_text() == newer and not cfg.dirty
    assert glsl.with_name("shader.glsl.local").read_text() == mine


@pytest.mark.gtk
def test_an_update_wins_over_unsaved_text_of_a_companion(env: Path, monkeypatch):
    page, install = shaders_page(monkeypatch, [True, True, True])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    install(vine)
    cfg = page.ctx.cfg
    glsl = shaders.install_root(cfg) / "window" / "vine-overlay" / "shader.glsl"
    cfg.set_raw(glsl, "void main() { /* mine */ }\n")
    (env / "window" / "vine-overlay" / "shader.glsl").write_text("void main() { /* newer */ }\n")
    install(vine)
    assert "newer" in glsl.read_text() and not cfg.dirty
    assert "mine" in glsl.with_name("shader.glsl.local").read_text()


@pytest.mark.gtk
def test_an_update_takes_unsaved_preset_settings_over(env: Path, monkeypatch):
    page, install = shaders_page(monkeypatch, [True, True, True])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    install(vine)
    cfg = page.ctx.cfg
    toml = shaders.installed_dir(vine, cfg) / "effect.toml"
    cfg.file_for(toml).set(("effects", "preset", "vine", "padding"), 20)
    source = vine.dir / "effect.toml"
    source.write_text(source.read_text() + "speed = 2.0\n")
    install(vine)
    assert "padding = 20" in toml.read_text() and "speed = 2.0" in toml.read_text() and not cfg.dirty


def answer_uninstall(page, monkeypatch, effect) -> None:
    from umbrielmod.pages import shaders as module

    class Dialog:
        def __init__(self, **_kw):
            self.callback = None

        def connect(self, _signal, callback):
            self.callback = callback

        def present(self, _parent):
            self.callback(self, "remove")

        def __getattr__(self, _name):
            return lambda *_args: None

    with monkeypatch.context() as m:
        m.setattr(module.Adw, "AlertDialog", Dialog)
        module.ShadersPage.uninstall(page, effect)


@pytest.mark.gtk
def test_a_cancelled_uninstall_keeps_other_unsaved_edits(env: Path, monkeypatch):
    page, _install = shaders_page(monkeypatch, [False])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    cfg = page.ctx.cfg
    shaders.install_files(vine, cfg)  # installed, but the configuration does not mention it
    page.ctx.set(cfg.main, ("general", "xwayland"), False)
    answer_uninstall(page, monkeypatch, vine)
    assert cfg.main.get(("general", "xwayland")) is False and shaders.is_installed(vine, cfg)


@pytest.mark.gtk
def test_reinstalling_does_not_bring_back_edits_of_the_removed_files(env: Path, monkeypatch):
    page, install = shaders_page(monkeypatch, [True, True, True, True])
    vine = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    install(vine)
    cfg = page.ctx.cfg
    toml = shaders.installed_dir(vine, cfg) / "effect.toml"
    cfg.file_for(toml).set(("effects", "preset", "vine", "padding"), 20)
    answer_uninstall(page, monkeypatch, vine)
    assert not shaders.is_installed(vine, cfg)
    install(vine)
    assert cfg.file_for(toml).get(("effects", "preset", "vine", "padding")) == 8 and not cfg.dirty


def test_effects_that_need_another_one_are_known(env: Path):
    vine, overlay = (next(e for e in shaders.scan(env) if e.rel.name == n) for n in ("vine", "vine-overlay"))
    shaders.install_files(vine)
    assert [e.name for e in shaders.needed_by(overlay)] == ["vine"]
    assert shaders.needed_by(vine) == []


@pytest.mark.gtk
def test_uninstalling_a_companion_names_the_effect_that_needs_it(env: Path, monkeypatch):
    from umbrielmod.pages import shaders as module

    page, install = shaders_page(monkeypatch, [True, True])
    install(next(e for e in shaders.scan(env) if e.rel.name == "vine"))
    bodies = []

    class Dialog:
        def __init__(self, **kw):
            bodies.append(kw["body"])

        def __getattr__(self, _name):
            return lambda *_args: None

    monkeypatch.setattr(module.Adw, "AlertDialog", Dialog)
    module.ShadersPage.uninstall(page, next(e for e in shaders.scan(env) if e.rel.name == "vine-overlay"))
    assert "• Vine" in bodies[0]


@pytest.mark.parametrize("text", [
    'effects = 5\nanimation = "x"\nwindow_rule = 3\noutput = [1]\n',
    '[effects]\nborder = ["vine"]\npool = "x"\n[animation]\nwindow_open = { effect = ["vine"] }\n',
    'window_rule = [1, "x", { border_effect = ["vine"] }]\n[output]\n"DP-1" = { screen_effect = { a = 1 } }\n',
    '[effects.pool.a]\nchoose = "vine"\n[effects.pool.b]\nchoose = [["vine"], 1]\n',
    '[effects]\npreset = [1]\n',
    '[effects.preset.vine]\nkind = ["border"]\n',
])
def test_values_of_a_wrong_type_select_nothing(env: Path, text):
    path = env.parent / "cfg" / "umbriel" / "config.toml"
    path.write_text(text)
    cfg = cfgmod.Config()
    assert cfg.main.error is None
    assert shaders.references(cfg, {"vine"}) == [] and shaders.clear_references(cfg, {"vine"}) == 0
    shaders.suggestions_for(cfg, "border")
    assert cfg.main.as_string() == text


@pytest.mark.parametrize("files, kept", [('"a.toml"', ["a.toml"]), ("[1]", [1]), ("5", [])])
def test_includes_of_a_wrong_type(env: Path, files, kept):
    path = env.parent / "cfg" / "umbriel" / "config.toml"
    path.write_text(f"[include]\nfiles = {files}\n")
    eff = next(e for e in shaders.scan(env) if e.rel.name == "vine")
    shaders.install_files(eff)
    cfg = cfgmod.Config()
    shaders.remove_include(cfg, eff)
    assert not cfg.dirty
    shaders.add_include(cfg, eff)
    assert cfg.main.get(("include", "files")) == [*kept, "shaders/community/border/vine/effect.toml"]
    shaders.remove_include(cfg, eff)
    assert (cfg.main.get(("include", "files")) or []) == kept


def test_a_preset_of_a_wrong_kind_does_not_break_the_catalogue(env: Path):
    (env / "border" / "vine" / "effect.toml").write_text('[effects.preset.vine]\nkind = ["border"]\nshader = 5\n')
    assert "vine" in {e.name for e in shaders.scan(env)}
