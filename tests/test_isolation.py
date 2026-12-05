"""The test run cannot reach the compositor of the session it runs in, nor write to the home directory."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest
from conftest import SESSION_VARIABLES

from umbrielmod import config, docs, paths


def test_session_variables_are_gone():
    assert not [name for name in SESSION_VARIABLES if os.environ.get(name)]


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="needs the umbriel binary")
def test_umbriel_finds_no_compositor():
    proc = subprocess.run(["umbriel", "focused-window"], capture_output=True, text=True, timeout=10)
    assert proc.returncode != 0
    assert "socket" in (proc.stderr + proc.stdout).lower()


def test_directories_are_outside_the_home_directory(tmp_path):
    for found in (paths.config_home(), paths.state_home(), paths.cache_home(), paths.data_home(),
                  config.backup_dir(), docs.cache_dir()):
        assert found.is_relative_to(tmp_path), found
