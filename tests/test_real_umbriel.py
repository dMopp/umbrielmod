"""Against the installed Umbriel, headless and isolated (``isolated_umbriel``); skipped without it.

``layout.gap`` tells which file it runs on: a live preview runs on a copy of the
configuration, so a change of the real file does not show until Umbriel is back on it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from umbrielmod import config, preview, shaders, umbriel
from umbrielmod.config import Config

EFFECT = '[effects.border.preset.glow]\nshader = "shader.glsl"\n'
SHADER = "vec4 effect(vec2 uv) { return vec4(1.0); }\n"

# another UmbrielMod: opens a live preview and keeps it until its input ends
OTHER = """
import sys
from pathlib import Path
from umbrielmod import preview, shaders
from umbrielmod.config import Config
root = Path(sys.argv[2])
session = preview.PreviewSession(Config(Path(sys.argv[1])), shaders.load_effect(root, root / "border" / "glow"))
print(session.start(), flush=True)
sys.stdin.read()
print(session.stop(), flush=True)
"""


@pytest.fixture
def main(isolated_umbriel, tmp_path):
    path = config.config_dir() / "config.toml"
    running = tmp_path / "config" / "umbriel" / "config.toml"  # what isolated_umbriel starts with
    if path != running:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(running.read_text())
        assert umbriel.config_replace(str(path))[0]
    return path


@pytest.fixture
def effect(tmp_path):
    folder = tmp_path / "effects" / "border" / "glow"
    folder.mkdir(parents=True)
    (folder / "effect.toml").write_text(EFFECT)
    (folder / "shader.glsl").write_text(SHADER)
    return folder


def gap() -> str:
    return subprocess.run(["umbriel", "config", "get", "layout.gap"], capture_output=True, text=True).stdout


def shows(value: int, within: float = 5) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        if str(value) in gap().split():
            return True
        time.sleep(0.05)
    return False


def set_gap(main: Path, value: int) -> None:
    cfg = Config(main)
    cfg.main.set(("layout", "gap"), value)
    assert cfg.save().ok


def test_umbriel_loads_a_saved_file(main):
    for value in (11, 12):
        set_gap(main, value)
        assert shows(value), gap()


@pytest.mark.parametrize("kind", ["file", "read-only file", "link to a read-only file"])
def test_umbriel_loads_the_configuration_again_after_a_shader_was_saved(main, tmp_path, kind):
    if kind != "file":
        main.chmod(0o444)
    if kind.startswith("link"):  # as Home Manager and the NixOS module leave it
        store = tmp_path / "store"
        store.mkdir()
        main.rename(store / "config.toml")
        main.symlink_to(store / "config.toml")
        store.chmod(0o555)
    shader = main.with_name("own.glsl")
    shader.write_text(SHADER)
    log = tmp_path / "umbriel.log"
    time.sleep(0.5)  # the watcher's own delay is 0.15 s
    before = log.read_text(errors="replace")
    cfg = Config(main)
    cfg.set_raw(shader, SHADER + "// new\n")
    assert cfg.save().ok
    end = time.monotonic() + 5
    while (new := log.read_text(errors="replace")[len(before):]) == "" and time.monotonic() < end:
        time.sleep(0.05)
    assert "config reloaded" in new, new


def other(main: Path, effect: Path) -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-c", OTHER, str(main), str(effect.parent.parent)], text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=Path(__file__).parent.parent)
    assert proc.stdout.readline() == "(True, '')\n"
    return proc


def test_a_live_preview_of_another_umbrielmod_is_left_alone(main, effect):
    cfg = Config(main)
    proc = other(main, effect)
    try:
        assert preview.recover(cfg) is None  # what a second window, or one in a new language, does first
        ok, message = preview.PreviewSession(cfg, shaders.load_effect(effect.parent.parent, effect)).start()
        assert not ok and "still open" in message
        set_gap(main, 21)
        assert not shows(21, within=1)  # Umbriel still runs on the preview
        out, _err = proc.communicate("", timeout=10)
        assert out == "(True, '')\n" and shows(21)
        assert not preview.preview_path(cfg).exists()
    finally:
        proc.kill()
        proc.wait()


def test_the_live_preview_of_a_crashed_umbrielmod_is_ended(main, effect):
    cfg = Config(main)
    proc = other(main, effect)
    proc.kill()
    proc.wait()
    set_gap(main, 22)
    assert not shows(22, within=1) and preview.preview_path(cfg).exists()
    assert preview.recover(cfg) == (True, "")
    assert shows(22) and not preview.preview_path(cfg).exists()
    assert os.listdir(main.parent).count(preview.PREVIEW_NAME) == 0
