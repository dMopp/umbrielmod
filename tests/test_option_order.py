"""The order of the options in a group: the important ones first, the rest alphabetically."""

import json
from pathlib import Path

from umbrielmod.schema import IMPORTANT, Schema, important_first

SCHEMA = Schema(json.loads((Path(__file__).parent / "fixtures" / "migrate" / "schema-1.0.0.json").read_text()))
NEWER = {"appearance.corner_shape"}  # since Umbriel 1.1, not in the 1.0 schema used here


def _keys(prefix: str, **kwargs) -> list[str]:
    options = SCHEMA.leaves(prefix, **kwargs)
    ordered = important_first(prefix, options)
    assert sorted(o.path for o in ordered) == sorted(o.path for o in options)  # none lost, none twice
    return [o.path[len(prefix) + 1:] for o in ordered]


def test_important_options_come_first_and_the_rest_stays_alphabetical():
    keys = _keys("output.<name>", stop_at_collections=False)
    first = list(IMPORTANT["output.<name>"])
    assert keys[:len(first)] == first
    assert keys[len(first):] == sorted(keys[len(first):])


def test_enabled_leads_a_group_that_is_not_listed():
    assert "animation.border" not in IMPORTANT
    assert _keys("animation.border")[0] == "enabled"


def test_every_listed_option_exists():
    missing = [f"{prefix}.{key}" for prefix, keys in IMPORTANT.items() for key in keys
               if f"{prefix}.{key}" not in SCHEMA.options]
    assert set(missing) <= NEWER
