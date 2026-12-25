"""Profiles (5j): saving the configuration as a named state, loading one, import and export. No GTK."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import tarfile
import tomllib
from pathlib import Path

import pytest

from umbrielmod import config as cfgmod
from umbrielmod import profiles, umbriel
from umbrielmod.config import Config
from umbrielmod.profiles import Profile, ProfileError, ProfileExists, ProfileFile


@pytest.fixture(autouse=True)
def no_umbriel(monkeypatch):
    """Loading validates with `umbriel`, which CI and the Nix build do not have."""
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([], ""))


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


MAIN = '[include]\nfiles = ["noctalia.toml", "keybinds.toml"]\n\n[layout]\ngap = 4\n'
BINDS = '[keybinds]\n"Mod+A" = "spawn a" # keep me\n'
THEME = '[colors]\nbackground = "#000000FF"\n'


def make(tmp_path: Path, main: str = MAIN) -> Config:
    conf = tmp_path / "conf"
    write(conf / "noctalia.toml", THEME)
    write(conf / "keybinds.toml", BINDS)
    cfg = Config(write(conf / "config.toml", main))
    cfg.set_unlocked(by_name(cfg, "keybinds.toml"), True)
    return cfg


def by_name(cfg: Config, name: str):
    return next(f for f in cfg.files if f.path.name == name)


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- names


def test_names_and_slugs():
    assert profiles.check_name("  Gaming  ") == "Gaming"
    for bad in ("", "   ", "x" * 65, "a\nb"):
        with pytest.raises(ProfileError):
            profiles.check_name(bad)
    assert profiles.slugify("Büro – Abend!") == "buro-abend"
    assert profiles.slugify("…") == "profile"


# --------------------------------------------------------------------------- saving


def test_snapshot_holds_main_and_unlocked_includes_only(tmp_path):
    cfg = make(tmp_path)
    files, skipped = profiles.snapshot(cfg)
    assert [(f.path, f.main) for f in files] == [("config.toml", True), ("keybinds.toml", False)]
    assert skipped == []  # noctalia.toml is not unlocked: never part of a profile


def test_snapshot_reads_the_disk_not_unsaved_edits(tmp_path):
    cfg = make(tmp_path)
    cfg.main.set(("layout", "gap"), 9)
    files, _ = profiles.snapshot(cfg)
    assert "gap = 4" in files[0].text


def test_snapshot_leaves_out_files_outside_and_read_only_ones(tmp_path):
    other = write(tmp_path / "elsewhere" / "extra.toml", "[decoration]\nrounding = 3\n")
    ro = write(tmp_path / "conf" / "ro" / "locked.toml", "[misc]\nx = 1\n")
    main = MAIN.replace('"keybinds.toml"]', f'"keybinds.toml", "{other}", "ro/locked.toml"]')
    cfg = make(tmp_path, main)
    cfg.set_unlocked(by_name(cfg, "extra.toml"), True)
    cfg.set_unlocked(by_name(cfg, "locked.toml"), True)
    ro.parent.chmod(0o555)
    try:
        files, skipped = profiles.snapshot(cfg)
    finally:
        ro.parent.chmod(0o755)
    assert [f.path for f in files] == ["config.toml", "keybinds.toml"]
    assert skipped == [other]


def test_save_list_rename_delete(tmp_path):
    cfg = make(tmp_path)
    p = profiles.save_current(cfg, "Gaming", description="low latency")
    assert p.dir == profiles.profiles_dir() / "gaming"
    manifest = tomllib.loads(text(p.dir / "profile.toml"))
    assert manifest["format"] == 1 and manifest["name"] == "Gaming" and len(manifest["files"]) == 2
    assert text(p.dir / "files" / "keybinds.toml") == BINDS
    with pytest.raises(ProfileExists):
        profiles.save_current(cfg, "gaming")  # names are compared without case
    profiles.save_current(cfg, "Work")
    found, broken = profiles.list_profiles()
    assert {x.name for x in found} == {"Gaming", "Work"} and broken == []
    with pytest.raises(ProfileExists):
        profiles.rename(profiles.find("Work"), "GAMING")
    profiles.rename(profiles.find("Work"), "Office")
    assert profiles.find("Office").slug == "work"
    profiles.delete(profiles.find("Office"))
    assert [x.name for x in profiles.list_profiles()[0]] == ["Gaming"]


def test_overwrite_replaces_the_profile(tmp_path):
    cfg = make(tmp_path)
    profiles.save_current(cfg, "Gaming")
    write(cfg.main.path, MAIN.replace("gap = 4", "gap = 8"))
    cfg.reload()
    p = profiles.save_current(cfg, "Gaming", overwrite=True)
    assert p.slug == "gaming" and "gap = 8" in profiles.load("gaming").main.text
    assert len(profiles.list_profiles()[0]) == 1


def test_broken_profile_directories_are_reported(tmp_path):
    write(profiles.profiles_dir() / "junk" / "profile.toml", "format = 1\n")
    found, broken = profiles.list_profiles()
    assert found == [] and broken[0][0] == "junk"


# --------------------------------------------------------------------------- loading


def test_load_writes_files_backs_up_and_keeps_the_old_state(tmp_path):
    cfg = make(tmp_path)
    profiles.save_current(cfg, "Old")
    write(cfg.main.path, MAIN.replace("gap = 4", "gap = 12"))
    write(by_name(cfg, "keybinds.toml").path, '[keybinds]\n"Mod+B" = "spawn b"\n')
    write(by_name(cfg, "noctalia.toml").path, THEME.replace("000000", "111111"))  # not in the profile
    cfg.reload()
    p = profiles.find("Old")
    plan = profiles.plan(cfg, p)
    assert [w.label for w in plan.writes] == ["keybinds.toml", "config.toml"]  # main file last
    result = profiles.apply(cfg, plan)
    assert result.ok, result.message
    assert "gap = 4" in text(cfg.main.path) and text(by_name(cfg, "keybinds.toml").path) == BINDS
    assert "111111" in text(by_name(cfg, "noctalia.toml").path)  # unknown to the profile: left alone
    assert cfg.main.get(("layout", "gap")) == 4  # reloaded
    backups = {orig.name for _when, _f, orig in cfgmod.list_backups()}
    assert backups == {"config.toml", "keybinds.toml"}
    autos = [x for x in profiles.list_profiles()[0] if x.automatic]
    assert len(autos) == 1 and autos[0].name.startswith("Before switching to Old (")
    assert "gap = 12" in autos[0].main.text
    assert profiles.plan(cfg, p).empty


def test_load_creates_files_the_profile_has(tmp_path):
    cfg = make(tmp_path)
    p = Profile("New", [ProfileFile("config.toml", MAIN.replace('"keybinds.toml"]', '"keybinds.toml", "sub/x.toml"]'),
                                    True),
                        ProfileFile("sub/x.toml", "[misc]\nx = 1\n")])
    plan = profiles.plan(cfg, p)
    assert [w.old for w in plan.writes] == [None, MAIN]
    assert profiles.apply(cfg, plan).ok
    assert text(cfg.dir / "sub" / "x.toml") == "[misc]\nx = 1\n"
    new = by_name(cfg, "x.toml")
    assert cfg.editable(new)  # unlocked: the next profile keeps it
    assert [f.path for f in profiles.snapshot(cfg)[0]] == ["config.toml", "keybinds.toml", "sub/x.toml"]


def test_linked_include_round_trips(tmp_path):
    """An unlocked include that is a link to a file elsewhere (dotfiles) is saved and loaded through the link."""
    dotfiles = write(tmp_path / "dotfiles" / "keybinds.toml", BINDS)
    conf = tmp_path / "conf"
    write(conf / "noctalia.toml", THEME)
    conf.joinpath("keybinds.toml").symlink_to(dotfiles)
    cfg = Config(write(conf / "config.toml", MAIN))
    cfg.set_unlocked(by_name(cfg, "keybinds.toml"), True)
    p = profiles.save_current(cfg, "Dots")
    assert [f.path for f in p.files] == ["config.toml", "keybinds.toml"]
    write(dotfiles, "# changed\n")
    cfg.reload()
    assert profiles.apply(cfg, profiles.plan(cfg, p)).ok
    assert text(dotfiles) == BINDS and (conf / "keybinds.toml").is_symlink()


def test_load_never_writes_locked_or_unknown_files(tmp_path):
    """Another program's file (locked noctalia.toml) or a file the configuration does not edit stays untouched,
    whatever an imported profile holds."""
    cfg = make(tmp_path)
    write(cfg.dir / "stray.toml", "a = 1\n")
    for rel in ("noctalia.toml", "stray.toml"):
        with pytest.raises(ProfileError, match="noctalia.toml|stray.toml"):
            profiles.plan(cfg, Profile("P", [ProfileFile("config.toml", MAIN, True), ProfileFile(rel, "x = 2\n")]))
    assert text(cfg.dir / "noctalia.toml") == THEME and text(cfg.dir / "stray.toml") == "a = 1\n"


def test_load_goes_to_the_configurations_main_file_whatever_its_name(tmp_path):
    conf = tmp_path / "conf"
    cfg = Config(write(conf / "umbriel.toml", "[layout]\ngap = 1\n"))
    p = Profile("P", [ProfileFile("config.toml", "[layout]\ngap = 2\n", True)])
    assert profiles.apply(cfg, profiles.plan(cfg, p)).ok
    assert "gap = 2" in text(conf / "umbriel.toml") and not (conf / "config.toml").exists()


def test_validation_sees_the_profile(tmp_path, monkeypatch):
    cfg = make(tmp_path)
    seen = []

    def check(path):
        seen.append(Path(path).read_text(encoding="utf-8"))
        return umbriel.Validation([umbriel.Diagnostic("error", "bad gap", path, 6)], "")

    monkeypatch.setattr(umbriel, "check", check)
    p = Profile("P", [ProfileFile("config.toml", MAIN.replace("gap = 4", "gap = -1"), True)])
    result = profiles.apply(cfg, profiles.plan(cfg, p))
    assert result.reason == "invalid" and "gap = -1" in seen[0]
    assert text(cfg.main.path) == MAIN  # nothing written
    assert profiles.list_profiles()[0] == []  # and no automatic profile


def test_warnings_need_consent(tmp_path, monkeypatch):
    cfg = make(tmp_path)
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([umbriel.Diagnostic("warning", "w")], ""))
    plan = profiles.plan(cfg, Profile("P", [ProfileFile("config.toml", MAIN + "\n# x\n", True)]))
    assert profiles.apply(cfg, plan).reason == "warnings"
    assert profiles.apply(cfg, plan, accept_warnings=True).ok


def test_unsaved_edits_and_changes_since_the_plan_refuse(tmp_path):
    cfg = make(tmp_path)
    plan = profiles.plan(cfg, Profile("P", [ProfileFile("config.toml", MAIN + "\n# x\n", True)]))
    cfg.main.set(("layout", "gap"), 9)
    assert profiles.apply(cfg, plan).reason == "dirty"
    cfg.reload()
    write(cfg.main.path, MAIN + "\n# changed meanwhile\n")
    assert profiles.apply(cfg, plan).reason == "conflict"


def test_a_failed_write_puts_back_what_was_written(tmp_path, monkeypatch):
    cfg = make(tmp_path)
    p = Profile("P", [ProfileFile("config.toml", MAIN + "\n# x\n", True), ProfileFile("keybinds.toml", "# y\n"),
                      ProfileFile("new.toml", "# z\n")])
    plan = profiles.plan(cfg, p)
    real = cfgmod.write_with_backup
    calls = []

    def flaky(path, data, *rest):
        calls.append(path)
        if len(calls) == 3:  # the main file, after both includes
            raise OSError("disk full")
        return real(path, data, *rest)

    monkeypatch.setattr(profiles, "write_with_backup", flaky)
    result = profiles.apply(cfg, plan)
    assert result.reason == "error" and "disk full" in result.message
    assert text(cfg.main.path) == MAIN and text(by_name(cfg, "keybinds.toml").path) == BINDS
    assert not (cfg.dir / "new.toml").exists()


def test_plan_never_leaves_the_config_directory(tmp_path):
    cfg = make(tmp_path)
    outside = write(tmp_path / "secret.toml", "x = 1\n")
    os.symlink(outside, cfg.dir / "link.toml")
    for rel in ("link.toml", "../secret.toml", "/etc/x.toml"):
        with pytest.raises(ProfileError):
            profiles.plan(cfg, Profile("P", [ProfileFile("config.toml", MAIN, True), ProfileFile(rel, "x = 2\n")]))
    assert text(outside) == "x = 1\n"
    with pytest.raises(ProfileError):  # a second file over the main file
        profiles.plan(cfg, Profile("P", [ProfileFile("main.toml", MAIN, True), ProfileFile("config.toml", "")]))


def test_read_only_main_file_offers_an_own_copy(tmp_path):
    store = tmp_path / "store"
    target = write(store / "config.toml", MAIN)
    store.chmod(0o555)
    try:
        conf = tmp_path / "conf"
        conf.mkdir()
        os.symlink(target, conf / "config.toml")
        cfg = Config(conf / "config.toml")
        assert profiles.blocker(cfg) is None  # an own copy is possible
        plan = profiles.plan(cfg, Profile("P", [ProfileFile("config.toml", "[layout]\ngap = 2\n", True)]))
        result = profiles.apply(cfg, plan)
        assert result.reason == "blocked" and result.own_copy == [cfg.main]
        cfg.make_own_copy(cfg.main)
        assert profiles.apply(cfg, profiles.plan(cfg, plan.profile)).ok
        assert not os.path.islink(conf / "config.toml") and text(target) == MAIN
        conf.chmod(0o555)  # now nothing can be written
        cfg2 = Config(conf / "config.toml")
        assert profiles.blocker(cfg2) is not None
    finally:
        store.chmod(0o755)
        (tmp_path / "conf").chmod(0o755)


def test_loading_an_old_automatic_profile_keeps_it(tmp_path):
    cfg = make(tmp_path)
    for i in range(profiles.AUTO_KEEP):
        write(cfg.main.path, MAIN.replace("gap = 4", f"gap = {i}"))
        cfg.reload()
        profiles.save_current(cfg, f"Before {i}", automatic=True)
    oldest = profiles.list_profiles()[0][-1]
    assert oldest.automatic and "gap = 0" in oldest.main.text
    assert profiles.apply(cfg, profiles.plan(cfg, oldest)).ok
    assert profiles.find(oldest.name) is not None  # not pruned while it is the one loaded
    assert "gap = 0" in text(cfg.main.path)


def test_automatic_profiles_are_pruned(tmp_path):
    cfg = make(tmp_path)
    for i in range(profiles.AUTO_KEEP + 2):
        profiles.save_current(cfg, f"Before {i}", automatic=True)
    profiles.save_current(cfg, "Mine")
    found = profiles.list_profiles()[0]
    assert sum(p.automatic for p in found) == profiles.AUTO_KEEP and profiles.find("Mine") is not None


# --------------------------------------------------------------------------- export and import


def test_export_import_roundtrip(tmp_path):
    cfg = make(tmp_path)
    p = profiles.save_current(cfg, "Gaming")
    archive = profiles.export(p, tmp_path / ("gaming" + profiles.EXTENSION))
    with tarfile.open(archive) as tar:
        assert sorted(tar.getnames()) == ["files/config.toml", "files/keybinds.toml", "profile.toml"]
        assert all(m.uid == 0 and m.mtime == 0 for m in tar.getmembers())
    with pytest.raises(ProfileExists):
        profiles.import_source(archive)
    q = profiles.import_source(archive, name="Gaming (imported)")
    assert q.imported and [f.text for f in q.files] == [f.text for f in p.files]
    again = profiles.export(q, tmp_path / "again.tar.gz")
    with tarfile.open(again) as tar:  # where a profile came from is not exported
        assert "imported" not in tomllib.loads(tar.extractfile("profile.toml").read().decode())
    assert profiles.import_source(p.dir, name="From folder").files[1].text == BINDS


def tar_with(path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for info, data in members:
            if data is not None:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            else:
                tar.addfile(info)
    return path


def manifest(*files: tuple[str, bytes, bool], **extra) -> bytes:
    lines = [f"format = {extra.get('format', 1)}", 'name = "X"']
    for rel, data, main in files:
        lines += ["[[files]]", f'path = "{rel}"', f"main = {'true' if main else 'false'}",
                  f'sha256 = "{hashlib.sha256(data).hexdigest()}"']
    return "\n".join(lines).encode() + b"\n"


def info(name: str, kind=tarfile.REGTYPE, **kw) -> tarfile.TarInfo:
    i = tarfile.TarInfo(name)
    i.type = kind
    for k, v in kw.items():
        setattr(i, k, v)
    return i


GOOD = b"[layout]\ngap = 1\n"


@pytest.mark.parametrize("members, message", [
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True))), (info("files/config.toml", tarfile.SYMTYPE,
      linkname="/etc/passwd"), None)], "link"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True))), (info("files/x", tarfile.LNKTYPE,
      linkname="profile.toml"), None)], "link"),
    ([(info("../profile.toml"), manifest(("config.toml", GOOD, True)))], "unsafe"),
    ([(info("/profile.toml"), manifest(("config.toml", GOOD, True)))], "unsafe"),
    ([(info("files/config.toml"), GOOD)], "missing"),
    ([(info("profile.toml"), manifest(("config.toml", b"other", True))), (info("files/config.toml"), GOOD)],
     "checksum"),
    ([(info("profile.toml"), manifest(("config.toml", b"[x", True))), (info("files/config.toml"), b"[x")],
     "not valid TOML"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True))), (info("files/config.toml"), GOOD),
      (info("files/extra.toml"), GOOD)], "does not list"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True))), (info("files/config.toml"), GOOD),
      (info("evil.sh"), b"rm -rf ~")], "unexpected"),
    ([(info("profile.toml"), manifest(("../x.toml", GOOD, True))), (info("files/../x.toml"), GOOD)], "unsafe"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True), format=99)), (info("files/config.toml"), GOOD)],
     "newer"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, False))), (info("files/config.toml"), GOOD)],
     "exactly one main"),
    ([(info("profile.toml"), manifest(("run.sh", GOOD, True))), (info("files/run.sh"), GOOD)], "Only TOML"),
    ([(info("profile.toml"), manifest(("config.toml", GOOD, True))),
      (info("files/config.toml"), b"#" * (profiles.MAX_FILE_BYTES + 1))], "larger"),
])
def test_import_refuses_unsafe_or_broken_archives(tmp_path, members, message):
    archive = tar_with(tmp_path / "p.tar.gz", members)
    with pytest.raises(ProfileError, match=message):
        profiles.import_source(archive)
    assert profiles.list_profiles() == ([], [])


def test_import_refuses_too_many_entries_and_big_files(tmp_path):
    many = [(info(f"files/d{i}/"), None) for i in range(profiles.MAX_MEMBERS + 1)]
    for m, _ in many:
        m.type = tarfile.DIRTYPE
    with pytest.raises(ProfileError, match="too many"):
        profiles.read_source(tar_with(tmp_path / "many.tar.gz", many))
    big = tmp_path / "big.tar.gz"
    big.write_bytes(os.urandom(profiles.MAX_ARCHIVE_BYTES + 1))
    with pytest.raises(ProfileError, match="larger"):
        profiles.read_source(big)
    junk = write(tmp_path / "junk.tar.gz", "not an archive")
    with pytest.raises(ProfileError, match="Not a valid"):
        profiles.read_source(junk)


def test_import_counts_what_an_archive_unpacks_to(tmp_path):
    """A gzip bomb in a long-name header (tarfile keeps it in memory) is stopped while it is read."""
    bomb = tmp_path / "bomb.tar.gz"
    with tarfile.open(bomb, "w:gz", format=tarfile.GNU_FORMAT) as tar:
        tar.addfile(info("files/" + "a" * (profiles.MAX_TOTAL_BYTES * 2) + ".toml", size=0), io.BytesIO(b""))
    assert bomb.stat().st_size < profiles.MAX_ARCHIVE_BYTES
    with pytest.raises(ProfileError, match="larger"):
        profiles.read_source(bomb)
    xz = tmp_path / "p.tar.xz"  # only plain and gzip-compressed tar
    with tarfile.open(xz, "w:xz") as tar:
        tar.addfile(info("profile.toml", size=0), io.BytesIO(b""))
    with pytest.raises(ProfileError, match="Not a valid"):
        profiles.read_source(xz)


def test_import_from_a_folder_refuses_links(tmp_path):
    cfg = make(tmp_path)
    p = profiles.save_current(cfg, "P")
    copy = tmp_path / "copy"
    shutil.copytree(p.dir, copy)
    (copy / "files" / "keybinds.toml").unlink()
    os.symlink(tmp_path / "conf" / "keybinds.toml", copy / "files" / "keybinds.toml")
    with pytest.raises(ProfileError, match="link"):
        profiles.read_source(copy)


def test_the_way_back_works_when_the_profile_includes_other_files(tmp_path):
    cfg = make(tmp_path)
    lone = Profile("Lone", [ProfileFile("config.toml", "[layout]\ngap = 1\n", True)])
    assert profiles.apply(cfg, profiles.plan(cfg, lone)).ok
    assert not cfg.includes()
    write(cfg.dir / "keybinds.toml", "# changed meanwhile\n")
    back = next(p for p in profiles.list_profiles()[0] if p.automatic)
    assert profiles.apply(cfg, profiles.plan(cfg, back)).ok
    assert text(cfg.main.path) == MAIN and text(cfg.dir / "keybinds.toml") == BINDS


def test_a_profile_that_cannot_be_loaded_is_not_stored(tmp_path):
    cfg = make(tmp_path)
    profiles.save_current(cfg, "Good")
    write(by_name(cfg, "keybinds.toml").path, "x = 1\n#" + "x" * profiles.MAX_FILE_BYTES)
    cfg.reload()
    for name in ("Good", "New"):
        with pytest.raises(ProfileError):
            profiles.save_current(cfg, name, overwrite=True)
    found, broken = profiles.list_profiles()
    assert [p.name for p in found] == ["Good"] and broken == [] and found[0].files[1].text == BINDS
    assert [p.name for p in profiles.profiles_dir().iterdir()] == ["good"]  # nothing half-written left
    # switching still works: the automatic profile holds what can be loaded, the rest is backed up
    assert profiles.apply(cfg, profiles.plan(cfg, found[0])).ok
    found, broken = profiles.list_profiles()
    assert broken == [] and len([p for p in found if p.automatic]) == 1


def test_a_profile_repairs_a_broken_main_file(tmp_path):
    cfg = make(tmp_path)
    good = profiles.save_current(cfg, "Good")
    write(cfg.main.path, "not toml [")
    cfg.reload()
    assert profiles.apply(cfg, profiles.plan(cfg, good)).ok and text(cfg.main.path) == MAIN
    assert profiles.list_profiles()[1] == []
    assert any(orig.name == "config.toml" for _when, _f, orig in cfgmod.list_backups())


def test_a_profile_brings_back_a_missing_optional_include(tmp_path):
    conf = tmp_path / "conf"
    write(conf / "extra.toml", THEME)
    cfg = Config(write(conf / "config.toml", '[include.optional]\nfiles = ["extra.toml"]\n'))
    cfg.set_unlocked(by_name(cfg, "extra.toml"), True)
    profile = profiles.save_current(cfg, "a")
    cfg.set_unlocked(by_name(cfg, "extra.toml"), False)
    (conf / "extra.toml").unlink()
    cfg = Config(conf / "config.toml")
    assert not by_name(cfg, "extra.toml").exists
    result = profiles.apply(cfg, profiles.plan(cfg, profile))
    assert result.ok, result.message
    assert text(conf / "extra.toml") == THEME


def test_a_missing_optional_include_does_not_lead_outside(tmp_path):
    conf = tmp_path / "conf"
    cfg = Config(write(conf / "config.toml", '[include.optional]\nfiles = ["extra.toml"]\n'))
    (conf / "extra.toml").symlink_to(tmp_path / "elsewhere.toml")
    cfg = Config(conf / "config.toml")
    profile = Profile("a", [ProfileFile("config.toml", text(conf / "config.toml"), True),
                            ProfileFile("extra.toml", THEME)])
    with pytest.raises(ProfileError):
        profiles.plan(cfg, profile)


DEEP = b"a = " + b"[" * 20000 + b"]" * 20000
BIG_INT = b"a = " + b"9" * 5000  # Python refuses to convert it


@pytest.mark.parametrize("content", [DEEP, BIG_INT], ids=["deep", "big"])
def test_toml_python_cannot_read_is_reported(tmp_path, content):
    archive = tar_with(tmp_path / "a.tar.gz", [
        (info("profile.toml"), manifest(("config.toml", content, True))), (info("files/config.toml"), content)])
    with pytest.raises(ProfileError):
        profiles.import_source(archive)
    archive = tar_with(tmp_path / "b.tar.gz", [(info("profile.toml"), content), (info("files/config.toml"), b"")])
    with pytest.raises(ProfileError):
        profiles.import_source(archive)
    assert not profiles._loadable(ProfileFile("config.toml", content.decode(), True))


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_an_unreadable_profile_is_listed_as_broken(tmp_path):
    cfg = make(tmp_path)
    profile = profiles.save_current(cfg, "a")
    secret = profile.dir / "files" / "config.toml"
    secret.chmod(0)
    good, broken = profiles.list_profiles()
    assert not good and len(broken) == 1
