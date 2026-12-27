"""Shaders and colour profiles named relative to an included file outside the config directory
(community effects in the Nix store, say) are found from the copy that is validated and from the
copy the Test Drive starts with."""

import tomllib
from pathlib import Path

import pytest

from umbrielmod import umbriel
from umbrielmod.config import Config

EFFECT = '[effects.preset.glass]\nkind = "animation"\nshader = "shader.glsl"\n'


@pytest.fixture
def setup(tmp_path):
    store = tmp_path / "store" / "glass"
    store.mkdir(parents=True)
    (store / "effect.toml").write_text(EFFECT)
    (store / "shader.glsl").write_text("// glass")
    (store / "panel.icc").write_text("icc")
    cfg = tmp_path / "umbriel"
    cfg.mkdir()
    (cfg / "own.glsl").write_text("// own")
    (cfg / "config.toml").write_text(f'[include]\nfiles = ["{store}/effect.toml"]\n')
    return cfg, store


def _checked(cfg: Path, monkeypatch, overrides=None) -> dict[str, dict]:
    """Every TOML file of the validated copy that has a shader or profile, with the texts they lead to."""
    seen = {}

    def check(path: str) -> umbriel.Validation:
        top = Path(path).parent.parent
        for f in top.rglob("*.toml"):
            data = tomllib.loads(f.read_text())
            named = [p.get("shader") for p in data.get("effects", {}).get("preset", {}).values()]
            named += [o.get("color_profile") for o in data.get("output", {}).values()]
            for value in filter(None, named):
                target = f.parent / value  # an absolute value replaces the directory
                seen[f.name] = seen.get(f.name, []) + [target.read_text() if target.is_file() else value]
        return umbriel.Validation()

    monkeypatch.setattr(umbriel, "check", check)
    Config(cfg / "config.toml").check(overrides)
    return seen


def test_a_shader_next_to_an_included_file_is_found(setup, monkeypatch):
    cfg, _store = setup
    assert _checked(cfg, monkeypatch) == {"effect.toml": ["// glass"]}


def test_a_missing_shader_is_reported_with_its_real_path(setup, monkeypatch):
    cfg, store = setup
    (store / "shader.glsl").unlink()
    assert _checked(cfg, monkeypatch) == {"effect.toml": [str(store / "shader.glsl")]}


def test_a_colour_profile_is_found_and_keywords_stay(setup, monkeypatch):
    cfg, store = setup
    (store / "effect.toml").write_text('[output.A]\ncolor_profile = "panel.icc"\n\n[output.B]\ncolor_profile = "edid"\n')
    assert _checked(cfg, monkeypatch) == {"effect.toml": ["icc", "edid"]}


def test_paths_leaving_the_config_directory_and_paths_inside_it(setup, monkeypatch):
    cfg, _store = setup
    (cfg / "config.toml").write_text('[effects.preset.a]\nshader = "../store/glass/shader.glsl"\n\n'
                                     '[effects.preset.b]\nshader = "own.glsl"\n')
    assert _checked(cfg, monkeypatch) == {"config.toml": ["// glass", "// own"]}


def test_an_outside_file_naming_a_shader_in_the_config_directory_sees_its_edits(setup, monkeypatch):
    cfg, store = setup
    (store / "effect.toml").write_text(f'[effects.preset.glass]\nshader = "{cfg}/own.glsl"\n')
    assert _checked(cfg, monkeypatch, {cfg / "own.glsl": "// edited"}) == {"effect.toml": ["// edited"]}


@pytest.mark.parametrize("text", ['effects = 1\n', '[effects]\npreset = 1\n', '[effects.preset]\nx = 1\n',
                                  '[effects.preset.x]\nshader = 1\n', 'output = []\n', '[output]\nx = 1\n'])
def test_wrong_types_are_left_to_the_validator(setup, monkeypatch, text):
    cfg, store = setup
    (store / "effect.toml").write_text(text)
    called = []
    monkeypatch.setattr(umbriel, "check", lambda path: called.append(path) or umbriel.Validation())
    Config(cfg / "config.toml").check()
    assert called


def test_the_test_drive_copy_finds_the_shader(setup, tmp_path):
    cfg, _store = setup
    main = Config(cfg / "config.toml").copy_to(tmp_path / "copy")
    effect = Path(tomllib.loads(main.read_text())["include"]["files"][0])
    shader = tomllib.loads(effect.read_text())["effects"]["preset"]["glass"]["shader"]
    assert effect.is_relative_to(tmp_path / "copy") and (effect.parent / shader).read_text() == "// glass"
