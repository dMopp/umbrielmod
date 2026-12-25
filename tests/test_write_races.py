"""Another program saves a configuration file while UmbrielMod writes it: neither text is lost.

One case of each kind, with the real renameat2.
"""

from __future__ import annotations

import errno
import os

import pytest

from umbrielmod import config, profiles, umbriel
from umbrielmod.config import Config

OLD = "[layout]\ngap = 4\n"
THEIRS = "# typed by hand\n[layout]\ngap = 5\n"


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch):
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation())


@pytest.fixture
def main(tmp_path):
    path = tmp_path / "conf" / "config.toml"
    path.parent.mkdir()
    path.write_text(OLD)
    return path


def backups() -> list[str]:
    return [f.read_text() for _when, f, _orig in config.list_backups()]


def before_rename(monkeypatch, action):
    """Run ``action`` once, right before the first file is put in its place."""
    real, todo = config._renameat2, [action]

    def rename(old, new, flags):
        if todo:
            todo.pop()()
        real(old, new, flags)

    monkeypatch.setattr(config, "_renameat2", rename)


def leftovers(path):
    return [f.name for f in path.parent.iterdir() if f.name.endswith(".umbrielmod")]


def test_a_text_saved_between_backup_and_replacement_is_backed_up(main, monkeypatch):
    cfg = Config(main)
    cfg.main.set(("layout", "gap"), 8)
    before_rename(monkeypatch, lambda: main.write_text(THEIRS))
    assert cfg.save().ok
    assert main.read_text() == "[layout]\ngap = 8\n"
    assert sorted(backups()) == sorted([OLD, THEIRS])
    assert {orig for _when, _f, orig in config.list_backups()} == {main}
    assert not leftovers(main)


def test_a_file_that_appears_meanwhile_is_backed_up(main, monkeypatch):
    new = main.with_name("new.toml")
    before_rename(monkeypatch, lambda: new.write_text(THEIRS))
    config.write_with_backup(new, OLD, config.backup_stamp())
    assert new.read_text() == OLD and backups() == [THEIRS] and not leftovers(main)


def test_a_file_that_disappears_meanwhile_is_written(main, monkeypatch):
    before_rename(monkeypatch, main.unlink)
    config.write_with_backup(main, "a = 1\n", config.backup_stamp())
    assert main.read_text() == "a = 1\n" and backups() == [OLD] and not leftovers(main)


def test_a_displaced_text_that_cannot_be_backed_up_comes_back(main, monkeypatch):
    before_rename(monkeypatch, lambda: main.write_text(THEIRS))
    real = config.backup_file

    def full(path, stamp=None, keep=50, source=None):
        if source is not None:
            raise OSError(errno.ENOSPC, "no space left")
        return real(path, stamp, keep)

    monkeypatch.setattr(config, "backup_file", full)
    cfg = Config(main)
    cfg.main.set(("layout", "gap"), 8)
    result = cfg.save()
    assert not result.ok and result.reason == "error" and "no space left" in result.message
    assert main.read_text() == THEIRS and not leftovers(main)


@pytest.mark.parametrize("code", [errno.ENOSYS, errno.EINVAL, errno.ENOTSUP])
def test_file_systems_that_cannot_exchange_files(main, monkeypatch, code):
    def unsupported(old, new, flags):
        if flags == config._RENAME_EXCHANGE and not os.path.exists(new):
            raise FileNotFoundError(errno.ENOENT, "the kernel looks for the files first")
        raise OSError(code, "not supported")

    monkeypatch.setattr(config, "_renameat2", unsupported)
    config.write_with_backup(main, "a = 1\n", config.backup_stamp())
    config.write_with_backup(main.with_name("new.toml"), "b = 1\n", config.backup_stamp())
    assert main.read_text() == "a = 1\n" and main.with_name("new.toml").read_text() == "b = 1\n"
    assert backups() == [OLD] and not leftovers(main)


def test_backups_of_one_save_survive_a_clock_that_was_set_back(main):
    store = config.backup_dir()
    store.mkdir(parents=True)
    name = config._backup_name(main)
    for n in range(50):
        (store / f"29990101-000000-{n:06d}__{name}").write_text("later")
    stamp = config.backup_stamp()
    first = config.backup_file(main, stamp)
    main.write_text(THEIRS)
    second = config.backup_file(main, stamp)
    assert first.read_text() == OLD and second.read_text() == THEIRS


def test_saving_a_shader_leaves_the_main_file_alone(main):
    shader = main.with_name("effect.frag")
    shader.write_text("old")
    cfg = Config(main)
    cfg.set_raw(shader, "new")
    main.write_text(THEIRS)
    before = main.stat()
    assert cfg.save().ok  # nothing of the main file is overwritten: no conflict
    after = main.stat()
    assert shader.read_text() == "new" and main.read_text() == THEIRS
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_saving_a_shader_works_with_a_read_only_main_file(main):
    shader = main.with_name("effect.frag")
    shader.write_text("old")
    main.chmod(0o444)
    before = main.stat().st_mtime_ns
    cfg = Config(main)
    cfg.set_raw(shader, "new")
    result = cfg.save()
    assert result.ok, result.message
    assert main.read_text() == OLD and main.stat().st_mtime_ns > before  # Umbriel 1.0 and later watch for that, too


def failing_profile(main, monkeypatch, meanwhile):
    """Load a profile whose last file cannot be written; ``meanwhile`` runs before that."""
    binds = main.with_name("binds.toml")
    binds.write_text("a = 1\n")
    main.write_text('[include]\nfiles = ["binds.toml"]\n')
    cfg = Config(main)
    cfg.set_unlocked(cfg.file_for(binds), True)
    profile = profiles.Profile("Other", files=[
        profiles.ProfileFile("config.toml", '[include]\nfiles = ["binds.toml", "extra.toml"]\n', main=True),
        profiles.ProfileFile("binds.toml", "a = 2\n"),
        profiles.ProfileFile("extra.toml", "b = 1\n")])
    plan = profiles.plan(cfg, profile)
    assert plan.writes[-1].real == main
    real = profiles.write_with_backup

    def write(path, text, stamp, own=None):
        if path == main:
            meanwhile()
            raise OSError(errno.ENOSPC, "no space left")
        return real(path, text, stamp, own)

    monkeypatch.setattr(profiles, "write_with_backup", write)
    result = profiles.apply(cfg, plan)
    assert not result.ok and "no space left" in result.message
    return binds, main.with_name("extra.toml"), result


def test_a_failed_profile_leaves_what_another_program_wrote_since(main, monkeypatch):
    def meanwhile():
        main.with_name("binds.toml").write_text(THEIRS)
        main.with_name("extra.toml").write_text(THEIRS)

    binds, extra, result = failing_profile(main, monkeypatch, meanwhile)
    assert binds.read_text() == THEIRS and extra.read_text() == THEIRS
    assert str(binds) in result.message and str(extra) in result.message


def test_a_failed_profile_puts_back_its_own_changes(main, monkeypatch):
    binds, extra, result = failing_profile(main, monkeypatch, lambda: None)
    assert binds.read_text() == "a = 1\n" and not extra.exists()
    assert str(binds) not in result.message
    assert "a = 2\n" not in backups()  # what UmbrielMod wrote itself needs none


def test_removing_a_file_keeps_what_another_program_wrote(main):
    config.remove_with_backup(main, b"ours", config.backup_stamp())
    assert not main.exists() and backups() == [OLD] and not leftovers(main)
    assert os.listdir(main.parent) == []
