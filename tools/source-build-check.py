"""Umbriel Test Drive: source build of a real upstream state, run inside a
distribution container by tools/source-build-check.sh (never on the host).

    python3 source-build-check.py unavailable <ref>  # as the user: apt cannot provide everything
    python3 source-build-check.py check <ref>   # as the user: what is missing
    python3 source-build-check.py install       # as root: install it
    python3 source-build-check.py build <ref>   # as the user: build, check, entry
    python3 source-build-check.py foreign       # as root: a second user runs the start script
    python3 source-build-check.py remove        # as the user: remove the build and its entry

Only the backend is used (no GTK); the steps are the page's: resolve, prepare
(fetch, check), build, validate the copy, write the start script, add and
remove the login-screen entry (into a directory of the user, not
/usr/share/wayland-sessions), let a second user try the start script (it
must refuse), remove the build.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("UMBRIELMOD_SRC", "/src"))

from umbrielmod import testdrive  # noqa: E402
from umbrielmod import testdrive_source as source  # noqa: E402

PACKAGES = Path("/tmp/umbrielmod-packages.json")
BUILT = Path("/tmp/umbrielmod-build.json")  # the build step's build, for the next steps


def config() -> Path:
    path = Path.home() / ".config" / "umbriel" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[general]\nautostart = ["mako", "waybar"]\n', encoding="utf-8")
    return path


def look_up(text: str):
    ref = testdrive.parse_ref(text)
    sha = testdrive.resolve(ref)
    meta = testdrive.metadata(ref, sha)
    print(f"== {ref.label()} -> {sha} {meta.title!r} by {meta.author or '?'}", flush=True)
    return ref, sha, meta


def check(text: str) -> None:
    distro = testdrive.source_distro()
    print(f"== distribution: {distro}; backends: {testdrive.backends()}", flush=True)
    ref, sha, meta = look_up(text)
    try:
        build = testdrive.prepare_build(ref, sha, meta, config(), "source", lambda t: print("..", t, flush=True))
    except testdrive.MissingDependencies as exc:
        pkgs, unknown = exc.packages()
        print(f"== missing before the build ({len(exc.problems)}):")
        for p in exc.problems:
            print("   " + p.text())
        print("== install command: " + source.install_command(exc.distro, pkgs))
        print(f"== no package known for: {unknown}")
        print(f"== not available from the package sources: {[u.text() for u in exc.unavailable]}")
        PACKAGES.write_text(json.dumps({"packages": pkgs, "target": exc.distro.target}))
        assert not unknown, unknown
        assert not exc.unavailable, exc.unavailable
        assert not testdrive.builds_dir().joinpath(testdrive.build_id(ref, sha)).exists(), "left behind"
        return
    raise SystemExit(f"nothing missing on a fresh system? {build.id}")


def unavailable(text: str) -> None:
    """Debian 13 / Ubuntu 26.04 with their own package sources only: wlroots
    0.20 is reported as unavailable and there is nothing to install."""
    ref, sha, meta = look_up(text)
    try:
        testdrive.prepare_build(ref, sha, meta, config(), "source", lambda t: print("..", t, flush=True))
    except testdrive.MissingDependencies as exc:
        print(f"== without the NickH repository, {len(exc.problems)} missing; not available from the package sources:")
        for u in exc.unavailable:
            print("   " + u.text())
        assert "libwlroots-0.20-dev" in {u.package for u in exc.unavailable}, exc.unavailable
        # Ubuntu enables its own <codename>-backports by default: it may be the target, it lacks wlroots 0.20
        print(f"== install target: {exc.distro.target or '(none)'}")
        assert not testdrive.builds_dir().joinpath(testdrive.build_id(ref, sha)).exists(), "left behind"
        return
    raise SystemExit("everything available without the repository?")


def install() -> None:
    distro = source.detect_distro()
    wanted = json.loads(PACKAGES.read_text())
    distro = source.Distro(distro.id, distro.name, distro.manager, distro.codename, wanted["target"])
    argv = source.install_argv(distro, wanted["packages"])
    print("== as root in the container: " + " ".join(argv), flush=True)
    subprocess.run(argv, check=True, stdout=subprocess.DEVNULL)


def build(text: str) -> None:
    ref, sha, meta = look_up(text)
    b = testdrive.prepare_build(ref, sha, meta, config(), "source", lambda t: print("..", t, flush=True))
    print(f"== dependencies complete; {b.build_script}:\n" + b.build_script.read_text(), flush=True)
    proc = testdrive.BuildProcess(b)
    proc.start()
    status = proc.wait()
    log = b.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    print(f"== build {status}; build.log ({len(log)} lines):")
    print("\n".join("   | " + line for line in log))
    assert status == "ok", status
    assert not (b.path / "obj").exists() and not b.source_dir.exists(), "object or source directory left"
    version = subprocess.run([str(b.binary), "--version"], capture_output=True, text=True)
    print(f"== {b.binary} --version: {version.stdout.strip() or version.stderr.strip()}")
    print(f"== installed size: {testdrive.human_size(b.size())}")
    result = testdrive.check_config(b)
    print(f"== umbriel config validate (session file): ok={result.ok} {result.message(str(b.config_dir))[:300]}")
    assert result.ok
    assert b.write_start_script() and os.access(b.start_script, os.X_OK)
    print("== start script runs: " + b.start_command())
    head = b.start_script.read_text().splitlines()[:8]
    print(f"== start script of {testdrive.user_name()} (uid {os.getuid()}), its first lines:")
    print("\n".join("   | " + line for line in head))
    source.SESSIONS_DIR = sessions()
    source.SESSIONS_DIR.mkdir()
    entry = testdrive.add_session_entry(b)
    print(f"== login-screen entry {entry.name}:\n" + entry.read_text())
    assert testdrive.has_session_entry(b) and not testdrive.orphaned_entries()
    assert f", {testdrive.user_name()})" in entry.read_text()
    BUILT.write_text(json.dumps({"id": b.id, "start": str(b.start_script), "entry": str(entry)}))


def sessions() -> Path:
    return Path.home() / "wayland-sessions"  # not /usr/share: no pkexec in a container


def foreign() -> None:
    """As root: the second user ``other`` runs the first user's start script."""
    start = json.loads(BUILT.read_text())["start"]
    # the second user may read the script (homes and ~/.local are often closed
    # to others, which stops it earlier); it is the script that must refuse
    for directory in Path(start).parents:
        if directory == Path("/home"):
            break
        directory.chmod(directory.stat().st_mode | 0o001)
    Path(start).chmod(Path(start).stat().st_mode | 0o005)
    proc = subprocess.run(["su", "other", "-s", "/bin/sh", "-c", f"id -un; id -u; exec {shlex.quote(start)}"],
                          capture_output=True, text=True, timeout=60)
    print(f"== as the second user: {start}")
    print("\n".join("   | " + line for line in (proc.stdout + proc.stderr).splitlines()))
    print(f"== exit status {proc.returncode}")
    assert proc.returncode == 1 and "only that user can start it" in proc.stderr, proc


def remove(_ref: str = "") -> None:
    built = json.loads(BUILT.read_text())
    source.SESSIONS_DIR = sessions()
    b = testdrive.get_build(built["id"])
    entry = Path(built["entry"])
    testdrive.remove_build(b)
    assert not entry.exists() and not b.path.exists()
    print("== removed: build directory and its entry are gone; orphaned entries:", testdrive.orphaned_entries())


if __name__ == "__main__":
    steps = {"unavailable": unavailable, "check": check, "install": install, "build": build, "foreign": foreign, "remove": remove}
    steps[sys.argv[1]](*sys.argv[2:])
