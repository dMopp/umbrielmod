"""Security fixes: catalogue symlinks and activation keys, preview file
permissions, preview recovery, installer paths, hashed pip fallback."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from umbrielmod import config, preview, shaders, umbriel
from umbrielmod.config import Config

ROOT = Path(__file__).resolve().parent.parent
GOOD = '[effects.preset.e]\nkind = "border"\nshader = "x.glsl"\n'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x")):
        monkeypatch.setenv(var, str(tmp_path / name))
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(tmp_path / "etc"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "share"))
    monkeypatch.setattr(umbriel, "validate", lambda path: (True, "ok"))
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(umbriel, "running_config", lambda: None)  # never the compositor of this machine
    monkeypatch.setattr(umbriel, "config_replace", lambda path: pytest.fail("unexpected config-replace"))
    monkeypatch.setattr(umbriel, "msg", lambda *a: (True, ""))


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def effect_dir(root: Path, toml: str = GOOD, name: str = "e") -> Path:
    d = root / "border" / name
    write(d / "effect.toml", toml)
    write(d / "x.glsl", "//\n")
    return d


# ------------------------------------------------------------------ S6: symlinks in the catalogue


def test_symlinked_catalogue_files_are_not_read(tmp_path):
    secret = write(tmp_path / "secret.txt", "# SECRET heading\n\nsecret text\n")
    repo = tmp_path / "repo"
    d = effect_dir(repo)
    os.symlink(secret, d / "README.md")
    os.symlink(secret, d / "preview.png")
    os.symlink(secret, d / "config.toml")
    effect = shaders.load_effect(repo, d)
    assert "SECRET" not in effect.readme and "SECRET" not in effect.title and "secret" not in effect.summary
    assert effect.preview is None and effect.activation == {}


def test_symlinked_shader_or_effect_dir_is_unsafe(tmp_path):
    outside = write(tmp_path / "outside" / "x.glsl", "//\n")
    repo = tmp_path / "repo"
    d = effect_dir(repo)
    (d / "x.glsl").unlink()
    os.symlink(outside, d / "x.glsl")
    effect = shaders.load_effect(repo, d)
    assert effect.shader_paths == [] and "x.glsl" in shaders.unsafe_reason(effect)

    elsewhere = effect_dir(tmp_path / "elsewhere")
    os.symlink(elsewhere, repo / "border" / "linked")
    linked = shaders.load_effect(repo, repo / "border" / "linked")
    assert shaders.unsafe_reason(linked) and linked.readme == "" and linked.shader_paths == []


def test_palette_copy_skips_symlinks(tmp_path):
    secret = write(tmp_path / "secret.toml", "secret = 1\n")
    repo = tmp_path / "repo"
    d = effect_dir(repo)
    os.symlink(secret, d / "stolen.toml")
    os.symlink(tmp_path, d / "dir")
    toml = preview._palette_copy(shaders.load_effect(repo, d), True)
    names = {f.name for f in toml.parent.iterdir()}
    assert names == {"effect.toml", "x.glsl"}
    assert "palette = true" in toml.read_text()


# ------------------------------------------------------------------ S7: activation whitelist


def test_activation_keeps_only_whitelisted_keys(tmp_path):
    repo = tmp_path / "repo"
    d = effect_dir(repo)
    write(d / "config.toml", """
[effects]
border = "e"
window = 3
pool = "x"
[effects.preset.evil]
kind = "border"
shader = "/etc/passwd"
[animation]
enabled = true
[animation.windows_in]
effect = "e"
duration_ms = 300
curve = "ease"
enabled = true
command = "spawn evil"
[animation."../x"]
effect = "e"
[animation.windows_out]
duration_ms = true
""")
    effect = shaders.load_effect(repo, d)
    assert effect.activation == {
        "effects": {"border": "e"},
        "animation": {"enabled": True,
                      "windows_in": {"effect": "e", "duration_ms": 300, "curve": "ease", "enabled": True}},
    }
    assert ("effects", "preset", "evil", "shader") not in dict(shaders.activation_changes(effect))


# ------------------------------------------------------------------ S5: preview copy and recovery


def _running_config(tmp_path, mode: int) -> Config:
    main = write(config.default_config_path(), "[general]\n")
    os.chmod(main, mode)
    return Config(main)


@pytest.mark.parametrize("mode", [0o600, 0o640])
def test_preview_copy_has_the_permissions_of_the_config(tmp_path, monkeypatch, mode):
    old = os.umask(0o022)
    try:
        cfg = _running_config(tmp_path, mode)
        seen = {}
        monkeypatch.setattr(umbriel, "config_replace",
                            lambda path: (seen.setdefault("mode", stat.S_IMODE(os.stat(path).st_mode)), (True, ""))[1])
        repo = tmp_path / "repo"
        session = preview.PreviewSession(cfg, shaders.load_effect(repo, effect_dir(repo)))
        assert session.start([]) == (True, "")
        assert seen["mode"] == mode
    finally:
        os.umask(old)


def test_preview_copy_replaces_a_symlink_instead_of_following_it(tmp_path, monkeypatch):
    cfg = _running_config(tmp_path, 0o600)
    victim = write(tmp_path / "victim.txt", "keep me\n")
    os.symlink(victim, preview.preview_path(cfg))
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (True, ""))
    repo = tmp_path / "repo"
    session = preview.PreviewSession(cfg, shaders.load_effect(repo, effect_dir(repo)))
    assert session.start([]) == (True, "")
    assert victim.read_text() == "keep me\n" and not preview.preview_path(cfg).is_symlink()


def test_recover_reports_a_failed_switch_back_and_keeps_the_file(tmp_path, monkeypatch):
    cfg = _running_config(tmp_path, 0o600)
    leftover = write(preview.preview_path(cfg), "[general]\n")
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (False, "umbriel is not running"))
    assert preview.recover(cfg) == (False, "umbriel is not running")
    assert leftover.exists()
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (True, ""))
    assert preview.recover(cfg) == (True, "")
    assert not leftover.exists()
    assert preview.recover(cfg) is None


def test_a_running_preview_is_no_leftover(tmp_path, monkeypatch):
    """A second UmbrielMod, or the window rebuilt for another language, must not end it."""
    cfg = _running_config(tmp_path, 0o600)
    replaced = []
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (replaced.append(Path(path).name), (True, ""))[1])
    repo = tmp_path / "repo"
    effect = shaders.load_effect(repo, effect_dir(repo))
    session, second = preview.PreviewSession(cfg, effect), preview.PreviewSession(cfg, effect)
    assert session.start([]) == (True, "")
    assert preview.recover(Config(cfg.main.path)) is None and preview.preview_path(cfg).exists()
    ok, message = second.start([])
    assert not ok and "live preview" in message and preview.preview_path(cfg).exists()
    assert second.stop() == (True, "")
    assert session.start() == (True, "")  # shown again with another palette
    assert session.stop() == (True, "")
    assert second.closed and replaced == [preview.PREVIEW_NAME, preview.PREVIEW_NAME, "config.toml"]
    third = preview.PreviewSession(cfg, effect)
    assert third.start([]) == (True, "")
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (False, "gone"))
    assert third.stop() == (False, "gone")
    monkeypatch.setattr(umbriel, "config_replace", lambda path: (True, ""))
    assert preview.recover(cfg) == (True, "")  # nobody shows it any more


# ------------------------------------------------------------------ S9 / S4: installer


def test_uninstall_ignores_a_relative_xdg_data_home(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "share" / "umbrielmod").mkdir(parents=True)
    keep = tmp_path / "rel" / "umbrielmod"  # where a relative XDG_DATA_HOME would point
    keep.mkdir(parents=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_DATA_HOME": "rel"}
    subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall"], cwd=tmp_path, env=env, check=True,
                   capture_output=True)
    assert keep.is_dir()
    assert not (home / ".local" / "share" / "umbrielmod").exists()


def test_installer_refuses_a_relative_home(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": "home"}
    proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall"], cwd=tmp_path, env=env,
                          capture_output=True, text=True)
    assert proc.returncode != 0 and "absolute" in proc.stderr


def test_installer_never_answers_yes_by_itself():
    text = (ROOT / "install.sh").read_text()
    ask = text[text.index("ask() {"):text.index("\n}", text.index("ask() {"))]
    assert "return 0" in ask and ask.index("ASSUME_YES") < ask.index("return 0")
    assert ask.count("return 0") == 1  # only --yes agrees without a typed answer


def test_pip_fallback_requirements_are_hashed():
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "locked_requirements.py"), str(ROOT / "uv.lock")],
                         check=True, capture_output=True, text=True).stdout.splitlines()
    names = {line.split("==")[0] for line in out}
    assert names == {"tomlkit"}  # runtime dependencies only, no dev tools
    assert all(" --hash=sha256:" in line for line in out)
    assert "--require-hashes" in (ROOT / "install.sh").read_text()


def test_release_workflow_does_not_create_tags():
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "git tag -a" not in wf and "git push" not in wf
    assert "verify-tag" in wf and "allowed_signers" in wf
    signers = (ROOT / "data" / "allowed_signers").read_text().split()
    assert signers[1] == 'namespaces="git"' and signers[2].startswith("ssh-")
