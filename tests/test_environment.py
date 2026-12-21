"""[environment]: shown as a map of variables, names checked, values kept as strings (no GTK)."""

from __future__ import annotations

import pytest

from umbrielmod import environment, restart, search
from umbrielmod.config import Config
from umbrielmod.schema import Schema

SCHEMA = {"options": [
    {"path": "environment", "type": "table"},
    {"path": "environment.<name>", "type": "string"},
    {"path": "general", "type": "table"},
    {"path": "general.xwayland", "type": "bool", "default": True},
    {"path": "output", "type": "map"},
    {"path": "output.<name>", "type": "table"},
    {"path": "output.<name>.scale", "type": "float"},
]}


@pytest.mark.parametrize("name", ["QT_QPA_PLATFORM", "_X", "a1", "SDL_VIDEODRIVER"])
def test_valid_names(name):
    assert environment.valid_name(name)


@pytest.mark.parametrize("name", ["", "1ABC", "MY-VAR", "A B", "A=B", "Ä", "A\n"])
def test_invalid_names(name):
    assert not environment.valid_name(name)


def test_a_table_of_free_names_is_a_map():
    schema = Schema(SCHEMA)
    assert schema.options["environment"].type == "map"  # Umbriel calls it a table
    assert schema.options["general"].type == "table"  # fixed keys
    assert schema.options["output.<name>"].type == "table"  # an entry of a map, with fixed keys
    assert "environment" in [c.path for c in schema.collections("")]  # gets the editor for maps
    assert search.page_paths(schema, ["environment"]) == [("environment",)]  # "Changed only" counts the map
    assert schema.lookup(("environment", "WLR_NO_HARDWARE_CURSORS")).type == "string"


def test_variables_round_trip_as_strings(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[environment]\nQT_QPA_PLATFORM = "wayland"\n')
    cfg = Config(path)
    cfg.main.set(("environment", "GDK_SCALE"), "2")
    cfg.main.set(("environment", "EMPTY"), "")
    cfg.main.delete(("environment", "QT_QPA_PLATFORM"), prune=False)
    assert cfg.main.as_string() == '[environment]\nGDK_SCALE = "2"\nEMPTY = ""\n'
    assert restart.restart_keys([("environment", "GDK_SCALE")]) == ["environment.GDK_SCALE"]


def test_is_environment():
    assert environment.is_environment(("environment",))
    assert not environment.is_environment(("environment", "X"))
    assert not environment.is_environment(("animation", "beziers"))
