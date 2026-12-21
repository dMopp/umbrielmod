"""Package-manager installations (Nix, PKGBUILD, pip): a hint on new releases, never a self-update."""

import json
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from umbrielmod import updater

ROOT = Path(__file__).resolve().parent.parent


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                    "-c", "tag.gpgsign=false", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture(autouse=True)
def no_launcher(monkeypatch):
    monkeypatch.delenv("UMBRIELMOD_MANAGED", raising=False)
    monkeypatch.delenv("UMBRIELMOD_TEST_VERSION", raising=False)


def site_packages(base: Path, *, installer: str | None = None, direct_url: dict | None = None) -> Path:
    """A fake site-packages with the umbrielmod package and, optionally, its dist-info."""
    site = base / "lib" / "python3.13" / "site-packages"
    (site / "umbrielmod").mkdir(parents=True)
    (site / "umbrielmod" / "__init__.py").write_text('__version__ = "0.6.1"\n')
    if installer is not None:
        info = site / "umbrielmod-0.6.1.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: umbrielmod\nVersion: 0.6.1\n")
        (info / "INSTALLER").write_text(installer + "\n")
        if direct_url is not None:
            (info / "direct_url.json").write_text(json.dumps(direct_url))
    return site


# ----------------------------------------------------------------- install_source


def test_launcher_install_is_managed(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.setenv("UMBRIELMOD_MANAGED", "1")
    assert updater.install_source(tmp_path) == "managed"


def test_source_checkout_is_dev(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text("")
    assert updater.install_source(tmp_path) == "dev"  # no launcher: never a hint
    assert updater.install_source(ROOT) == "dev"  # this checkout, run by the tests


def test_nix_store_path_is_nix(tmp_path, monkeypatch):
    store = tmp_path / "nix" / "store"
    monkeypatch.setattr(updater, "NIX_STORE", store)
    site = site_packages(store / "abc123-umbrielmod-0.6.1")
    assert updater.install_source(site) == "nix"
    monkeypatch.setattr(updater, "NIX_STORE", Path("/nix/store"))
    assert updater.install_source(Path("/nix/store/abc123-umbrielmod-0.6.1/lib/python3.13/site-packages")) == "nix"
    assert updater.install_source(Path("/nix/storex/lib/python3.13/site-packages")) != "nix"


def test_pacman_owned_system_install_is_aur(tmp_path, monkeypatch):
    usr = tmp_path / "usr"
    monkeypatch.setattr(updater, "SYSTEM_PREFIXES", (usr,))
    site = site_packages(usr, installer="installer")
    asked = []
    monkeypatch.setattr(updater, "_pacman_owns", lambda path: asked.append(path) or True)
    assert updater.install_source(site) == "aur"
    assert asked == [site / "umbrielmod" / "__init__.py"]
    monkeypatch.setattr(updater, "_pacman_owns", lambda path: False)
    assert updater.install_source(site) == "unknown"  # e.g. a Debian package: no hint


def test_package_marker_names_the_package_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_pacman_owns", lambda path: pytest.fail("the marker is enough"))
    site = site_packages(tmp_path / "usr")
    (site / "umbrielmod" / updater.PACKAGE_MARKER).write_text("aur\n")
    assert updater.install_source(site) == "aur"
    (site / "umbrielmod" / updater.PACKAGE_MARKER).write_text("something else\n")
    assert updater.install_source(site) == "unknown"


@pytest.mark.parametrize("installer", ["pip", "uv", "pipx"])
def test_pip_installs_are_pip(tmp_path, installer):
    site = site_packages(tmp_path / "venv", installer=installer,
                         direct_url={"url": "https://github.com/dMopp/umbrielmod.git", "vcs_info": {"vcs": "git"}})
    assert updater.install_source(site) == "pip"


def test_editable_install_is_not_pip(tmp_path):
    site = site_packages(tmp_path / "venv", installer="uv", direct_url={"url": "file:///src", "dir_info": {"editable": True}})
    assert updater.install_source(site) == "unknown"


def test_site_packages_without_metadata_is_unknown(tmp_path):
    assert updater.install_source(site_packages(tmp_path)) == "unknown"
    other = site_packages(tmp_path / "other", installer="conda")
    assert updater.install_source(other) == "unknown"


def test_pkgbuild_writes_the_package_marker(tmp_path):
    """The marker lines of package(), run on a fake $pkgdir, mark the installed package as "aur"."""
    pkgbuild = (ROOT / "packaging" / "aur" / "PKGBUILD").read_text()
    start = pkgbuild.index("  local pkg\n")
    snippet = pkgbuild[start:pkgbuild.index("  done\n", start) + len("  done\n")]
    site = site_packages(tmp_path / "pkg" / "usr")
    subprocess.run(["bash", "-euc", f"f() {{\n{snippet}}}\nf", "bash"], check=True,
                   env=dict(os.environ, pkgdir=str(tmp_path / "pkg")))
    assert (site / "umbrielmod" / updater.PACKAGE_MARKER).read_text() == "aur\n"
    assert updater.install_source(site) == "aur"


# ----------------------------------------------------------------- check_packaged


@pytest.fixture
def remote(tmp_path):
    """A bare repository with release tags, reached by URL like GitHub."""
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    git("commit", "-q", "--allow-empty", "-m", "one", cwd=src)
    bare = tmp_path / "remote.git"
    git("clone", "-q", "--bare", str(src), str(bare), cwd=tmp_path)

    def tag(*names):
        for name in names:
            git("tag", name, cwd=src)
        git("push", "-q", "--tags", str(bare), cwd=src)

    return SimpleNamespace(url=f"file://{bare}", tag=tag)


def test_packaged_check_compares_the_newest_release_with_the_version(remote, monkeypatch):
    monkeypatch.setattr("umbrielmod.__version__", "0.6.1")
    monkeypatch.setattr(updater, "apply", lambda *a, **k: pytest.fail("a check must not install"))
    info = updater.check_packaged("nix", remote.url)
    assert info is not None and not info.available and info.remote == ""  # no releases yet

    remote.tag("v0.6.0", "v0.6.1", "v0.7.0-rc1", "vnext")
    info = updater.check_packaged("nix", remote.url)
    assert not info.available and info.remote == "0.6.1"  # pre-releases and other tags do not count

    remote.tag("v0.10.0", "v0.9.1")
    info = updater.check_packaged("nix", remote.url)
    assert info.available and info.ref == "v0.10.0" and info.local == "0.6.1" and info.source == "nix"
    assert info.channel == "release"


def test_build_between_releases_is_only_told_about_a_newer_release(remote, monkeypatch):
    """The Nix input follows main: a build after v0.7.0 already says 0.7.1 or so."""
    remote.tag("v0.7.0")
    monkeypatch.setattr("umbrielmod.__version__", "0.7.1")
    assert not updater.check_packaged("nix", remote.url).available
    monkeypatch.setattr("umbrielmod.__version__", "0.7.0")
    assert not updater.check_packaged("nix", remote.url).available


def test_test_version_pretends_an_older_install(remote, monkeypatch):
    remote.tag("v0.6.1")
    monkeypatch.setattr("umbrielmod.__version__", "0.6.1")
    monkeypatch.setenv("UMBRIELMOD_TEST_VERSION", "0.6.0")
    info = updater.check_packaged("aur", remote.url)
    assert info.available and info.local == "0.6.0" and info.ref == "v0.6.1"


def test_packaged_check_offline_or_without_git_is_silent(tmp_path, monkeypatch):
    assert updater.check_packaged("nix", f"file://{tmp_path / 'missing.git'}") is None
    monkeypatch.setenv("PATH", str(tmp_path))  # no git
    assert updater.check_packaged("nix", "https://example.invalid/x.git") is None


def test_packaged_check_needs_no_checkout(remote, monkeypatch):
    """The URL is asked directly, not the origin of some checkout."""
    calls = []
    real = updater._git
    monkeypatch.setattr(updater, "_git", lambda root, *args, **kw: calls.append((root, args)) or real(root, *args, **kw))
    remote.tag("v1.0.0")
    assert updater.check_packaged("pip", remote.url).ref == "v1.0.0"
    assert calls == [(Path("/"), ("ls-remote", "--tags", "--refs", remote.url, "v*"))]
    assert updater.REPO_URL == "https://github.com/dMopp/umbrielmod.git"


# ----------------------------------------------------------------- never apply


@pytest.mark.parametrize("source", updater.PACKAGED)
def test_apply_never_runs_for_packaged_sources(tmp_path, monkeypatch, source):
    monkeypatch.setattr(updater, "_git", lambda *a, **k: pytest.fail("nothing may be fetched or run"))
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: pytest.fail("nothing may be run"))
    info = updater.UpdateInfo("release", "v9.0.0", "0.6.1", "9.0.0", source)
    ok, message = updater.apply(info, tmp_path)
    assert not ok and "package manager" in message
    # an info claiming "managed" does not help on a packaged installation either
    monkeypatch.setattr(updater, "install_source", lambda root=None: source)
    ok, message = updater.apply(updater.UpdateInfo("release", "v9.0.0", "0.6.1", "9.0.0"), tmp_path)
    assert not ok and "package manager" in message
    ok, _ = updater.apply(updater.UpdateInfo("branch", "main", "a", "b", "managed"), tmp_path, allow_unsigned=True)
    assert not ok


# ----------------------------------------------------------------- texts


def test_upgrade_steps_per_source():
    nix = "\n".join(cmd for _t, cmd in updater.upgrade_steps("nix", "v0.7.0"))
    assert "nix flake update umbrielmod\nsudo nixos-rebuild switch --flake ." in nix
    assert "home-manager switch --flake ." in nix and "nix profile upgrade umbrielmod" in nix
    # the package is not in the AUR: update the clone the PKGBUILD was built from, no AUR helper
    aur = updater.upgrade_steps("aur", "v0.7.0")
    assert [cmd for _t, cmd in aur] == ["git pull\nmakepkg -si"]
    assert "packaging/aur" in aur[0][0]
    assert not any(helper in text + cmd for text, cmd in aur for helper in ("paru", "yay", "-Syu"))
    assert "AUR" not in updater.source_name("aur")
    pip = [cmd for _t, cmd in updater.upgrade_steps("pip", "v0.7.0")]
    spec = '"git+https://github.com/dMopp/umbrielmod.git@v0.7.0"'
    assert pip == [f"pipx install --force {spec}", f"uv tool install --force {spec}", f"pip install --upgrade {spec}"]
    for source in ("managed", "dev", "unknown"):
        assert updater.upgrade_steps(source, "v0.7.0") == []
    for source in updater.PACKAGED:
        assert all(text and cmd for text, cmd in updater.upgrade_steps(source, "v0.7.0"))
        assert updater.source_name(source) != source


def test_nix_docs_name_the_flakes_binary_cache():
    """README and install page set up the cache flake.nix names, with its key."""
    flake = (ROOT / "flake.nix").read_text()
    url = re.search(r'extra-substituters = \[ "([^"]+)" \]', flake).group(1)
    key = re.search(r'"(umbrielmod\.cachix\.org-1:[^"]+)"', flake).group(1)
    for doc in (ROOT / "README.md", ROOT / "website" / "content" / "install.md"):
        text = doc.read_text()
        assert f'extra-substituters = [ "{url}" ];' in text, doc
        assert f'extra-trusted-public-keys = [ "{key}" ];' in text, doc
        assert "cachix use umbrielmod" in text, doc


def test_nix_input_name_matches_the_readme():
    """The flake input is called what the README tells people to call it."""
    readme = (ROOT / "README.md").read_text()
    assert 'inputs.umbrielmod.url = "github:dMopp/umbrielmod/cachix";' in readme  # follows releases
    assert "nix profile add github:dMopp/umbrielmod" in readme  # profile element: umbrielmod
    for _text, cmd in updater.upgrade_steps("nix", "v1.0.0"):
        assert "umbrielmod" in cmd or cmd.startswith("home-manager")


def test_hint_texts_are_translated():
    from umbrielmod import i18n

    english = {source: updater.upgrade_steps(source, "v1.0.0") for source in updater.PACKAGED}
    try:
        assert i18n.load("de") == "de"
        for source, steps in english.items():
            german = updater.upgrade_steps(source, "v1.0.0")
            assert [cmd for _t, cmd in german] == [cmd for _t, cmd in steps]  # commands stay as they are
            assert all(de != en for (de, _c), (en, _d) in zip(german, steps, strict=True)), source
    finally:
        i18n.load("en")


# ----------------------------------------------------------------- window logic


def _sync(monkeypatch, window):
    class Thread:  # run the background work right away
        def __init__(self, target, daemon=False):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(window, "threading", SimpleNamespace(Thread=Thread))
    monkeypatch.setattr(window, "GLib", SimpleNamespace(idle_add=lambda f, *a: f(*a)))
    monkeypatch.setattr(window.MainWindow, "_current", None)
    monkeypatch.setattr(window.MainWindow, "_update_installed", "")
    monkeypatch.setattr(window.MainWindow, "_update_offer", None)


@pytest.mark.gtk
@pytest.mark.parametrize("source", updater.PACKAGED)
def test_window_offers_a_hint_for_packaged_installs(monkeypatch, source):
    from umbrielmod import window

    info = updater.UpdateInfo("release", "v9.0.0", "0.6.1", "9.0.0", source)
    monkeypatch.setattr(updater, "install_source", lambda root=None: source)
    monkeypatch.setattr(updater, "check", lambda *a, **k: pytest.fail("no checkout to look at"))
    monkeypatch.setattr(updater, "check_packaged", lambda src, *a, **k: info if src == source else None)
    monkeypatch.setattr(updater, "apply", lambda *a, **k: pytest.fail("a package install never updates itself"))
    _sync(monkeypatch, window)
    offered, helped = [], []
    stub = SimpleNamespace(toast=lambda _m: None, _offer_update=offered.append, show_update_help=helped.append,
                           restart=lambda: pytest.fail("nothing was installed"))
    window.MainWindow.check_updates(stub, quiet=True)
    assert offered == [info]
    window.MainWindow._update_offer = info
    window.MainWindow._on_update_banner(stub)  # the banner's button: the how-to, not an install
    window.MainWindow.install_update(stub, info)  # even if called directly
    assert helped == [info, info]


@pytest.mark.gtk
@pytest.mark.parametrize("source,checks", [("managed", True), ("nix", True), ("dev", False), ("unknown", False)])
def test_window_checks_only_where_it_can_tell_something(monkeypatch, source, checks):
    from umbrielmod import window

    monkeypatch.setattr(updater, "install_source", lambda root=None: source)
    assert (window.MainWindow._update_source() is not None) is checks
