"""Umbriel Test Drive: source build of a real upstream state, run inside a
distribution container by tools/source-build-check.sh (never on the host).

    python3 source-build-check.py check <ref>   # as the user: what is missing
    python3 source-build-check.py install       # as root: install it
    python3 source-build-check.py build <ref>   # as the user: build, check, entry, remove

Only the backend is used (no GTK); the steps are the page's: resolve, prepare
(fetch, check), build, validate the copy, write the start script, add and
remove the login-screen entry (into a directory of the user, not
/usr/share/wayland-sessions), remove the build.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("UMBRIELMOD_SRC", "/src"))

from umbrielmod import testdrive  # noqa: E402
from umbrielmod import testdrive_source as source  # noqa: E402

PACKAGES = Path("/tmp/umbrielmod-packages.json")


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
        print("== install command: " + source.install_command(distro, pkgs))
        print(f"== no package known for: {unknown}")
        PACKAGES.write_text(json.dumps(pkgs))
        assert not unknown, unknown
        assert not testdrive.builds_dir().joinpath(testdrive.build_id(ref, sha)).exists(), "left behind"
        return
    raise SystemExit(f"nothing missing on a fresh system? {build.id}")


def install() -> None:
    distro = source.detect_distro()
    argv = source.install_argv(distro, json.loads(PACKAGES.read_text()))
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
    source.SESSIONS_DIR = Path.home() / "wayland-sessions"  # not /usr/share: no pkexec in a container
    source.SESSIONS_DIR.mkdir()
    entry = testdrive.add_session_entry(b)
    print(f"== login-screen entry {entry.name}:\n" + entry.read_text())
    assert testdrive.has_session_entry(b) and not testdrive.orphaned_entries()
    testdrive.remove_build(b)
    assert not entry.exists() and not b.path.exists()
    print("== removed: build directory and its entry are gone; orphaned entries:", testdrive.orphaned_entries())


if __name__ == "__main__":
    {"check": check, "install": install, "build": build}[sys.argv[1]](*sys.argv[2:])
