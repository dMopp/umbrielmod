"""AppStream metadata, desktop entry and PKGBUILD agree with the code and
the changelog, and tools/release.sh keeps them in step."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from umbrielmod import __version__

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.github.umbrielmod"
METAINFO = ROOT / "data" / f"{APP_ID}.metainfo.xml"
DESKTOP = ROOT / "data" / f"{APP_ID}.desktop"
AUR = ROOT / "packaging" / "aur"


def changelog_releases(text: str) -> list[tuple[str, str]]:
    return re.findall(r"^## \[([0-9.]+)\] - (\d{4}-\d{2}-\d{2})$", text, flags=re.M)


def metainfo_releases(text: str) -> list[tuple[str, str]]:
    root = ET.fromstring(text)
    return [(r.get("version"), r.get("date")) for r in root.iterfind("releases/release")]


def pkgbuild_value(text: str, key: str) -> str:
    return re.search(rf"^{key}=(.*)$", text, flags=re.M).group(1)


def srcinfo_values(text: str, key: str) -> list[str]:
    return re.findall(rf"^\s*{key} = (.*)$", text, flags=re.M)


# ------------------------------------------------------------------ metainfo and desktop entry


def test_metainfo_id_matches_the_app_and_the_desktop_entry():
    root = ET.fromstring(METAINFO.read_text())
    assert root.get("type") == "desktop-application"
    assert root.findtext("id") == APP_ID
    main = (ROOT / "umbrielmod" / "__main__.py").read_text()
    assert f'APP_ID = "{APP_ID}"' in main
    launchable = root.find("launchable")
    assert launchable.get("type") == "desktop-id" and launchable.text == DESKTOP.name
    desktop = dict(line.split("=", 1) for line in DESKTOP.read_text().splitlines() if "=" in line)
    assert desktop["Icon"] == APP_ID and desktop["StartupWMClass"] == APP_ID
    assert root.findtext("project_license") == "MIT"
    assert 'license = "MIT"' in (ROOT / "pyproject.toml").read_text()


def test_metainfo_releases_follow_the_changelog():
    releases = metainfo_releases(METAINFO.read_text())
    assert releases == changelog_releases((ROOT / "CHANGELOG.md").read_text())
    assert releases[0][0] == __version__


@pytest.mark.parametrize("tool, args, path", [
    ("appstreamcli", ["validate", "--no-net", "--pedantic"], METAINFO),
    ("desktop-file-validate", [], DESKTOP),
])
def test_metadata_validates(tool, args, path):
    if shutil.which(tool) is None:
        pytest.skip(f"needs {tool}")
    proc = subprocess.run([tool, *args, str(path)], capture_output=True, text=True,
                          env=dict(os.environ, LC_ALL="C"))
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ------------------------------------------------------------------ AUR package


def test_pkgbuild_builds_the_current_version():
    pkgbuild = (AUR / "PKGBUILD").read_text()
    srcinfo = (AUR / ".SRCINFO").read_text()
    assert pkgbuild_value(pkgbuild, "pkgver") == __version__
    assert srcinfo_values(srcinfo, "pkgver") == [__version__]
    assert pkgbuild_value(pkgbuild, "pkgrel") == srcinfo_values(srcinfo, "pkgrel")[0]
    assert f"umbrielmod::git+https://github.com/dMopp/umbrielmod.git#tag=v{__version__}" in srcinfo_values(
        srcinfo, "source")


def test_pkgbuild_source_is_the_repository_not_the_website():
    """makepkg reads ``source`` from PKGBUILD, not from .SRCINFO: expanded by
    bash it must be the GitHub repository (0.9.0 and 0.9.1 cloned the website)."""
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    out = subprocess.run(["bash", "-c", 'source ./PKGBUILD && printf "%s\\n" "${source[@]}"'], cwd=AUR,
                         capture_output=True, text=True, check=True).stdout.split()
    assert out[0] == f"umbrielmod::git+https://github.com/dMopp/umbrielmod.git#tag=v{__version__}"
    assert out[0] in srcinfo_values((AUR / ".SRCINFO").read_text(), "source")


def test_pkgbuild_installs_only_the_wheel_of_this_version(tmp_path):
    """makepkg keeps ``src/`` between builds, so ``dist/`` still holds the wheel
    of the previous release: package() must not pass that one to installer too."""
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    dist = tmp_path / "umbrielmod" / "dist"
    dist.mkdir(parents=True)
    wheel = f"umbrielmod-{__version__}-py3-none-any.whl"
    for name in ("umbrielmod-0.0.1-py3-none-any.whl", wheel):
        (dist / name).touch()
    package = tmp_path / "pkg" / "usr" / "lib" / "python3.14" / "site-packages" / "umbrielmod"
    package.mkdir(parents=True)  # what installer would create
    script = 'source "$1"; pkgdir="$PWD/pkg"; install() { :; }; python() { printf "%s\\n" "$@"; }; package'
    out = subprocess.run(["bash", "-ec", script, "bash", str(AUR / "PKGBUILD")], cwd=tmp_path,
                         capture_output=True, text=True, check=True).stdout.split()
    assert [arg for arg in out if arg.endswith(".whl")] == [f"dist/{wheel}"]


def test_pkgbuild_pins_the_release_signing_key():
    """prepare() checks the tag against packaging/aur/allowed_signers; it must
    be the project's key and match the checksum in PKGBUILD and .SRCINFO."""
    signers = AUR / "allowed_signers"
    assert signers.read_bytes() == (ROOT / "data" / "allowed_signers").read_bytes()
    digest = hashlib.sha256(signers.read_bytes()).hexdigest()
    assert f"'{digest}'" in (AUR / "PKGBUILD").read_text()
    assert srcinfo_values((AUR / ".SRCINFO").read_text(), "sha256sums") == ["SKIP", digest]
    assert "verify-tag" in (AUR / "PKGBUILD").read_text()


def test_gtksourceview_is_an_optional_dependency_everywhere():
    """The raw editor uses GtkSourceView 5 when it is there; every way of installing offers it."""
    pkgbuild = (AUR / "PKGBUILD").read_text()
    optional = "gtksourceview5: syntax highlighting and line numbers in the raw editor"
    assert f"optdepends=('{optional}')" in pkgbuild
    assert srcinfo_values((AUR / ".SRCINFO").read_text(), "optdepends") == [optional]
    assert "gtksourceview5" not in pkgbuild.split("optdepends=")[0]  # not a hard dependency
    assert (ROOT / "flake.nix").read_text().count("gtksourceview5") == 2  # the package and the dev shell
    installer = (ROOT / "install.sh").read_text()
    for package in ("gir1.2-gtksource-5", "gtksourceview5", "typelib-1_0-GtkSource-5", "gui-libs/gtksourceview:5"):
        assert package in installer
    assert "gir1.2-gtksource-5" in (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def test_install_command_needs_no_version_and_no_shell_variable():
    """fish does not set ``v=…``; an empty ``$v`` made bash run GitHub's 404 page. The
    one-liner loads the newest release's asset instead, and ``curl -f`` stops on errors."""
    command = "curl -fsSL https://github.com/dMopp/umbrielmod/releases/latest/download/install.sh | bash"
    readme = (ROOT / "README.md").read_text()
    site = (ROOT / "website" / "content" / "install.md").read_text()
    assert command in readme and command in site
    assert command.replace("curl -fsSL", "wget -qO-") in readme and command.replace("curl -fsSL", "wget -qO-") in site
    assert "curl -sSL" not in readme + site and "$v" not in readme + site  # no shell variable anywhere
    assert f"verify-tag v{__version__}" in readme and "verify-tag v{{< version >}}" in site
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert 'git show "$tag:install.sh" > "$RUNNER_TEMP/$tag/install.sh"' in workflow  # from the signed tag
    assert workflow.index('verify "$tag"') < workflow.index('git show "$tag:install.sh"')
    # releases are immutable: the asset must be part of the create call, never uploaded later
    assert '"$RUNNER_TEMP/$tag/install.sh"' in workflow.split("gh release create \"$tag\"", 1)[1].split("published", 1)[0]
    assert "gh release upload" not in workflow


# ------------------------------------------------------------------ install.sh


def user_data(app: Path) -> list[Path]:
    """What the user keeps in the directory the installer also puts the program in."""
    files = [app / "locale" / "de.po", app / "profiles" / "mine" / "profile.toml", app / "builds" / "pr-1" / "build.json"]
    for f in files:
        f.parent.mkdir(parents=True)
        f.write_text("mine")
    return files


def test_uninstall_keeps_what_the_user_made(tmp_path):
    app = tmp_path / "data" / "umbrielmod"
    kept = user_data(app)
    (app / "umbrielmod").mkdir()
    (app / "install.sh").write_text("x")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(tmp_path / "data")}
    proc = subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall"], env=env, check=True,
                          capture_output=True, text=True)
    assert [f.read_text() for f in kept] == ["mine"] * 3
    assert sorted(f.name for f in app.iterdir()) == ["builds", "locale", "profiles"]
    assert str(app) in proc.stdout  # says where they are


def test_uninstall_removes_the_metainfo(tmp_path):
    data = tmp_path / "data"
    meta = data / "metainfo" / METAINFO.name
    meta.parent.mkdir(parents=True)
    meta.write_text("x")
    other = data / "metainfo" / "org.example.other.metainfo.xml"
    other.write_text("x")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(data)}
    subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall"], env=env, check=True, capture_output=True)
    assert not meta.exists() and other.exists()


def test_installer_copies_the_metainfo():
    text = (ROOT / "install.sh").read_text()
    assert f'"$PREFIX/metainfo/{METAINFO.name}"' in text
    assert f"install -m 644 \"$APP_DIR/data/{METAINFO.name}\"" in text


# ------------------------------------------------------------------ tools/release.sh


def release_python() -> str:
    script = (ROOT / "tools" / "release.sh").read_text()
    return re.search(r"<<'PY'\n(.*?)\nPY\n", script, flags=re.S).group(1)


@pytest.fixture
def checkout(tmp_path):
    """The files the release step edits, with an entry under Unreleased."""
    for name in ["CHANGELOG.md", "README.md", "umbrielmod/__init__.py", f"data/{METAINFO.name}",
                 "packaging/aur/PKGBUILD", "packaging/aur/.SRCINFO"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    cl = tmp_path / "CHANGELOG.md"
    cl.write_text(cl.read_text().replace("## [Unreleased]\n", "## [Unreleased]\n\n### Added\n\n- Something.\n", 1))
    return tmp_path


def run_release(checkout: Path, version: str, date: str) -> subprocess.CompletedProcess:
    return subprocess.run(["python3", "-", version, date], input=release_python(), cwd=checkout,
                          capture_output=True, text=True)


def test_release_adds_the_metainfo_release_and_the_package_version(checkout):
    proc = run_release(checkout, "9.8.7", "2027-01-02")
    assert proc.returncode == 0, proc.stderr
    meta = (checkout / "data" / METAINFO.name).read_text()
    releases = metainfo_releases(meta)
    assert releases[0] == ("9.8.7", "2027-01-02")
    assert releases[1:] == metainfo_releases(METAINFO.read_text())
    assert releases == changelog_releases((checkout / "CHANGELOG.md").read_text())
    assert "https://github.com/dMopp/umbrielmod/releases/tag/v9.8.7" in meta
    # the new entry is indented like the others
    assert '\n  <releases>\n    <release version="9.8.7" date="2027-01-02">\n      <url' in meta
    assert '</release>\n    <release version="' + __version__ + '"' in meta

    pkgbuild = (checkout / "packaging" / "aur" / "PKGBUILD").read_text()
    srcinfo = (checkout / "packaging" / "aur" / ".SRCINFO").read_text()
    assert pkgbuild_value(pkgbuild, "pkgver") == "9.8.7" and pkgbuild_value(pkgbuild, "pkgrel") == "1"
    assert srcinfo_values(srcinfo, "pkgver") == ["9.8.7"] and srcinfo_values(srcinfo, "pkgrel") == ["1"]
    assert "umbrielmod::git+https://github.com/dMopp/umbrielmod.git#tag=v9.8.7" in srcinfo_values(srcinfo, "source")
    assert f"v{__version__}" not in srcinfo
    assert '__version__ = "9.8.7"' in (checkout / "umbrielmod" / "__init__.py").read_text()

    readme = (checkout / "README.md").read_text()
    assert "--branch v9.8.7 https://github.com/dMopp/umbrielmod.git umbrielmod-v9.8.7" in readme
    assert "cd umbrielmod-v9.8.7\n" in readme and "verify-tag v9.8.7\n" in readme
    assert "bash install.sh --version 9.8.7\n" in readme
    assert __version__ not in readme.split("## Installation")[1].split("Compare the fingerprint")[0]


def release_notes_command() -> str:
    """The awk program release.yml uses to cut a version's section out as release notes."""
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    return re.search(r"awk -v v=\"\$v\" '([^']*)' changelog.md > notes.md", workflow).group(1)


def test_release_keeps_a_highlights_section_for_the_release_notes(checkout):
    """A ``### Highlights`` block with a picture and a note above Added/Changed/Fixed goes into the
    version's section unchanged, and release.yml takes all of it as the release notes."""
    highlights = (
        "### Highlights\n\n**Something big.** Two sentences about it.\n\n"
        "> [!WARNING]\n> **Danger zone.** Read this first.\n\n"
        "![A picture of it](https://raw.githubusercontent.com/dMopp/umbrielmod/main/media/test-drive.gif)\n\n"
        "More: [documentation](https://dmopp.github.io/umbrielmod/docs/test-drive/).\n\n"
    )
    cl = checkout / "CHANGELOG.md"
    cl.write_text(cl.read_text().replace("## [Unreleased]\n\n", "## [Unreleased]\n\n" + highlights, 1))
    proc = run_release(checkout, "9.8.7", "2027-01-02")
    assert proc.returncode == 0, proc.stderr
    text = cl.read_text()
    assert "## [Unreleased]\n\n## [9.8.7] - 2027-01-02\n\n### Highlights\n" in text
    assert changelog_releases(text)[0] == ("9.8.7", "2027-01-02")

    awk = subprocess.run(["awk", "-v", "v=9.8.7", release_notes_command(), str(cl)],
                         capture_output=True, text=True, check=True)
    notes = awk.stdout.strip()
    assert notes.startswith("### Highlights\n\n**Something big.**")
    assert "> [!WARNING]\n> **Danger zone.**" in notes
    assert "![A picture of it](https://raw.githubusercontent.com/dMopp/umbrielmod/main/media/test-drive.gif)" in notes
    assert notes.index("### Highlights") < notes.index("### Added\n\n- Something.")
    assert f"## [{__version__}]" not in notes  # stops at the previous release


def test_release_refuses_a_version_the_metainfo_already_lists(checkout):
    before = {p: p.read_text() for p in checkout.rglob("*") if p.is_file()}
    proc = run_release(checkout, __version__, "2027-01-02")
    assert proc.returncode != 0 and "already lists release" in proc.stderr
    assert {p: p.read_text() for p in checkout.rglob("*") if p.is_file()} == before
