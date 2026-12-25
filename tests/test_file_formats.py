"""Reading and writing a file keeps what the editor does not show: encoding, line ends, permissions."""

from __future__ import annotations

import os
import stat

import pytest

from umbrielmod import config, diffview, profiles, umbriel
from umbrielmod.config import Config, atomic_write

BOM = b"\xef\xbb\xbf"


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch):
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())
    monkeypatch.setattr(config.shutil, "which", lambda name: None)


@pytest.mark.parametrize("bom", [b"", BOM])
@pytest.mark.parametrize("end", [b"\n", b"\r\n"])
def test_saving_keeps_byte_order_mark_and_line_ends(tmp_path, bom, end):
    p = tmp_path / "config.toml"
    p.write_bytes(bom + b"[general]" + end + b"gaps = 1 # mine" + end)
    cfg = Config(p)
    assert cfg.main.error is None and not cfg.dirty and not cfg.changed_on_disk()
    cfg.main.set(("general", "gaps"), 2)
    assert diffview.pending(cfg).files[0].lines[-2:] == ["-gaps = 1 # mine", "+gaps = 2 # mine"]
    assert cfg.save().ok
    assert p.read_bytes() == bom + b"[general]" + end + b"gaps = 2 # mine" + end
    assert not cfg.dirty and not cfg.changed_on_disk()


def test_text_that_has_crlf_is_not_doubled(tmp_path):
    p = tmp_path / "a.toml"
    p.write_bytes(b"a = 1\r\n")
    atomic_write(p, "a = 2\r\nb = 3\n")
    assert p.read_bytes() == b"a = 2\r\nb = 3\r\n"


def test_a_profile_of_such_a_file_matches_it(tmp_path):
    p = tmp_path / "conf" / "config.toml"
    p.parent.mkdir()
    p.write_bytes(BOM + b"[general]\r\ngaps = 1\r\n")
    cfg = Config(p)
    profile = profiles.save_current(cfg, "a")
    assert profiles.plan(cfg, profile).empty
    cfg.main.set(("general", "gaps"), 2)
    assert cfg.save().ok
    assert profiles.apply(cfg, profiles.plan(cfg, profile)).ok
    assert p.read_bytes() == BOM + b"[general]\r\ngaps = 1\r\n"


def test_new_files_get_the_usual_permissions_and_existing_ones_keep_theirs(tmp_path):
    old = os.umask(0o027)
    try:
        atomic_write(tmp_path / "new.toml", "")
        kept = tmp_path / "kept.toml"
        kept.write_text("")
        kept.chmod(0o600)
        atomic_write(kept, "a = 1\n")
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "new.toml").stat().st_mode) == 0o640
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert not [f for f in tmp_path.iterdir() if f.name.endswith(".umbrielmod")]


def test_a_file_that_is_no_longer_utf8_is_a_conflict(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("[general]\ngaps = 1\n")
    cfg = Config(p)
    cfg.main.set(("general", "gaps"), 2)
    p.write_bytes(b"# \xe4\n[general]\ngaps = 3\n")
    result = cfg.save()
    assert result.reason == "conflict"
    assert p.read_bytes().startswith(b"# \xe4")
    assert cfg.save(overwrite_external=result.on_disk).ok
    assert not cfg.changed_on_disk()


def test_a_file_that_never_was_utf8_is_not_reported_as_changed(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes(b"# \xe4\n")
    cfg = Config(p)
    assert cfg.main.error and not cfg.changed_on_disk()


def test_loading_a_profile_does_not_overwrite_a_file_that_is_no_longer_utf8(tmp_path):
    p = tmp_path / "conf" / "config.toml"
    p.parent.mkdir()
    p.write_text("a = 1\n")
    cfg = Config(p)
    profile = profiles.save_current(cfg, "a")
    p.write_text("a = 2\n")
    cfg.reload()
    plan = profiles.plan(cfg, profile)
    p.write_bytes(b"# \xe4\n")
    assert profiles.apply(cfg, plan).reason == "conflict"
    assert p.read_bytes() == b"# \xe4\n"
