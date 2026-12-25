"""Umbriel Test Drive backend: refs, build records, the config copy, the binary
switch and the build process with a fake `nix` (no test builds Umbriel)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from umbrielmod import config, schema, settings, testdrive, umbriel
from umbrielmod.testdrive import Build, Meta, Ref, TestDriveError

SHA = "0123456789abcdef0123456789abcdef01234567"
SHA2 = "fedcba9876543210fedcba9876543210fedcba98"


@pytest.fixture(autouse=True)
def _system_binary():
    """Every test starts and ends with the system Umbriel selected."""
    umbriel.leave_test_session()
    yield
    umbriel.leave_test_session()


# --------------------------------------------------------------------------- refs


@pytest.mark.parametrize("text, kind, name", [
    ("#753", "pr", "753"),
    ("753", "pr", "753"),
    (" #12 ", "pr", "12"),
    ("https://github.com/noctalia-dev/umbriel/pull/753", "pr", "753"),
    ("https://github.com/noctalia-dev/umbriel/pull/753/files", "pr", "753"),
    ("github.com/noctalia-dev/umbriel/commit/" + SHA, "commit", SHA),
    ("https://github.com/noctalia-dev/umbriel/tree/feat/blur", "branch", "feat/blur"),
    ("1A2B3C4", "commit", "1a2b3c4"),
    (SHA, "commit", SHA),
    ("1234567", "commit", "1234567"),  # seven digits: a short SHA, not a pull request
    ("main", "branch", "main"),
    ("fix/blur-region", "branch", "fix/blur-region"),
    ("cafe", "branch", "cafe"),  # too short for a SHA
])
def test_parse_ref(text, kind, name):
    assert testdrive.parse_ref(text) == Ref(kind, name)


@pytest.mark.parametrize("text", ["", "   ", "a b", "feat..x", "-x", "x.lock", "a:b", "~x", ".hidden",
                                  "https://github.com/noctalia-dev/umbriel/tree/a..b"])
def test_parse_ref_rejects(text):
    with pytest.raises(TestDriveError):
        testdrive.parse_ref(text)


def fake_ls(refs: dict[str, str], calls: list | None = None):
    def ls(*patterns):
        if calls is not None:
            calls.append(patterns)
        return {k: v for k, v in refs.items() if not patterns or k in patterns}
    return ls


def no_fetch(url):
    return None


def test_resolve_pull_request_and_branch():
    calls = []
    ls = fake_ls({"refs/pull/753/head": SHA, "refs/heads/main": SHA2}, calls)
    assert testdrive.resolve(Ref("pr", "753"), ls=ls, fetch=no_fetch) == SHA
    assert testdrive.resolve(Ref("branch", "main"), ls=ls, fetch=no_fetch) == SHA2
    assert calls == [("refs/pull/753/head",), ("refs/heads/main",)]  # exactly the one ref each
    with pytest.raises(TestDriveError, match="#9"):
        testdrive.resolve(Ref("pr", "9"), ls=ls, fetch=no_fetch)
    with pytest.raises(TestDriveError, match="nope"):
        testdrive.resolve(Ref("branch", "nope"), ls=ls, fetch=no_fetch)


def test_resolve_commit():
    def ls(*patterns):
        raise AssertionError("a full SHA needs no network")
    assert testdrive.resolve(Ref("commit", SHA), ls=ls, fetch=no_fetch) == SHA
    # a short SHA: a ref head that starts with it
    ls = fake_ls({"refs/heads/main": SHA, "refs/pull/1/head": SHA2})
    assert testdrive.resolve(Ref("commit", SHA[:7]), ls=ls, fetch=no_fetch) == SHA
    # else the GitHub API
    fetched = []

    def fetch(url):
        fetched.append(url)
        return {"sha": "abcdef1" + "0" * 33}
    assert testdrive.resolve(Ref("commit", "abcdef1"), ls=ls, fetch=fetch) == "abcdef1" + "0" * 33
    assert fetched == [f"{testdrive.API_URL}/commits/abcdef1"]
    with pytest.raises(TestDriveError, match="full commit SHA"):
        testdrive.resolve(Ref("commit", "abcdef1"), ls=ls, fetch=no_fetch)


def test_ls_remote_parses_git_output(monkeypatch):
    class Proc:
        returncode = 0
        stdout = f"{SHA}\trefs/pull/753/head\nnonsense\n{SHA2}\trefs/heads/main\n"
        stderr = ""
    seen = {}

    def run(argv, **kwargs):
        seen["argv"], seen["env"] = argv, kwargs["env"]
        return Proc()
    monkeypatch.setattr(testdrive.subprocess, "run", run)
    assert testdrive.ls_remote("refs/pull/753/head") == {"refs/pull/753/head": SHA, "refs/heads/main": SHA2}
    assert seen["argv"] == ["git", "ls-remote", testdrive.REPO_URL, "refs/pull/753/head"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0"  # never asks for credentials
    Proc.returncode, Proc.stderr = 128, "fatal: unable to access"
    with pytest.raises(TestDriveError, match="unable to access"):
        testdrive.ls_remote()


PR_JSON = {"title": "Fix blur region", "user": {"login": "alice"}, "state": "open", "draft": False,
           "merged_at": None, "base": {"ref": "main"}, "head": {"sha": SHA}}


def test_metadata_of_a_pull_request():
    meta = testdrive.metadata(Ref("pr", "753"), SHA, fetch=lambda url: PR_JSON)
    assert meta == Meta(title="Fix blur region", author="alice", state="open", base="main",
                        url=f"{testdrive.REPO_URL}/pull/753", diff_url=f"{testdrive.REPO_URL}/pull/753/files",
                        head=SHA)
    assert testdrive.pr_state({**PR_JSON, "draft": True}) == "draft"
    assert testdrive.pr_state({**PR_JSON, "state": "closed", "merged_at": "2026-12-01T00:00:00Z"}) == "merged"
    assert testdrive.pr_state({**PR_JSON, "state": "closed"}) == "closed"


def test_metadata_offline_keeps_the_links():
    meta = testdrive.metadata(Ref("pr", "753"), SHA, fetch=no_fetch)
    assert (meta.title, meta.author, meta.url) == ("", "", f"{testdrive.REPO_URL}/pull/753")
    meta = testdrive.metadata(Ref("branch", "main"), SHA, fetch=no_fetch)
    assert meta.url.endswith("/tree/main") and meta.diff_url.endswith(f"/compare/main...{SHA}")
    commit = {"sha": SHA, "author": None, "commit": {"message": "Add x\n\nbody", "author": {"name": "Bob"}}}
    meta = testdrive.metadata(Ref("commit", SHA[:7]), SHA, fetch=lambda url: commit)
    assert (meta.title, meta.author, meta.url) == ("Add x", "Bob", f"{testdrive.REPO_URL}/commit/{SHA}")


def test_fetch_json_without_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("network is unreachable")
    monkeypatch.setattr(testdrive.urllib.request, "urlopen", refuse)
    assert testdrive.fetch_json(f"{testdrive.API_URL}/pulls/1") is None


# --------------------------------------------------------------------------- build records


def test_build_ids():
    assert testdrive.build_id(Ref("pr", "753"), SHA) == "pr-753-0123456"
    assert testdrive.build_id(Ref("branch", "feat/blur region"), SHA) == "branch-feat-blur-region-0123456"
    assert testdrive.build_id(Ref("branch", "../x"), SHA) == "branch-x-0123456"
    assert testdrive.build_id(Ref("commit", SHA), SHA) == "commit-0123456"


def test_build_json_round_trip():
    build = testdrive.new_build(Ref("pr", "753"), SHA, testdrive.metadata(Ref("pr", "753"), SHA,
                                                                          fetch=lambda url: PR_JSON))
    assert build.path == testdrive.builds_dir() / "pr-753-0123456"
    assert str(build.path).startswith(os.environ["XDG_DATA_HOME"])
    data = json.loads((build.path / "build.json").read_text())
    assert data["sha"] == SHA and data["title"] == "Fix blur region" and data["status"] == "building"
    assert "extra" not in data
    # unknown keys of a newer version survive, wrong types fall back to the default
    data.update(future="kept", pid="nope", status="ok")
    (build.path / "build.json").write_text(json.dumps(data))
    again = testdrive.load_build(build.path)
    assert again.extra == {"future": "kept"} and again.pid == 0 and again.status == "ok"
    again.save()
    assert json.loads((build.path / "build.json").read_text())["future"] == "kept"
    assert testdrive.get_build("pr-753-0123456").title == "Fix blur region"
    assert testdrive.get_build("../x") is None
    (build.path / "build.json").write_text('{"id": "pr-753-0123456"}')  # no sha
    assert testdrive.load_build(build.path) is None
    assert testdrive.list_builds() == []


def test_start_command_and_snippet():
    build = Build(id="pr-753-0123456", kind="pr", ref="753", sha=SHA)
    cmd = build.start_command()
    assert cmd.startswith(f"env UMBRIELMOD_TEST_BUILD={build.path} XDG_STATE_HOME=")
    assert f"XDG_CACHE_HOME={build.path / 'cache'}" in cmd
    assert f"dbus-run-session {build.result}/bin/umbriel -c {build.session_config} -s " in cmd
    assert build.session_config.parent == build.config_dir  # relative includes resolve as in the copy
    assert "start-umbriel" not in cmd  # it would start the installed Umbriel's systemd unit
    snippet = build.nixos_snippet()
    assert f"github:noctalia-dev/umbriel/{SHA}" in snippet and "providedSessions" in snippet
    assert str(build.session_config) in snippet


def _nix_eval(expr: str):
    """Evaluate ``expr`` with nix-instantiate, or skip where Nix is missing (the Nix build sandbox)."""
    nix = shutil.which("nix-instantiate")
    if nix is None:
        pytest.skip("nix-instantiate not found")
    out = subprocess.run([nix, "--eval", "--json", "--expr", expr], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_snippet_names_are_plain_attribute_names():
    ref = Ref("branch", "release-0.4")
    build = Build(id=testdrive.build_id(ref, SHA), kind="branch", ref=ref.name, sha=SHA)
    assert "." in build.id  # the build directory may keep it
    snippet = build.nixos_snippet()
    assert "inputs.umbriel-branch-release-0-4-0123456.packages" in snippet
    assert "#   umbriel-branch-release-0-4-0123456.url" in snippet
    assert 'wayland-sessions/umbriel-test-branch-release-0-4-0123456.desktop"' in snippet
    assert 'providedSessions = [ "umbriel-test-branch-release-0-4-0123456" ]' in snippet
    nix = shutil.which("nix-instantiate")
    if nix is not None:  # the whole module parses
        out = subprocess.run([nix, "--parse", "--expr", snippet], capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("name", ["a${b}", "x''y", "'${x}", "'''${x}'", "it's", "end'"])
def test_snippet_escapes_the_indented_string(name):
    build = Build(id=testdrive.build_id(Ref("branch", "x"), SHA), kind="branch", ref=name, sha=SHA)
    snippet = build.nixos_snippet()
    line = next(x for x in snippet.splitlines() if x.lstrip().startswith("Name="))
    assert "${" not in line.replace("''${", "")
    assert _nix_eval(f"''\n{line}\n''") == f"Name=Umbriel Test Drive: {name} (0123456)\n"


def test_build_command_never_accepts_the_flake_config():
    build = Build(id="pr-753-0123456", kind="pr", ref="753", sha=SHA)
    cmd = testdrive.build_command(build)
    i = cmd.index("--option")
    assert cmd[i:i + 3] == ["--option", "accept-flake-config", "false"]
    assert i < cmd.index(f"github:noctalia-dev/umbriel/{SHA}")


# --------------------------------------------------------------------------- config copy


def test_config_copy_with_includes_and_a_read_only_link(tmp_path, monkeypatch):
    """A Nix-managed main file (a link to a read-only file), an include next to
    it, one outside the config dir, a missing optional one."""
    etc = tmp_path / "etc" / "umbriel"
    etc.mkdir(parents=True)
    managed = etc / "config.toml"
    home = Path(os.environ["XDG_CONFIG_HOME"])
    cdir = home / "umbriel"
    cdir.mkdir(parents=True)
    managed.write_text(f'[include]\nfiles = ["colors.toml", "../shared/keys.toml", "{cdir / "abs.toml"}"]\n'
                       '[include.optional]\nfiles = ["missing.toml"]\n\n[layout]\ngap = 8\n')
    managed.chmod(0o444)
    etc.chmod(0o555)
    (cdir / "config.toml").symlink_to(managed)
    (cdir / "colors.toml").write_text('[colors]\nbackground = "#000000FF"\n')
    (cdir / "abs.toml").write_text('[general]\nmod_key = "alt"\n')
    shared = home / "shared"
    shared.mkdir()
    (shared / "keys.toml").write_text('[include]\nfiles = ["more.toml"]\n[keybinds]\n"Mod+Q" = "close"\n')
    (shared / "more.toml").write_text("[input]\n")
    try:
        cfg = config.Config(cdir / "config.toml")
        build = Build(id="commit-0123456", kind="commit", ref=SHA, sha=SHA)
        build.path.mkdir(parents=True)
        main = testdrive.copy_config(build, cfg)
        copy = config.Config(main)
    finally:
        etc.chmod(0o755)
    assert main == build.config and not main.is_symlink()
    assert main.stat().st_mode & stat.S_IWUSR
    # every file of the copy is inside the build, includes included
    names = {str(f.real_path.relative_to(build.config_dir)) for f in copy.files if f.exists}
    assert names == {"config.toml", "colors.toml", "abs.toml", "outside/0/keys.toml", "outside/1/more.toml"}
    assert all(os.access(f.real_path, os.W_OK) for f in copy.files if f.exists)
    assert copy.merged()["keybinds"]["Mod+Q"] == "close" and copy.merged()["general"]["mod_key"] == "alt"
    # the real files are untouched
    assert managed.read_text().startswith("[include]") and (cdir / "config.toml").is_symlink()
    assert (shared / "keys.toml").read_text().startswith('[include]\nfiles = ["more.toml"]')
    # editing the copy never reaches the real files
    monkeypatch.setattr(umbriel, "check", lambda path, **kw: umbriel.Validation([], ""))
    copy.main.set(("layout", "gap"), 20)
    copy.files[2].set(("keybinds", "Mod+Q"), "quit")  # the copy of the file from outside
    assert copy.save(accept_warnings=True).ok
    assert "gap = 20" in main.read_text() and "gap = 8" in managed.read_text()
    assert '"quit"' in (build.config_dir / "outside/0/keys.toml").read_text()
    assert '"close"' in (shared / "keys.toml").read_text()


def test_config_copy_without_a_config_of_ones_own(tmp_path):
    cfg = config.Config(Path(os.environ["XDG_CONFIG_HOME"]) / "umbriel" / "config.toml")
    build = Build(id="commit-0123456", kind="commit", ref=SHA, sha=SHA)
    build.path.mkdir(parents=True)
    main = testdrive.copy_config(build, cfg)
    assert main.read_text() == cfg.main.text  # the packaged default (or nothing)
    # again: the old copy is replaced
    (build.config_dir / "stale.toml").write_text("x")
    testdrive.copy_config(build, cfg)
    assert not (build.config_dir / "stale.toml").exists()


def _config_with_data_inside(tmp_path, monkeypatch) -> Path:
    """`umbrielmod -c ~/umbrielmod-test/config.toml` with its data under ~/umbrielmod-test/data."""
    cdir = tmp_path / "umbrielmod-test"
    (cdir / "shaders").mkdir(parents=True)
    (cdir / "config.toml").write_text('[include]\nfiles = ["extra.toml"]\n')
    (cdir / "extra.toml").write_text("[layout]\ngap = 4\n")
    (cdir / "shaders" / "glow.glsl").write_text("void main() {}\n")
    monkeypatch.setenv("XDG_DATA_HOME", str(cdir / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(cdir / "state-home"))
    (cdir / "state-home" / "umbrielmod" / "backups").mkdir(parents=True)
    (cdir / "state-home" / "umbrielmod" / "backups" / "config.toml").write_text("old")
    return cdir


def test_the_config_copy_never_copies_itself(tmp_path, monkeypatch):
    """The builds may lie in the config directory: the copy must not copy itself
    (it grew without end), nor other builds, UmbrielMod's state or caches."""
    cdir = _config_with_data_inside(tmp_path, monkeypatch)
    other = Build(id="commit-fedcba9", kind="commit", ref=SHA2, sha=SHA2)
    other.path.mkdir(parents=True)
    (other.path / "build.json").write_text("{}")
    build = testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml")
    assert testdrive.builds_dir().is_relative_to(cdir)
    copied = sorted(str(p.relative_to(build.config_dir)) for p in build.config_dir.rglob("*") if p.is_file())
    assert copied == ["config.toml", "extra.toml", "shaders/glow.glsl"], copied
    # the same holds for the scratch copy of the validation before saving
    seen = []

    def validate(path, **kw):
        root = Path(path).parent
        seen.extend(sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()))
        return umbriel.Validation([], "")
    monkeypatch.setattr(umbriel, "check", validate)
    assert config.Config(cdir / "config.toml").check().ok
    assert seen == ["config.toml", "extra.toml", "shaders/glow.glsl"], seen


def test_the_config_copy_leaves_out_what_is_no_configuration(tmp_path, monkeypatch):
    cdir = _config_with_data_inside(tmp_path, monkeypatch)
    for junk in (".git/objects/ab", "cache/kitty", ".cache/x", "state/evolution", "__pycache__"):
        (cdir / junk).mkdir(parents=True)
        (cdir / junk / "file").write_text("x")
    (cdir / "config.toml.bak").write_text("old")
    # links to directories are followed (shaders linked in), but not back up the tree
    linked = tmp_path / "my-shaders"
    linked.mkdir()
    (linked / "wave.glsl").write_text("void main() {}\n")
    (cdir / "more-shaders").symlink_to(linked)
    (cdir / "shaders" / "loop").symlink_to(cdir)
    # an out-link of `nix build` into the store: a whole package, never configuration
    store = tmp_path / "nix" / "store"
    (store / "abc-umbriel" / "bin").mkdir(parents=True)
    (store / "abc-umbriel" / "bin" / "umbriel").write_text("x")
    monkeypatch.setattr(config, "_NIX_STORE", f"{store}/")
    (cdir / "result").symlink_to(store / "abc-umbriel")
    (cdir / "shaders" / "from-store").symlink_to(store / "abc-umbriel")  # linked in by name: kept
    build = testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml")
    copied = sorted(str(p.relative_to(build.config_dir)) for p in build.config_dir.rglob("*") if p.is_file())
    assert copied == ["config.toml", "extra.toml", "more-shaders/wave.glsl", "shaders/from-store/bin/umbriel",
                      "shaders/glow.glsl"], copied
    assert not (build.config_dir / "more-shaders").is_symlink()  # a copy: edits never reach the real one


def test_a_shader_directory_linked_in_from_the_data_directory_is_copied(monkeypatch):
    """A link into ~/.local/share (a cloned shader repository) is part of the
    configuration: without it the validation before saving fails and blocks
    saving. Only a link to the builds is never followed."""
    data = Path(os.environ["XDG_DATA_HOME"])
    cdir = Path(os.environ["XDG_CONFIG_HOME"]) / "umbriel"
    (cdir / "shaders").mkdir(parents=True)
    (cdir / "config.toml").write_text("[layout]\ngap = 4\n")
    clone = data / "umbriel-shaders"
    clone.mkdir(parents=True)
    (clone / "wave.glsl").write_text("void main() {}\n")
    (cdir / "shaders" / "mine").symlink_to(clone)
    (cdir / "up").symlink_to(Path(os.environ["XDG_STATE_HOME"]).parent)  # back up the tree: never followed
    other = Build(id="commit-fedcba9", kind="commit", ref=SHA2, sha=SHA2)
    other.path.mkdir(parents=True)
    (other.path / "build.json").write_text("{}")
    (cdir / "builds").symlink_to(testdrive.builds_dir())
    (cdir / "data-link").symlink_to(data)  # holds the builds: followed, the builds left out
    seen = []

    def validate(path, **kw):
        root = Path(path).parent
        seen.extend(sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()))
        return umbriel.Validation([], "")
    monkeypatch.setattr(umbriel, "check", validate)
    assert config.Config(cdir / "config.toml").check().ok
    assert "shaders/mine/wave.glsl" in seen, seen
    assert not [f for f in seen if "build.json" in f or f.startswith("builds")], seen
    build = testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml")
    assert (build.config_dir / "shaders" / "mine" / "wave.glsl").is_file()
    assert not (build.config_dir / "builds").exists()
    assert not list(build.config_dir.rglob("build.json"))  # neither its own nor another build


def test_a_config_directory_far_too_large_is_refused(tmp_path, monkeypatch):
    cdir = _config_with_data_inside(tmp_path, monkeypatch)
    (cdir / "wallpapers").mkdir()
    for n in range(30):
        (cdir / "wallpapers" / f"{n}.webp").write_text("x")
    monkeypatch.setattr(config, "COPY_MAX_FILES", 20)
    with pytest.raises(TestDriveError, match="holds more than a configuration") as info:
        testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml")
    assert str(cdir) in str(info.value) and "wallpapers" in str(info.value)
    assert testdrive.list_builds() == [] and not any(testdrive.builds_dir().iterdir())  # nothing half left
    monkeypatch.setattr(config, "COPY_MAX_FILES", 5000)
    monkeypatch.setattr(config, "COPY_MAX_BYTES", 10)
    with pytest.raises(TestDriveError, match="holds more than a configuration"):
        testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml")
    # validating before saving says it could not, as a warning: saving stays possible after asking
    monkeypatch.setattr(umbriel, "check", lambda path, **kw: pytest.fail("validated a partial copy"))
    result = config.Config(cdir / "config.toml").check()
    assert result.ok and len(result.warnings) == 1 and not result.errors
    assert result.warnings[0].message.startswith(f"Not validated: {cdir} holds more than a configuration")


# --------------------------------------------------------------------------- binary switch


def fake_umbriel(path: Path, version: str, schema_path: str, validate: dict | None = None) -> Path:
    """An `umbriel` that answers --version, config schema and config validate."""
    path.parent.mkdir(parents=True, exist_ok=True)
    reply = json.dumps(validate or {"valid": True, "diagnostics": []})
    path.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, sys
        args = sys.argv[1:]
        if args == ["--version"]:
            print({version!r})
        elif args[:2] == ["config", "schema"]:
            print(json.dumps({{"version": {version!r}, "revision": "r", "options": [
                {{"path": {schema_path!r}, "type": "int", "default": 1}}]}}))
        elif args[:2] == ["config", "validate"]:
            open(sys.argv[0] + ".validated", "a").write(args[-1] + "\\n")
            print({reply!r})
        else:
            sys.exit(2)
        """))
    path.chmod(0o755)
    return path


def test_binary_switch_and_back(tmp_path, monkeypatch):
    system = fake_umbriel(tmp_path / "sys" / "umbriel", "umbriel 0.1.0", "layout.gap")
    build = fake_umbriel(tmp_path / "build" / "umbriel", "umbriel 0.1.0", "layout.new_option")
    monkeypatch.setattr(umbriel, "BINARY", str(system))
    assert not umbriel.using_build() and umbriel.binary() == str(system)
    assert "layout.gap" in schema.Schema.load().options
    umbriel._mode_keywords = ("highest_refresh",)
    umbriel.use_binary(str(build))
    assert umbriel.using_build() and umbriel.binary() == str(build) and umbriel._mode_keywords is None
    # same version, other binary: its own schema, not the cached one of the system Umbriel
    assert "layout.new_option" in schema.Schema.load().options
    caches = sorted(p.name for p in (Path(os.environ["XDG_CACHE_HOME"]) / "umbrielmod").glob("schema-*.json"))
    assert len(caches) == 2 and all(c.startswith("schema-umbriel_0.1.0-") for c in caches)
    # validation uses the build, the running compositor still the system Umbriel
    calls = []
    real_run = umbriel.subprocess.run
    monkeypatch.setattr(umbriel.subprocess, "run", lambda argv, **kw: calls.append(argv[0]) or
                        type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    umbriel.msg("reload")
    umbriel.config_replace("/x.toml")
    umbriel.outputs()
    umbriel.layers()
    umbriel.version()
    assert calls == [str(system)] * 5 + [str(build)], calls  # outputs asks twice (json, then text)
    # not monkeypatch.undo(): that would also undo conftest's own XDG directories and HOME,
    # and the schema below would be cached in the real home directory
    monkeypatch.setattr(umbriel.subprocess, "run", real_run)
    umbriel.use_binary(None)
    assert umbriel.binary() == str(system) and "layout.gap" in schema.Schema.load().options


def test_check_config_uses_the_builds_binary(tmp_path):
    build = Build(id="commit-0123456", kind="commit", ref=SHA, sha=SHA)
    assert testdrive.check_config(build).failed  # not built
    store = tmp_path / "store" / "abc-umbriel-0.1.0"
    fake_umbriel(store / "bin" / "umbriel", "umbriel 0.1.0", "x",
                 {"valid": False, "diagnostics": [{"severity": "error", "message": "unknown key 'gap'"}]})
    build.path.mkdir(parents=True)
    build.result.symlink_to(store)
    build.config_dir.mkdir()
    build.config.write_text("gap = 1\n")
    result = testdrive.check_config(build)
    assert [d.message for d in result.errors] == ["unknown key 'gap'"]
    # what the test session starts with: the session file over the copy
    assert (store / "bin" / "umbriel.validated").read_text().split() == [str(build.session_config)]
    assert 'files = ["config.toml"]' in build.session_config.read_text()
    assert not umbriel.using_build()  # checking a build does not switch to it


# --------------------------------------------------------------------------- build process


FAKE_NIX = """\
#!{python}
import os, subprocess, sys, time
args = sys.argv[1:]
link = args[args.index("--out-link") + 1]
mode = os.environ.get("FAKE_NIX", "ok")
print("building", args[args.index("build") + 1], flush=True)
if mode == "ok":
    store = os.path.join(os.environ["FAKE_STORE"], "abc-umbriel-0.1.0")
    os.makedirs(os.path.join(store, "bin"), exist_ok=True)
    open(os.path.join(store, "bin", "umbriel"), "w").write("x" * 100)
    os.symlink(store, link)
    sys.exit(0)
if mode == "fail":
    print("error: builder failed", file=sys.stderr, flush=True)
    sys.exit(1)
child = subprocess.Popen(["sleep", "60"])  # a builder below nix
open(os.environ["FAKE_CHILD"], "w").write(str(child.pid))
time.sleep(60)
"""


@pytest.fixture
def fake_nix(tmp_path, monkeypatch):
    nix = tmp_path / "bin" / "nix"
    nix.parent.mkdir()
    nix.write_text(FAKE_NIX.format(python=sys.executable))
    nix.chmod(0o755)
    monkeypatch.setenv("FAKE_STORE", str(tmp_path / "store"))
    monkeypatch.setenv("FAKE_CHILD", str(tmp_path / "child.pid"))
    return str(nix)


def started(kind="pr", name="753"):
    ref = Ref(kind, name)
    return testdrive.new_build(ref, SHA, testdrive.metadata(ref, SHA, fetch=no_fetch))


def test_build_succeeds(fake_nix):
    build = started()
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    assert build.status == "building" and build.pid > 0
    assert proc.wait(30) == "ok"
    again = testdrive.get_build(build.id)
    assert again.status == "ok" and again.pid == 0 and again.finished
    assert again.store_path.endswith("abc-umbriel-0.1.0") and again.size() == 100
    log = build.log_path.read_text()
    assert f"github:noctalia-dev/umbriel/{SHA}" in log and "--out-link" in log
    assert testdrive.list_builds()[0].id == build.id
    with pytest.raises(TestDriveError, match="already built"):
        started()


def test_start_script(fake_nix, tmp_path, monkeypatch):
    build = started("branch", "it's main")
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    assert proc.wait(30) == "ok"
    script = build.start_script
    assert script == build.path / "start" and stat.S_IMODE(script.stat().st_mode) == 0o755
    text = script.read_text()
    assert text.startswith("#!/bin/sh\n") and f"\nexec {build.start_command()}\n" in text
    # run it: a stand-in dbus-run-session prints what it gets, nothing of Umbriel runs
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    (bindir / "dbus-run-session").write_text(
        '#!/bin/sh\nprintf "%s\\n" "$UMBRIELMOD_TEST_BUILD" "$XDG_STATE_HOME" "$XDG_CACHE_HOME" '
        '"$(command -v umbrielmod)" "$@"\n')
    (bindir / "dbus-run-session").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    out = subprocess.run([str(script)], capture_output=True, text=True, timeout=30, check=True).stdout
    # `umbrielmod` in the session (launchers, desktop entries) is the build's bin/umbrielmod
    assert out.splitlines() == [str(build.path), str(build.path / "state"), str(build.path / "cache"),
                                str(build.shim), str(build.binary), "-c", str(build.session_config),
                                "-s", f"env UMBRIELMOD_AUTOSTARTED=1 {shlex.quote(str(build.shim))}"]
    assert build.shim.read_text().endswith(f'\nexec {testdrive.umbrielmod_command()} "$@"\n')
    assert os.access(build.shim, os.X_OK)
    # the path to type, with ~ for the home directory
    monkeypatch.setenv("HOME", str(build.path.parent.parent))
    assert build.start_path() == f"~/{build.path.parent.name}/{build.id}/start"
    monkeypatch.setenv("HOME", str(tmp_path / "elsewhere"))
    assert build.start_path() == str(script)
    # builds made before there was a script (or before this version of it) get one
    script.unlink()
    assert testdrive.list_builds()[0].start_script.is_file()
    script.write_text("#!/bin/sh\nexec old\n")
    assert testdrive.list_builds()[0].start_script.read_text() == text
    testdrive.remove_build(build)
    assert not script.exists() and not build.path.exists()


def _with_copy(tmp_path, main: str, **files: str) -> Build:
    """A built build (fake store path) with a config copy of ``main`` and ``files``."""
    build = started()
    store = tmp_path / "store" / "abc-umbriel"
    (store / "bin").mkdir(parents=True)
    (store / "bin" / "umbriel").write_text("#!/bin/sh\n")
    (store / "bin" / "umbriel").chmod(0o755)
    build.result.symlink_to(store)
    build.config_dir.mkdir()
    build.config.write_text(main)
    for name, text in files.items():
        (build.config_dir / name).write_text(text)
    build.status = "ok"
    build.save()
    return build


def _session_autostart(build: Build) -> list:
    import tomllib

    data = tomllib.loads(build.session_config.read_text())
    assert data["include"]["files"] == ["config.toml"]
    return data["general"]["autostart"]


def test_autostart_chosen_per_program_and_never_lost(tmp_path):
    main = '[include]\nfiles = ["apps.toml"]\n\n[general]\nfocus_on_activate = true\n'
    build = _with_copy(tmp_path, main, **{"apps.toml": '[general]\nautostart = ["waybar", "mako", "nm-applet"]\n'})
    before = {p.name: p.read_text() for p in build.config_dir.iterdir()}
    assert testdrive.autostart_entries(build) == [("general.autostart", c) for c in ("waybar", "mako", "nm-applet")]
    build.write_start_script()
    assert _session_autostart(build) == []  # all off by default
    testdrive.set_autostart(build, ["nm-applet", "waybar"])
    assert _session_autostart(build) == ["waybar", "nm-applet"]  # in the order of the configuration
    assert testdrive.get_build(build.id).autostart == ["nm-applet", "waybar"]  # kept in build.json
    testdrive.set_autostart(build, ["waybar"])
    testdrive.set_autostart(build, ["waybar", "nm-applet", "mako"])  # switched on again: back
    assert _session_autostart(build) == ["waybar", "mako", "nm-applet"]
    # the copy itself keeps its full list
    assert {p.name: p.read_text() for p in build.config_dir.iterdir() if p.name != testdrive.SESSION_FILE} == before
    # an entry removed from the copy is not started even when it was chosen
    (build.config_dir / "apps.toml").write_text('[general]\nautostart = ["waybar"]\n')
    testdrive.write_session_config(build)
    assert _session_autostart(build) == ["waybar"]
    # set in the main file instead: the main file wins over its include, as in Umbriel
    build.config.write_text(main.replace("focus_on_activate = true", 'autostart = ["mako"]'))
    assert testdrive.autostart_entries(build) == [("general.autostart", "mako")]


@pytest.mark.parametrize("command, shown", [
    ("/nix/store/cs50r5h-noctalia-wrapped-5.6.0/bin/noctalia", ("noctalia", "")),
    ("/nix/store/adc65-brave-1.100.59/bin/brave --enable-features=X,Y", ("brave", "--enable-features=X,Y")),
    ("waybar", ("waybar", "")),
    ("env GDK_BACKEND=wayland FOO=1 /usr/bin/foot --server", ("foot", "--server")),
    ("sh -c 'sleep 2 && mako'", ("sh", "-c 'sleep 2 && mako'")),
    ("broken 'quote", ("broken", "'quote")),
])
def test_autostart_label_shows_the_program_not_its_path(command, shown):
    assert testdrive.autostart_label(command) == shown


def test_autostart_keys_come_from_the_schema(tmp_path):
    from umbrielmod.schema import Schema

    schema = Schema({"version": "1", "revision": "x", "options": [
        {"path": "general", "type": "table"},
        {"path": "general.autostart", "type": "string_array", "default": []},
        {"path": "session.autostart", "type": "string_array", "default": []},
        {"path": "events.lid_close", "type": "string", "default": ""},
        {"path": "workspace[].autostart", "type": "string_array"},
        {"path": "general.autostart_delay", "type": "int"},
    ]})
    assert testdrive.autostart_keys(schema) == ["general.autostart", "session.autostart"]
    build = _with_copy(tmp_path, '[general]\nautostart = ["a"]\n[session]\nautostart = ["b"]\n')
    testdrive.set_autostart_keys(build, testdrive.autostart_keys(schema))
    assert testdrive.get_build(build.id).autostart_keys == ["general.autostart", "session.autostart"]
    assert testdrive.autostart_entries(build) == [("general.autostart", "a"), ("session.autostart", "b")]
    testdrive.set_autostart(build, ["b"])
    import tomllib
    data = tomllib.loads(build.session_config.read_text())
    assert data["general"]["autostart"] == [] and data["session"]["autostart"] == ["b"]


def test_the_test_session_finds_its_build_by_path(tmp_path, monkeypatch):
    assert testdrive.session_build() is None
    build = _with_copy(tmp_path, "")
    where, config = build.path, build.config
    # the session may have another XDG_DATA_HOME: the path, not the id, names the build
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "elsewhere"))
    monkeypatch.setenv(testdrive.SESSION_ENV, str(where))
    found = testdrive.session_build()
    assert found.id == build.id and found.path == where and found.config == config
    for bad in ("relative/path", str(tmp_path / "nothing")):
        monkeypatch.setenv(testdrive.SESSION_ENV, bad)
        with pytest.raises(TestDriveError, match="cannot be read"):
            testdrive.session_build()
    monkeypatch.setenv(testdrive.SESSION_ENV, str(where))
    config.unlink()
    with pytest.raises(TestDriveError, match="not built"):
        testdrive.session_build()


def test_inside_a_test_session_the_build_is_the_compositor(tmp_path):
    build = _with_copy(tmp_path, "")
    assert umbriel.session_binary() == umbriel.BINARY
    umbriel.use_binary(str(build.binary))  # editing for a build from the normal session
    assert umbriel.session_binary() == umbriel.BINARY and not umbriel.in_test_session()
    umbriel.enter_test_session(str(build.binary), str(build.session_config))
    assert umbriel.in_test_session() and umbriel.using_build()
    assert umbriel.session_binary() == str(build.binary) == umbriel.binary()
    assert umbriel.running_config() == str(build.session_config)
    with pytest.raises(TestDriveError, match="This test session runs"):
        testdrive.remove_build(build)
    umbriel.leave_test_session()
    assert not umbriel.in_test_session() and umbriel.session_binary() == umbriel.BINARY


def _program(path: Path, body: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}")
    path.chmod(0o755)
    return path


def test_umbrielmod_launch_starts_this_very_umbrielmod(monkeypatch, tmp_path):
    """Never just the first `umbrielmod` on PATH: that may be an older one,
    which knows no test session and would edit the real configuration."""
    on_path = _program(tmp_path / "system" / "umbrielmod")
    monkeypatch.setenv("PATH", str(on_path.parent))
    monkeypatch.setattr(sys, "argv", ["/usr/lib/python3/pytest"])
    exe = _program(tmp_path / "store" / "bin" / "umbrielmod")
    starter = _program(tmp_path / "local" / "bin" / "umbrielmod")
    entry = _program(tmp_path / "venv" / "bin" / "umbrielmod")

    def launch():
        return testdrive.umbrielmod_launch()

    # 1. what its launcher says (Nix wrapper, install.sh)
    monkeypatch.setenv("UMBRIELMOD_EXE", str(exe))
    monkeypatch.setenv("UMBRIELMOD_LAUNCHER", str(starter))
    monkeypatch.setattr(sys, "argv", [str(entry)])
    assert launch() == testdrive.Launch((str(exe),), (str(exe),))
    # 2. an older install.sh starter, then the program it was started as
    monkeypatch.setenv("UMBRIELMOD_EXE", str(tmp_path / "gone"))  # collected: skipped, not trusted
    assert launch().argv == (str(starter),)
    monkeypatch.delenv("UMBRIELMOD_LAUNCHER")
    assert launch().argv == (str(entry),)
    # 3. `python -m umbrielmod` from a checkout: this Python with this package, not the one on PATH
    main = Path(testdrive.__file__).resolve().parent / "__main__.py"
    monkeypatch.setattr(sys, "argv", [str(main)])
    module = launch()
    assert module.argv[:2] == ("env", f"PYTHONPATH={main.parent.parent}")
    assert module.argv[2:] == (sys.executable, "-m", "umbrielmod")
    assert module.needs == (sys.executable, str(main))
    # 4. not recognisable: PATH, then this Python
    monkeypatch.setattr(sys, "argv", ["/usr/lib/python3/pytest"])
    assert launch().argv == (str(on_path),)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert launch() == module
    # a build's bin/umbrielmod is never taken: it runs another one, or would run itself
    shim = _program(testdrive.builds_dir() / "pr-1-abcdef0" / "bin" / "umbrielmod")
    monkeypatch.setenv("PATH", f"{shim.parent}:{on_path.parent}")
    assert launch().argv == (str(on_path),)
    monkeypatch.setenv("UMBRIELMOD_EXE", str(shim))
    monkeypatch.setattr(sys, "argv", [str(shim)])
    assert launch().argv == (str(on_path),)
    assert testdrive.umbrielmod_command() == shlex.quote(str(on_path))


def test_start_script_refuses_when_its_umbrielmod_is_gone(monkeypatch, tmp_path):
    exe = _program(tmp_path / "result" / "bin" / "umbrielmod",
                   'printf "%s\\n" "ran $UMBRIELMOD_AUTOSTARTED" "$@"\n')
    monkeypatch.setenv("UMBRIELMOD_EXE", str(exe))
    build = _with_copy(tmp_path, "[general]\n")
    assert build.write_start_script()
    # the session's command runs exactly that UmbrielMod, with its arguments
    cmd = shlex.split(build.start_command())[-1]
    out = subprocess.run(["sh", "-c", f"{cmd} --x 'a b'"], capture_output=True, text=True, timeout=30, check=True)
    assert out.stdout.splitlines() == ["ran 1", "--x", "a b"]
    # collected by the GC (a `nix run`): a clear message, nothing started, no other UmbrielMod
    started_marker = tmp_path / "started"
    bindir = _program(tmp_path / "fakebin" / "dbus-run-session", f"touch {shlex.quote(str(started_marker))}\n").parent
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    shutil.rmtree(tmp_path / "result")
    proc = subprocess.run([str(build.start_script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 1 and not started_marker.exists()
    assert proc.stderr.splitlines() == [f"The UmbrielMod that wrote this script is gone: {exe}",
                                        "Open Test Drive (Danger Zone) in the UmbrielMod to use; it writes this script again."]
    # the shim too
    _program(exe)
    build.shim.unlink()
    proc = subprocess.run([str(build.start_script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 1 and str(build.shim) in proc.stderr and not started_marker.exists()


def test_start_script_refuses_another_user(monkeypatch, tmp_path):
    """The login screen lists every user's entries: started by another user,
    the script stops at once, before it looks at anything of the build."""
    exe = _program(tmp_path / "result" / "bin" / "umbrielmod")
    monkeypatch.setenv("UMBRIELMOD_EXE", str(exe))
    build = _with_copy(tmp_path, "[general]\n")
    assert build.write_start_script()
    text = build.start_script.read_text()
    uid = os.getuid()
    assert f'if [ "$(id -u)" != "{uid}" ]; then' in text
    assert text.index("id -u") < text.index("for need in")
    started_marker = tmp_path / "started"
    bindir = tmp_path / "fakebin"
    _program(bindir / "dbus-run-session", f"touch {shlex.quote(str(started_marker))}\n")
    _program(bindir / "id", f"echo {uid + 1}\n")  # someone else
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    proc = subprocess.run([str(build.start_script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 1 and not started_marker.exists() and proc.stdout == ""
    assert proc.stderr == (f"This test build belongs to {testdrive.user_name()} (uid {uid}); "
                           "only that user can start it.\n")
    # the user who built it gets past the check
    (bindir / "id").unlink()
    proc = subprocess.run([str(build.start_script)], capture_output=True, text=True, timeout=30)
    assert "belongs to" not in proc.stderr and started_marker.exists()


def test_user_name(monkeypatch):
    import pwd
    assert testdrive.user_name() == pwd.getpwuid(os.getuid()).pw_name
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: (_ for _ in ()).throw(KeyError(uid)))
    assert testdrive.user_name(4242) == "4242"  # a uid without a passwd entry (containers)


def test_the_test_session_is_found_through_the_compositor(monkeypatch, tmp_path):
    """UmbrielMod started in a test session without $UMBRIELMOD_TEST_BUILD (by
    a program that dropped it) still edits the copy: its compositor, the one
    on its own display's socket, has the variable."""
    build = _with_copy(tmp_path, "[general]\n")
    path = build.path
    sock = tmp_path / "run" / "umbriel-wayland-9.sock"
    sock.parent.mkdir()
    server = subprocess.Popen(
        [sys.executable, "-c", "import socket, sys\n"
         "s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(); print('up', flush=True)\n"
         "while True:\n    s.accept()[0].close()\n", str(sock)],
        env={**os.environ, "UMBRIELMOD_TEST_BUILD": str(path)}, stdout=subprocess.PIPE, text=True)
    try:
        assert server.stdout.readline() == "up\n"
        assert umbriel.compositor_env(testdrive.SESSION_ENV) is None  # no socket of its own display
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(sock.parent))
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-9")
        assert umbriel.compositor_env(testdrive.SESSION_ENV) == str(path)
        assert umbriel.compositor_env("UMBRIELMOD_NOT_SET") is None
        assert testdrive.session_build().id == build.id
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-8")  # another display: not this one's compositor
        assert umbriel.compositor_env(testdrive.SESSION_ENV) is None and testdrive.session_build() is None
    finally:
        server.kill()
        server.wait()
        server.stdout.close()


class _FakeSession:
    """Stand-ins for the IPC calls of the test session's compositor: ``windows``
    (snapshots, one per call; the last repeats), ``focused-window`` and ``msg``."""

    def __init__(self, monkeypatch, snapshots, focus=None):
        self.snapshots, self.focus, self.sent, self.slept = list(snapshots), focus, [], []
        self.now = 0.0
        self.known = {w["id"]: w for snap in snapshots for w in snap}
        monkeypatch.setattr(umbriel, "windows", self.windows)
        monkeypatch.setattr(umbriel, "focused_window", lambda: self.focus)
        monkeypatch.setattr(umbriel, "msg", self.msg)

    def windows(self):
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]

    def msg(self, action, *args):
        self.sent.append((action, *args))
        if action == "window-focus":
            self.focus = self.known[args[0]]
        return True, ""

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
        if seconds == testdrive.FOCUS_FOLLOW_UP and self.steal is not None:
            self.focus = self.steal  # an autostart program maps and takes the focus

    steal = None

    def run(self, pid=4242):
        return testdrive.focus_after_autostart("io.github.umbrielmod", pid, sleep=self.sleep, clock=lambda: self.now)


MINE = {"id": "a1", "app_id": "io.github.umbrielmod", "pid": 4242, "workspace": "1:3", "focused": True}
OTHER_UMBRIELMOD = {"id": "b2", "app_id": "io.github.umbrielmod", "pid": 77, "focused": True}
TERMINAL = {"id": "c3", "app_id": "foot", "pid": 99, "focused": True}


def test_focus_after_autostart_waits_for_the_window_then_focuses_it(monkeypatch):
    fake = _FakeSession(monkeypatch, [[], [TERMINAL], [TERMINAL, OTHER_UMBRIELMOD, MINE]], focus=TERMINAL)
    assert fake.run()
    # its own window by process ID, not the other UmbrielMod; `focused` of a snapshot does not count
    assert fake.sent == [("window-focus", "a1")]
    assert fake.slept == [testdrive.FOCUS_POLL] * 2 + [testdrive.FOCUS_FOLLOW_UP]


def test_focus_after_autostart_follows_up_once(monkeypatch):
    fake = _FakeSession(monkeypatch, [[TERMINAL, MINE]], focus=None)
    fake.steal = TERMINAL  # takes the focus before the follow-up
    assert fake.run()
    assert fake.sent == [("window-focus", "a1"), ("window-focus", "a1")]  # once more, never again
    assert fake.slept == [testdrive.FOCUS_FOLLOW_UP]


def test_focus_after_autostart_leaves_a_focused_window_alone(monkeypatch):
    fake = _FakeSession(monkeypatch, [[TERMINAL, MINE]], focus=MINE)
    assert fake.run() and fake.sent == []


def test_focus_after_autostart_gives_up(monkeypatch):
    fake = _FakeSession(monkeypatch, [[TERMINAL, OTHER_UMBRIELMOD]], focus=TERMINAL)
    assert not fake.run()  # never mapped: nothing focused, and no endless wait
    assert fake.sent == [] and fake.now >= testdrive.FOCUS_WAIT
    assert len(fake.slept) <= testdrive.FOCUS_WAIT / testdrive.FOCUS_POLL + 1
    fake = _FakeSession(monkeypatch, [[MINE], [TERMINAL]], focus=TERMINAL)
    assert not fake.run()  # closed before the follow-up
    assert fake.sent == [("window-focus", "a1")]


def test_own_window_without_process_ids(monkeypatch):
    old = {k: v for k, v in MINE.items() if k != "pid"}
    monkeypatch.setattr(umbriel, "windows", lambda: [old, TERMINAL])
    assert testdrive.own_window("io.github.umbrielmod", 4242) == old  # an Umbriel without `pid`
    monkeypatch.setattr(umbriel, "windows", lambda: [TERMINAL, {"app_id": "io.github.umbrielmod", "pid": 4242}])
    assert testdrive.own_window("io.github.umbrielmod", 4242) is None  # no id to focus it by


def test_focused_window(monkeypatch):
    def answer(stdout, code=0):
        monkeypatch.setattr(umbriel, "_run", lambda *a, **k: subprocess.CompletedProcess(a, code, stdout, ""))

    answer('{"id": "a1", "app_id": "foot"}')
    assert umbriel.focused_window() == {"id": "a1", "app_id": "foot"}
    for stdout, code in (("null", 0), ("", 0), ("not json", 0), ('{"id": "a1"}', 1), ("[1]", 0)):
        answer(stdout, code)
        assert umbriel.focused_window() is None, stdout

    def broken(*a, **k):
        raise umbriel.UmbrielError("no compositor")
    monkeypatch.setattr(umbriel, "_run", broken)
    assert umbriel.focused_window() is None


def test_no_start_script_for_a_failed_build(fake_nix, monkeypatch):
    monkeypatch.setenv("FAKE_NIX", "fail")
    build = started()
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    assert proc.wait(30) == "failed" and not build.start_script.exists()
    assert testdrive.list_builds()[0].status == "failed" and not build.start_script.exists()


def test_build_fails(fake_nix, monkeypatch):
    monkeypatch.setenv("FAKE_NIX", "fail")
    build = started("branch", "main")
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    assert proc.wait(30) == "failed"
    assert "error: builder failed" in build.log_path.read_text()
    assert not build.result.exists()
    # a failed build may be started again
    assert started("branch", "main").status == "building"


def test_build_is_cancelled_with_its_whole_process_group(fake_nix, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_NIX", "hang")
    build = started()
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    child_file = tmp_path / "child.pid"
    deadline = time.monotonic() + 10
    while not child_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int(child_file.read_text())
    assert testdrive.get_build(build.id).running()
    with pytest.raises(TestDriveError, match="being built"):
        testdrive.remove_build(build)
    proc.cancel(grace=2)
    assert build.status == "cancelled" and not build.running()
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child), "the builder below nix keeps running"
    assert "Cancelled." in build.log_path.read_text()
    testdrive.remove_build(build)
    assert not build.path.exists()


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(") ", 1)[1][0] != "Z"
    except OSError:
        return False


def test_a_build_that_ended_while_nobody_watched(tmp_path):
    build = started()
    build.pid = 999_999_999  # no such process
    build.save()
    assert testdrive.list_builds()[0].status == "failed"
    build = testdrive.get_build(build.id)
    build.status = "building"
    store = tmp_path / "store" / "abc-umbriel"
    store.mkdir(parents=True)
    build.result.symlink_to(store)
    build.save()
    assert testdrive.list_builds()[0].status == "ok"


def test_remove_follows_no_links(tmp_path):
    build = started()
    store = tmp_path / "store" / "abc-umbriel"
    (store / "bin").mkdir(parents=True)
    (store / "bin" / "umbriel").write_text("x")
    build.result.symlink_to(store)
    build.config_dir.mkdir()
    (build.config_dir / "ro").mkdir()
    (build.config_dir / "ro").chmod(0o555)
    umbriel.use_binary(str(build.binary))
    with pytest.raises(TestDriveError, match="switch back"):
        testdrive.remove_build(build)
    umbriel.use_binary(None)
    testdrive.remove_build(build)
    assert not build.path.exists() and (store / "bin" / "umbriel").exists()


def test_news_of_a_pull_request():
    build = Build(id="pr-753-0123456", kind="pr", ref="753", sha=SHA, state="open")
    same = testdrive.news(build, ls=fake_ls({"refs/pull/753/head": SHA}), fetch=lambda url: PR_JSON)
    assert not same
    moved = testdrive.news(build, ls=fake_ls({"refs/pull/753/head": SHA2}),
                           fetch=lambda url: {**PR_JSON, "state": "closed", "merged_at": "2026-12-05T00:00:00Z"})
    assert moved.new_head == SHA2 and moved.state == "merged"
    assert "new commits (now fedcba9)" in moved.message(build) and "merged" in moved.message(build)
    # merged: where its changes are now (the base branch), to build that instead
    merged = testdrive.news(build, ls=fake_ls({"refs/pull/753/head": SHA}),
                            fetch=lambda url: {**PR_JSON, "state": "closed", "merged_at": "2026-12-05T00:00:00Z"})
    assert not merged.new_head and merged.state == "merged" and merged.base == "main"
    assert merged.message(build) == "The pull request was merged into main; its changes are in main now."
    closed = testdrive.news(build, ls=fake_ls({"refs/pull/753/head": SHA}),
                            fetch=lambda url: {**PR_JSON, "state": "closed"})
    assert closed.state == "closed" and not closed.base and not closed.new_head
    assert closed.message(build) == "The pull request was closed without merging."
    offline = testdrive.news(build, ls=lambda *p: (_ for _ in ()).throw(TestDriveError("offline")), fetch=no_fetch)
    assert not offline
    commit = Build(id="commit-0123456", kind="commit", ref=SHA, sha=SHA)
    assert not testdrive.news(commit, ls=lambda *p: pytest.fail("no lookup for a commit"), fetch=no_fetch)


def test_older_builds_of_the_same_pull_request():
    def made(kind, ref, sha, status="ok"):
        b = Build(id=testdrive.build_id(Ref(kind, ref), sha), kind=kind, ref=ref, sha=sha, status=status)
        b.path.mkdir(parents=True)
        b.save()
        return b

    old = made("pr", "947", SHA)
    failed = made("pr", "947", "1" * 40, status="failed")
    made("pr", "948", "2" * 40)
    made("branch", "947", "3" * 40)
    new = made("pr", "947", SHA2)
    assert sorted(b.id for b in testdrive.older_builds(new)) == sorted([old.id, failed.id])
    assert testdrive.older_builds(Build(id="commit-0123456", kind="commit", ref=SHA, sha=SHA)) == []


def test_check_sees_edits_of_a_file_included_from_outside(tmp_path, monkeypatch):
    """main -> ../other/a.toml -> b.toml: an unsaved edit of b.toml is what gets validated."""
    cdir = Path(os.environ["XDG_CONFIG_HOME"]) / "umbriel"
    other = cdir.parent / "other"
    cdir.mkdir(parents=True)
    other.mkdir()
    (cdir / "config.toml").write_text('[include]\nfiles = ["../other/a.toml"]\n')
    (other / "a.toml").write_text('[include]\nfiles = ["b.toml"]\n')
    (other / "b.toml").write_text("[layout]\ngap = 1\n")
    cfg = config.Config(cdir / "config.toml")
    b = next(f for f in cfg.files if f.path.name == "b.toml")
    b.set(("layout", "gap"), 7)
    seen = {}

    def check(path, **kw):
        main = config.Config(Path(path))
        seen["files"] = {f.path.name: f.real_path for f in main.files}
        seen["gap"] = main.merged()["layout"]["gap"]
        return umbriel.Validation([], "")
    monkeypatch.setattr(umbriel, "check", check)
    assert cfg.check().ok
    assert seen["gap"] == 7, seen
    assert not str(seen["files"]["b.toml"]).startswith(str(other)), seen
    assert "gap = 1" in (other / "b.toml").read_text()


# --------------------------------------------------------------------------- danger zone: the risk per source


def test_risk_is_accepted_per_source():
    pr, branch, commit = Ref("pr", "753"), Ref("branch", "main"), Ref("commit", SHA)
    assert not any(testdrive.risk_accepted(r) for r in (pr, branch, commit))
    testdrive.accept_risk(pr)
    testdrive.accept_risk(pr)  # once is enough
    assert testdrive.risk_accepted(pr) and not testdrive.risk_accepted(Ref("pr", "754"))
    assert not testdrive.risk_accepted(branch) and not testdrive.risk_accepted(Ref("branch", "753"))
    assert settings.get(testdrive.RISK_SETTING) == ["pr:753"]
    testdrive.accept_risk(commit)
    assert settings.get(testdrive.RISK_SETTING) == ["pr:753", f"commit:{SHA}"]
    # a source with a build (made before this question existed) was confirmed then
    b = Build(id=testdrive.build_id(branch, SHA2), kind="branch", ref="main", sha=SHA2)
    b.path.mkdir(parents=True)
    b.save()
    assert testdrive.risk_accepted(branch)
    # a broken setting counts as nothing accepted and is repaired on the next tick
    settings.set(testdrive.RISK_SETTING, "pr:753")
    assert not testdrive.risk_accepted(pr)
    testdrive.accept_risk(pr)
    assert settings.get(testdrive.RISK_SETTING) == ["pr:753"]


# --------------------------------------------------------------------------- start-script links in the home directory


def ok_build(kind, ref, sha=SHA) -> Build:
    b = Build(id=testdrive.build_id(Ref(kind, ref), sha), kind=kind, ref=ref, sha=sha, status="ok")
    b.path.mkdir(parents=True)
    b.save()
    b.start_script.write_text("#!/bin/sh\n")
    return b


@pytest.mark.parametrize("kind, ref, name", [
    ("pr", "1234", "umbriel-pr-1234.sh"), ("branch", "main", "umbriel-main.sh"),
    ("branch", "feat/blur v2", "umbriel-feat-blur-v2.sh"), ("branch", "../../x", "umbriel-x.sh"),
    ("branch", "release-1.2_rc", "umbriel-release-1.2_rc.sh"), ("branch", "ä/ö", "umbriel-branch.sh"),
    ("commit", SHA, f"umbriel-{SHA[:7]}.sh")])
def test_home_link_name(kind, ref, name):
    b = Build(id="x", kind=kind, ref=ref, sha=SHA)
    assert testdrive.home_link_name(b) == name and "/" not in name
    assert b.home_link == Path.home() / name


def test_home_link_made_shown_and_removed_with_the_build():
    b = ok_build("pr", "1234")
    assert b.tty_path() == b.start_path()  # no link yet: the long path
    assert testdrive.link_home(b) == Path.home() / "umbriel-pr-1234.sh"
    link = b.home_link
    assert link.is_symlink() and os.readlink(link) == str(b.start_script)
    assert b.tty_path() == "~/umbriel-pr-1234.sh" and not b.home_link_blocked()
    assert testdrive.link_home(b) == link  # again: nothing changes
    testdrive.prune_home_links()
    assert link.is_symlink()  # its build is there: kept
    testdrive.remove_build(b)
    assert not os.path.lexists(link) and not b.path.exists()


def test_home_link_made_when_the_build_finishes(monkeypatch):
    b = ok_build("branch", "feat/x")
    b.status = "building"
    monkeypatch.setattr(Build, "built", lambda self: True)
    monkeypatch.setattr(Build, "write_start_script", lambda self: True)
    b._finish(0)
    assert b.status == "ok" and os.readlink(b.home_link) == str(b.start_script)
    failed = ok_build("pr", "9")
    failed.status = "building"
    monkeypatch.setattr(Build, "built", lambda self: False)
    failed._finish(1)
    assert failed.status == "failed" and not os.path.lexists(failed.home_link)


def test_home_link_of_a_newer_build_moves_and_the_older_one_leaves_it():
    old = ok_build("pr", "753", SHA)
    new = ok_build("pr", "753", SHA2)
    testdrive.link_home(old)
    assert testdrive.link_home(new) == new.home_link == old.home_link
    assert os.readlink(new.home_link) == str(new.start_script)
    assert old.tty_path() == old.start_path() and new.tty_path() == "~/umbriel-pr-753.sh"
    assert not old.home_link_blocked()  # UmbrielMod's own link, of the newer build
    testdrive.remove_build(old)  # the link is the newer build's: it stays
    assert os.readlink(new.home_link) == str(new.start_script)
    assert not any(p.name.endswith(".tmp") for p in Path.home().iterdir())


@pytest.mark.parametrize("what", ["file", "dir", "foreign link", "relative link", "dangling foreign link"])
def test_home_link_never_replaces_what_is_not_its_own(what, tmp_path):
    b = ok_build("pr", "1234")
    path = b.home_link
    elsewhere = tmp_path / "mine.sh"
    elsewhere.write_text("mine\n")
    if what == "file":
        path.write_text("my own script\n")
    elif what == "dir":
        path.mkdir()
    elif what == "foreign link":
        path.symlink_to(elsewhere)
    elif what == "relative link":  # even one that looks like a start script, but is not absolute
        path.symlink_to(os.path.relpath(b.start_script, path.parent))
    else:
        path.symlink_to(tmp_path / "gone")
    before = os.readlink(path) if path.is_symlink() else None
    assert testdrive.link_home(b) is None
    assert b.home_link_blocked() and b.tty_path() == b.start_path()
    testdrive.remove_build(b)  # removing the build leaves it alone
    testdrive.prune_home_links()  # and so does the clean-up at start
    assert os.path.lexists(path)
    if before is not None:
        assert os.readlink(path) == before
    elif what == "file":
        assert path.read_text() == "my own script\n"
    assert elsewhere.read_text() == "mine\n"


def test_home_link_for_builds_made_before_it(monkeypatch):
    """refresh() links an older build where the name is free, never over an
    existing link: after the newer build of a pull request is removed, the
    older one gets the name back."""
    monkeypatch.setattr(Build, "write_start_script", lambda self: True)
    old = ok_build("pr", "753", SHA)
    new = ok_build("pr", "753", SHA2)
    testdrive.link_home(new)
    old.refresh()
    assert os.readlink(old.home_link) == str(new.start_script)  # not taken over
    testdrive.remove_build(new)
    old.refresh()
    assert os.readlink(old.home_link) == str(old.start_script)
    (Path.home() / "umbriel-main.sh").write_text("mine\n")
    ok_build("branch", "main").refresh()
    assert (Path.home() / "umbriel-main.sh").read_text() == "mine\n"


def test_prune_home_links_removes_only_links_to_builds_that_are_gone(tmp_path):
    kept = ok_build("pr", "1")
    gone = ok_build("branch", "main")
    testdrive.link_home(kept)
    testdrive.link_home(gone)
    shutil.rmtree(gone.path)  # removed by hand
    other = Path.home() / "umbriel-notes.sh"
    other.write_text("x\n")
    foreign = Path.home() / "umbriel-foreign.sh"
    foreign.symlink_to(tmp_path / "nothing")
    outside = Path.home() / "umbriel-outside.sh"  # looks like a start script, but not in the builds directory
    outside.symlink_to(tmp_path / "builds" / "pr-1-0123456" / "start")
    assert testdrive.prune_home_links() == [gone.home_link]
    assert not os.path.lexists(gone.home_link) and kept.home_link.is_symlink()
    assert other.read_text() == "x\n" and foreign.is_symlink() and outside.is_symlink()


def test_a_build_being_prepared_is_not_failed_nor_removed(tmp_path, monkeypatch, fake_nix):
    cdir = _config_with_data_inside(tmp_path, monkeypatch)
    seen = []

    def progress(_text: str) -> None:  # the Test Drive page lists the builds meanwhile
        build, = testdrive.list_builds()
        seen.append(build.status)
        with pytest.raises(TestDriveError, match="being built"):
            testdrive.remove_build(build)
        testdrive.attach(build).cancel()
        assert testdrive.get_build(build.id).status == "building"

    build = testdrive.prepare_build(Ref("pr", "947"), SHA, Meta(title="t"), cdir / "config.toml", progress=progress)
    assert seen == ["building"] and testdrive.get_build(build.id).running()
    proc = testdrive.BuildProcess(build, nix=fake_nix)
    proc.start()
    proc.wait(20)
    assert build.preparing == 0 and not build.running() and build.status != "building"


def test_a_build_whose_preparation_was_interrupted_counts_as_failed():
    build = testdrive.new_build(Ref("pr", "1"), SHA, Meta(title="t"))
    for pid in (os.getpid(), 2 ** 22 + 1):  # this process prepares nothing; no such process
        build.status, build.preparing = "building", pid
        build.save()
        assert testdrive.list_builds()[0].status == "failed"


def test_cancelling_a_build_that_is_over_keeps_its_result(monkeypatch):
    build = testdrive.new_build(Ref("pr", "1"), SHA, Meta(title="t"))
    monkeypatch.setattr(Build, "built", lambda self: True)
    monkeypatch.setattr(Build, "write_start_script", lambda self: False)
    testdrive.attach(build).cancel()
    assert build.status == "ok"


def test_the_nixos_entry_starts_the_session_configuration():
    build = Build(id="pr-753-0123456", kind="pr", ref="753", sha=SHA)
    line = next(x for x in build.nixos_snippet().splitlines() if x.strip().startswith("Exec="))
    assert f"/bin/env UMBRIELMOD_TEST_BUILD={build.path} " in line and line.endswith(f"-c {build.session_config}")


@pytest.mark.gtk
def test_saving_keeps_autostart_entries_switched_off(tmp_path):
    from umbrielmod.config import Config
    from umbrielmod.context import AppContext

    build = testdrive.new_build(Ref("pr", "1"), SHA, Meta(title="t"))
    build.config_dir.mkdir(exist_ok=True)
    build.config.write_text('[general]\nautostart = ["kitty", "foot"]\n')
    testdrive.set_autostart_keys(build, ["general.autostart"])
    testdrive.set_autostart(build, ["kitty", "foot"])
    ctx = AppContext(Config(build.config), None, None)
    ctx.build = testdrive.get_build(build.id)
    testdrive.set_autostart(testdrive.get_build(build.id), ["foot"])  # the page has an object of its own
    ctx.saved(None)
    session = build.session_config.read_text()
    assert "foot" in session and "kitty" not in session


def test_a_build_that_ends_while_it_is_cancelled_keeps_its_result(monkeypatch):
    build = testdrive.new_build(Ref("pr", "1"), SHA, Meta(title="t"))
    done: list[int] = []
    monkeypatch.setattr(Build, "running", lambda self: not done)
    monkeypatch.setattr(Build, "built", lambda self: bool(done))
    monkeypatch.setattr(Build, "write_start_script", lambda self: False)
    monkeypatch.setattr(testdrive, "cancel_pid", lambda pid, grace: done.append(pid))
    testdrive.attach(build).cancel()
    assert build.status == "ok"
