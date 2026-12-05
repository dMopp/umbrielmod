"""The test run cannot reach the compositor of the session it runs in."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest
from conftest import SESSION_VARIABLES


def test_session_variables_are_gone():
    assert not [name for name in SESSION_VARIABLES if os.environ.get(name)]


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")
def test_umbriel_finds_no_compositor():
    proc = subprocess.run(["umbriel", "focused-window"], capture_output=True, text=True, timeout=10)
    assert proc.returncode != 0
    assert "socket" in (proc.stderr + proc.stdout).lower()
