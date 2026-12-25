import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from umbrielmod import updater


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args], cwd=cwd, check=True,
                   capture_output=True)


def test_check_detects_new_remote_commit(tmp_path: Path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    (src / "f").write_text("1")
    git("add", "f", cwd=src)
    git("commit", "-qm", "one", cwd=src)
    git("clone", "-q", "--bare", str(src), str(tmp_path / "remote.git"), cwd=tmp_path)
    git("clone", "-q", "--depth", "1", f"file://{tmp_path / 'remote.git'}", str(tmp_path / "app"), cwd=tmp_path)
    app = tmp_path / "app"

    monkeypatch.delenv("UMBRIELMOD_MANAGED", raising=False)
    assert not updater.is_managed(app)
    monkeypatch.setenv("UMBRIELMOD_MANAGED", "1")
    monkeypatch.setenv("UMBRIELMOD_CHANNEL", "branch")
    monkeypatch.setenv("UMBRIELMOD_BRANCH", "main")
    assert updater.is_managed(app)

    assert not updater.check(app).available
    (src / "f").write_text("2")
    git("commit", "-qam", "two", cwd=src)
    git("push", "-q", str(tmp_path / "remote.git"), "main", cwd=src)
    info = updater.check(app)
    assert info.available and info.branch == "main"


def test_check_offline_returns_none(tmp_path: Path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    git("init", "-q", cwd=app)
    assert updater.check(app) is None  # no commit, no origin


def test_release_channel_compares_tags(tmp_path: Path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    (src / "f").write_text("1")
    git("add", "f", cwd=src)
    git("commit", "-qm", "one", cwd=src)
    git("tag", "v0.2.0", cwd=src)
    git("clone", "-q", "--bare", str(src), str(tmp_path / "remote.git"), cwd=tmp_path)
    git("clone", "-q", "--depth", "1", "--branch", "v0.2.0", f"file://{tmp_path / 'remote.git'}",
        str(tmp_path / "app"), cwd=tmp_path)
    app = tmp_path / "app"
    monkeypatch.setenv("UMBRIELMOD_MANAGED", "1")
    monkeypatch.delenv("UMBRIELMOD_CHANNEL", raising=False)  # old launchers → release channel
    monkeypatch.setattr("umbrielmod.__version__", "0.2.0")

    info = updater.check(app)
    assert info.channel == "release" and not info.available

    git("commit", "--allow-empty", "-qm", "main moves on", cwd=src)
    git("push", "-q", str(tmp_path / "remote.git"), "main", cwd=src)
    assert not updater.check(app).available  # unreleased commits are ignored

    for tag in ("v0.10.0", "v0.9.1"):
        git("tag", tag, cwd=src)
    git("push", "-q", "--tags", str(tmp_path / "remote.git"), cwd=src)
    info = updater.check(app)
    assert info.available and info.ref == "v0.10.0" and info.remote == "0.10.0"
    assert updater.summary(app) == "v0.2.0"


def test_parse_version_orders_numerically():
    assert updater.parse_version("0.10.0") > updater.parse_version("v0.9.9") > updater.parse_version("0.9")


# ------------------------------------------------------------------ signed releases
#
# A throw-away SSH key made in tmp_path signs the tags; never a key of the user.

CLEAN_GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def keygen(path: Path) -> Path:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(path)], check=True)
    return path


def signers_line(key: Path, principal: str = "release@test") -> str:
    return f'{principal} namespaces="git" ' + " ".join(Path(f"{key}.pub").read_text().split()[:2]) + "\n"


def sgit(*args, cwd, key: Path | None = None) -> str:
    """git with an isolated configuration, signing with ``key`` if given."""
    opts = ["-c", "user.name=t", "-c", "user.email=release@test", "-c", "commit.gpgsign=false",
            "-c", "tag.gpgsign=false", "-c", "gpg.format=ssh"]
    if key is not None:
        opts += ["-c", f"user.signingkey={key}"]
    return subprocess.run(["git", *opts, *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=dict(os.environ, **CLEAN_GIT)).stdout.strip()


class Release:
    """A source repo, its bare remote and an installation checked out at v0.1.0.
    Every install.sh records in ``ran`` that it was executed."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.key = keygen(tmp / "release_key")
        self.foreign = keygen(tmp / "foreign_key")
        self.ran = tmp / "install-ran"
        self.src = tmp / "src"
        self.remote = tmp / "remote.git"
        self.src.mkdir()
        sgit("init", "-q", "-b", "main", cwd=self.src)
        self.commit("0.1.0", signers_line(self.key))
        sgit("tag", "-s", "-m", "UmbrielMod 0.1.0", "v0.1.0", cwd=self.src, key=self.key)
        sgit("clone", "-q", "--bare", str(self.src), str(self.remote), cwd=tmp)
        self.app = tmp / "app"
        sgit("clone", "-q", "--depth", "1", "--branch", "v0.1.0", f"file://{self.remote}", str(self.app), cwd=tmp)

    def commit(self, version: str, signers: str) -> None:
        (self.src / "data").mkdir(exist_ok=True)
        (self.src / "data" / "allowed_signers").write_text(signers)
        (self.src / "install.sh").write_text(f"#!/bin/bash\necho {version} >> '{self.ran}'\n")
        sgit("add", "-A", cwd=self.src)
        sgit("commit", "-qm", version, cwd=self.src)

    def publish(self, *refs: str) -> None:
        sgit("push", "-q", "--force", str(self.remote), *refs, cwd=self.src)

    def apply(self, tag: str = "v0.2.0", **kw):
        return updater.apply(updater.UpdateInfo("release", tag, "0.1.0", tag[1:]), self.app, **kw)


@pytest.fixture
def release(tmp_path):
    if shutil.which("ssh-keygen") is None:
        pytest.skip("needs ssh-keygen")
    return Release(tmp_path)


def test_signed_release_is_installed(release):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert ok, log
    assert 'Good "git" signature for release@test' in log
    assert release.ran.read_text() == "0.2.0\n"


def test_unsigned_release_is_refused(release):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-a", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert not ok and "not signed by a trusted key" in log
    assert not release.ran.exists()


def test_release_signed_with_a_foreign_key_is_refused(release):
    # the new version trusts the foreign key itself – that must not count:
    # the trust anchor is the installed version's allowed_signers
    release.commit("0.2.0", signers_line(release.foreign))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.foreign)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert not ok and "not signed by a trusted key" in log
    assert not release.ran.exists()


def test_manipulated_tag_is_refused(release):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    good = sgit("rev-parse", "HEAD", cwd=release.src)
    release.commit("evil", signers_line(release.key))
    evil = sgit("rev-parse", "HEAD", cwd=release.src)
    # same signature, but the tag now points to another commit
    tag = sgit("cat-file", "tag", "v0.2.0", cwd=release.src).replace(f"object {good}", f"object {evil}")
    forged = subprocess.run(["git", "mktag"], cwd=release.src, input=tag + "\n", check=True, capture_output=True,
                            text=True, env=dict(os.environ, **CLEAN_GIT)).stdout.strip()
    sgit("tag", "-f", "v0.2.0", forged, cwd=release.src)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert not ok and "not signed by a trusted key" in log
    assert not release.ran.exists()


def test_old_signed_tag_under_a_new_name_is_refused(release):
    # v0.1.0's validly signed tag object, pushed as v0.3.0
    obj = sgit("rev-parse", "v0.1.0", cwd=release.src)
    sgit("update-ref", "refs/tags/v0.3.0", obj, cwd=release.src)
    release.publish("v0.3.0")
    ok, log = release.apply("v0.3.0")
    assert not ok and "not v0.3.0" in log
    assert not release.ran.exists()


def test_existing_local_tag_is_not_overwritten(release):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    sgit("fetch", "-q", "--depth", "1", "origin", "tag", "v0.2.0", cwd=release.app)
    before = sgit("rev-parse", "v0.2.0", cwd=release.app)
    # the remote tag is replaced afterwards (signed, even): the fetch must not take it
    release.commit("0.2.0-other", signers_line(release.key))
    sgit("tag", "-f", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert not ok and "clobber" in log
    assert sgit("rev-parse", "v0.2.0", cwd=release.app) == before
    assert not release.ran.exists()


def test_installation_without_trust_anchor_refuses(release):
    (release.app / "data" / "allowed_signers").unlink()
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert not ok and "allowed_signers" in log
    assert not release.ran.exists()


def test_branch_channel_is_only_installed_on_request(release):
    release.commit("dev", signers_line(release.key))
    release.publish("main")
    info = updater.UpdateInfo("branch", "main", "x", sgit("rev-parse", "HEAD", cwd=release.src))
    ok, log = updater.apply(info, release.app)
    assert not ok and "not signed" in log and not release.ran.exists()
    ok, log = updater.apply(info, release.app, allow_unsigned=True)
    assert ok, log
    assert release.ran.read_text() == "dev\n"


def test_check_never_installs(release, monkeypatch):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    monkeypatch.setenv("UMBRIELMOD_MANAGED", "1")
    monkeypatch.delenv("UMBRIELMOD_CHANNEL", raising=False)
    monkeypatch.setattr("umbrielmod.__version__", "0.1.0")
    monkeypatch.setattr(updater, "apply", lambda *a, **k: pytest.fail("check() must not install"))
    info = updater.check(release.app)
    assert info.available and info.ref == "v0.2.0"
    assert not release.ran.exists()


@pytest.mark.gtk
def test_window_check_updates_only_offers(monkeypatch):
    from umbrielmod import window

    info = updater.UpdateInfo("release", "v9.0.0", "0.1.0", "9.0.0")
    monkeypatch.setattr(updater, "is_managed", lambda *a: True)
    monkeypatch.setattr(updater, "check", lambda *a, **k: info)
    monkeypatch.setattr(updater, "apply", lambda *a, **k: pytest.fail("a check must not install"))

    class Thread:  # run the background work right away
        def __init__(self, target, daemon=False):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(window, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(window, "GLib", SimpleNamespace(idle_add=lambda f, *a: f(*a)))
    monkeypatch.setattr(window.MainWindow, "_current", None)
    monkeypatch.setattr(window.MainWindow, "_update_installed", "")
    offered = []
    stub = SimpleNamespace(toast=lambda _m: None, _offer_update=offered.append)
    window.MainWindow.check_updates(stub, quiet=True)
    window.MainWindow.check_updates(stub, quiet=False)
    assert offered == [info, info]


@pytest.mark.parametrize("signed", [True, False])
def test_installer_verifies_the_tag_before_switching(release, signed):
    """install.sh --install --skip-deps (what the updater runs) on an existing
    checkout: the tag must verify against the installed allowed_signers."""
    data = release.tmp / "data-home"
    app = data / "umbrielmod"
    sgit("clone", "-q", "--depth", "1", "--branch", "v0.1.0", f"file://{release.remote}", str(app), cwd=release.tmp)
    release.commit("0.2.0", signers_line(release.key))
    if signed:
        sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    else:
        sgit("tag", "-a", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src)
    release.publish("main", "v0.2.0")
    before = sgit("rev-parse", "HEAD", cwd=app)
    env = dict(os.environ, **CLEAN_GIT, HOME=str(release.tmp / "home"), XDG_DATA_HOME=str(data),
               UMBRIELMOD_REPO=f"file://{release.remote}")
    proc = subprocess.run(["bash", str(Path(updater.ROOT) / "install.sh"), "--install", "--skip-deps",
                           "--version", "0.2.0"], env=env, capture_output=True, text=True, timeout=120)
    out = proc.stdout + proc.stderr
    # verified and switched; the fake release has no Python project, so the setup fails after that
    assert proc.returncode != 0 and sgit("rev-parse", "HEAD", cwd=app) == before
    if signed:
        assert "v0.2.0 is signed by a trusted key" in out and "Updated" in out, out
    else:
        assert "not signed by a trusted key" in out, out
        assert sgit("tag", "-l", "v0.2.0", cwd=app) == ""  # the corrected release can be fetched


def test_installing_over_a_data_directory_keeps_what_the_user_made(release):
    """Profiles and test builds of a packaged UmbrielMod lie where the installer puts its checkout."""
    data = release.tmp / "data-home"
    app = data / "umbrielmod"
    kept = [app / "profiles" / "mine" / "profile.toml", app / "builds" / "pr-1" / "build.json", app / "locale" / "de.po"]
    for f in kept:
        f.parent.mkdir(parents=True)
        f.write_text("mine")
    (app / "left-over").write_text("of an installation that failed")
    env = dict(os.environ, **CLEAN_GIT, HOME=str(release.tmp / "home"), XDG_DATA_HOME=str(data),
               UMBRIELMOD_REPO=f"file://{release.remote}")
    proc = subprocess.run(["bash", str(Path(updater.ROOT) / "install.sh"), "--install", "--skip-deps",
                           "--version", "0.1.0"], env=env, capture_output=True, text=True, timeout=120)
    assert "Cloned to" in proc.stdout, proc.stdout + proc.stderr
    assert [f.read_text() for f in kept] == ["mine"] * 3
    assert (app / ".git").is_dir() and (app / "install.sh").is_file()
    assert not (app / "left-over").exists() and not (data / "umbrielmod.new").exists()


@pytest.mark.gtk
def test_banner_names_the_version_like_the_installed_summary(tmp_path):
    """"Update v0.6.2 available" and "updated (v0.6.2)" use the same spelling."""
    from umbrielmod.window import MainWindow

    git("init", "-q", "-b", "main", cwd=tmp_path)
    git("commit", "-q", "--allow-empty", "-m", "release", cwd=tmp_path)
    git("tag", "-a", "-m", "UmbrielMod 0.6.2", "v0.6.2", cwd=tmp_path)
    offered = MainWindow._update_label(updater.UpdateInfo("release", "v0.6.2", "0.6.1", "0.6.2"))
    assert offered == updater.summary(tmp_path) == "v0.6.2"


def installed(release, data: Path) -> Path:
    """v0.1.0 as install.sh leaves it below ``data``, with an environment that works."""
    app = data / "umbrielmod"
    sgit("clone", "-q", "--depth", "1", "--branch", "v0.1.0", f"file://{release.remote}", str(app), cwd=release.tmp)
    python = app / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nexit 0\n")
    python.chmod(0o755)
    return app


def run_installer(release, uv: str = "exit 0", **env) -> tuple[int, str]:
    stubs = release.tmp / "stubs"
    stubs.mkdir()
    (stubs / "uv").write_text(f"#!/bin/sh\n{uv}\n")
    (stubs / "uv").chmod(0o755)
    env = {**os.environ, **CLEAN_GIT, "HOME": str(release.tmp / "home"),
           "UMBRIELMOD_REPO": f"file://{release.remote}", "PATH": f"{stubs}:{os.environ['PATH']}", **env}
    proc = subprocess.run(["bash", str(Path(updater.ROOT) / "install.sh"), "--install", "--skip-deps"],
                          env=env, capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout + proc.stderr


def new_release(release) -> str:
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    return sgit("rev-parse", "HEAD", cwd=release.src)


@pytest.mark.parametrize("works", [True, False])
def test_a_failed_update_keeps_the_installed_version(release, works):
    data = release.tmp / "data-home"
    app = installed(release, data)
    before, new = sgit("rev-parse", "HEAD", cwd=app), new_release(release)
    code, out = run_installer(release, "exit 0" if works else "exit 3", XDG_DATA_HOME=str(data))
    assert ("Environment ready" in out) == works, out
    assert sgit("rev-parse", "HEAD", cwd=app) == (new if works else before)
    if not works:
        assert code == 3 and "0.1.0" in (app / "install.sh").read_text() and "stays installed" in out


def test_a_failed_update_restores_the_dependencies_too(release):
    """The new version's are installed already when it turns out that it does not start."""
    data, log = release.tmp / "data-home", release.tmp / "synced"
    app = installed(release, data)
    (app / ".venv" / "bin" / "python").write_text('#!/bin/sh\ncase "$2" in *umbrielmod*) exit 1;; esac\n')
    before, new = sgit("rev-parse", "HEAD", cwd=app), new_release(release)
    code, out = run_installer(release, f"git rev-parse HEAD >> '{log}'", XDG_DATA_HOME=str(data))
    assert code != 0 and "Environment check failed" in out and "stays installed" in out, out
    assert log.read_text().split() == [new, before]


def test_an_update_goes_where_the_running_version_is(release):
    app = installed(release, release.tmp / "first")
    new = new_release(release)
    other = release.tmp / "second"  # XDG_DATA_HOME is another one than when it was installed
    code, out = run_installer(release, XDG_DATA_HOME=str(other), UMBRIELMOD_UPDATE_DIR=str(app))
    assert "is signed by a trusted key" in out, out
    assert sgit("rev-parse", "HEAD", cwd=app) == new and not (other / "umbrielmod").exists()


def test_an_update_never_clones(release):
    app = release.tmp / "first" / "umbrielmod"
    app.mkdir(parents=True)
    (app / "mine").write_text("x")
    code, out = run_installer(release, UMBRIELMOD_UPDATE_DIR=str(app))
    assert code != 0 and "is not an installation" in out, out
    assert (app / "mine").exists() and not (app / ".git").exists()


def test_the_updater_names_its_own_directory(release):
    (release.src / "install.sh").write_text(f"#!/bin/bash\necho \"$UMBRIELMOD_UPDATE_DIR\" >> '{release.ran}'\n")
    sgit("commit", "-qam", "0.2.0", cwd=release.src)
    sgit("tag", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert ok, log
    assert release.ran.read_text() == f"{release.app}\n"


def test_without_network_the_installer_says_so(release):
    """Not the unsigned main branch, and not silence."""
    code, out = run_installer(release, UMBRIELMOD_REPO=f"file://{release.tmp}/nowhere", XDG_DATA_HOME=str(release.tmp / "d"))
    assert code != 0 and "latest release" in out and "main branch" not in out, out


def test_a_release_signed_later_can_be_installed(release):
    release.commit("0.2.0", signers_line(release.key))
    sgit("tag", "-a", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src)
    release.publish("main", "v0.2.0")
    assert not release.apply()[0]
    sgit("tag", "-f", "-s", "-m", "UmbrielMod 0.2.0", "v0.2.0", cwd=release.src, key=release.key)
    release.publish("main", "v0.2.0")
    ok, log = release.apply()
    assert ok, log
