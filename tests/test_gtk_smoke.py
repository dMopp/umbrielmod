"""Real GTK widgets on a private, headless Broadway display.

Each check runs in a child process (``tests/_gtk_smoke_child.py``) with its own
``gtk4-broadwayd``, its own runtime directory and no ``WAYLAND_DISPLAY`` or
``DISPLAY``, so it can never reach the desktop session of the person running
the tests. Without ``gtk4-broadwayd`` (Debian: ``libgtk-4-bin``) the checks are
skipped, unless ``UMBRIELMOD_REQUIRE_GTK_SMOKE=1`` (set in CI) makes that a
failure, so the checks cannot be skipped there unnoticed. The main-window check
needs the ``umbriel`` binary and is skipped without it in any case.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.gtk

ROOT = Path(__file__).resolve().parent.parent
CHILD = Path(__file__).resolve().parent / "_gtk_smoke_child.py"
SKIP = 77
REQUIRED = os.environ.get("UMBRIELMOD_REQUIRE_GTK_SMOKE") == "1"


def _unavailable(reason: str):
    if REQUIRED:
        pytest.fail(f"{reason} (UMBRIELMOD_REQUIRE_GTK_SMOKE=1)")
    pytest.skip(reason)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def broadway(tmp_path_factory):
    """Environment for a child process on its own Broadway display."""
    daemon = shutil.which("gtk4-broadwayd")
    if daemon is None:
        _unavailable("gtk4-broadwayd not found")
    runtime = tmp_path_factory.mktemp("runtime")
    runtime.chmod(0o700)
    env = {k: v for k, v in os.environ.items()
           if k not in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY", "GDK_BACKEND", "BROADWAY_DISPLAY")}
    env["XDG_RUNTIME_DIR"] = str(runtime)  # not the session's: its compositor socket lives there
    log = tmp_path_factory.mktemp("broadway") / "broadwayd.log"  # a file: an unread pipe could fill up
    with log.open("wb") as out:
        proc = subprocess.Popen([daemon, "--address", "127.0.0.1", "--port", str(_free_port()), ":5"],
                                env=env, stdout=out, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 10
    while not any(runtime.glob("broadway*.socket")):
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            proc.wait(timeout=10)
            _unavailable(f"gtk4-broadwayd did not start: {log.read_text(errors='replace')[-300:]}")
        time.sleep(0.05)
    env.update(GDK_BACKEND="broadway", BROADWAY_DISPLAY=":5", UMBRIELMOD_NO_UPDATE="1",
               PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")])))
    yield env
    proc.terminate()
    proc.wait(timeout=10)


@pytest.mark.parametrize("check", ["raw_pending", "raw_file_switch", "raw_discard", "main_window", "broken_start",
                                   "restart_hint", "outputs_confirm", "outputs_close", "keybind_values", "option_values", "outputs_undo",
                                   "outputs_profile", "rules_from_open", "update_hint",
                                   "diagnostics", "rowless_diagnostics", "raw_sourceview", "raw_fallback",
                                   "runtime_overrides", "diff_dialog", "global_search", "test_drive", "test_drive_source",
                                   "test_session", "umbriel_1_0", "include_editing", "profiles",
                                   "accessibility", "outputs_keyboard", "environment",
                                   "mode_labels", "regex_field", "dialog_width", "review_locked", "switch_fails",
                                   "wrong_types", "test_drive_again", "narrow_window", "unset_values", "outputs_click"])
def test_gtk(broadway, tmp_path, check):
    env = dict(broadway)
    for var, name in (("XDG_CONFIG_HOME", "c"), ("XDG_STATE_HOME", "s"), ("XDG_CACHE_HOME", "x"),
                      ("XDG_DATA_HOME", "d")):
        env[var] = str(tmp_path / name)
    # the broadway environment is copied once per session, before each test's own HOME:
    # without this the Test Drive would link start scripts into the real home directory
    env["HOME"] = os.environ["HOME"]
    if check in ("accessibility", "outputs_keyboard"):
        # GTK's in-process accessibility backend: lets the check read names and roles; it is also what
        # GTK falls back to without an accessibility bus, where an announcement crashed GTK 4.24
        env["GTK_A11Y"] = "test"
    work = tmp_path / "work"
    work.mkdir()
    proc = subprocess.run([sys.executable, str(CHILD), check, str(work)], env=env, cwd=ROOT,
                          capture_output=True, text=True, timeout=120)
    if proc.returncode == SKIP:
        reasons = [line[6:] for line in proc.stderr.splitlines() if line.startswith("SKIP: ")]
        pytest.skip(f"{check}: {reasons[-1] if reasons else 'needs the umbriel binary'}")
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-4000:]
