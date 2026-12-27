import pytest

from umbrielmod.docs import Docs, _best_anchor, readable
from umbrielmod.schema import Schema

OUTPUTS = [
    ("settings", "Settings", "| `position` | ... |\n| `scale` | ... |\n"),
    ("position-and-scale", "Position and scale", "An output at scale `1.25` ...\nOmit `position` to place outputs ...\n"),
    ("window-capture-resolution", "Window capture resolution", "... at scale 2.5 ...\n"),
]


def test_heading_with_sibling_key_links_plain_mention():
    assert _best_anchor(OUTPUTS, "scale", "settings", frozenset({"position", "mode"})) == "position-and-scale"
    assert _best_anchor(OUTPUTS, "position", "settings", frozenset({"scale"})) == "position-and-scale"


def test_heading_with_unrelated_words_keeps_table():
    secs = [
        ("settings", "Settings", "| `window` | ... |\n"),
        ("turn-a-default-off-for-one-window-or-output", "Turn a default off", "... one window ...\n"),
    ]
    assert _best_anchor(secs, "window", "settings", frozenset({"output"})) == "settings"
    assert _best_anchor(OUTPUTS, "scale", "settings") == "settings"


def test_null_schema_revision_is_loaded_as_empty():
    """A schema may report `"revision": null` – packaged Umbriel builds built
    without git metadata do – and Docs.load must not crash on it."""
    schema = Schema({"version": "0.1.0", "revision": None, "options": []})
    assert schema.revision == ""
    assert Docs.load(schema.revision) is not None


@pytest.mark.parametrize("text, shown", [
    ("Use `\"scrolling\"` or `\"stacking\"`.", "Use \"scrolling\" or \"stacking\"."),
    ("Hide after this many milliseconds; `0` never.", "Hide after this many milliseconds; 0 never."),
    ("Let a modal dialog attach to its parent. See Dialogs.", "Let a modal dialog attach to its parent."),
    ("See Modes.", ""),
    ("See through the window. Off by default.", "See through the window. Off by default."),
    ("Up to 64 workspaces. There are two kinds, and every setup is a mix of them:", "Up to 64 workspaces."),
    ("Umbriel has two kinds:", ""),
    ("", ""),
])
def test_descriptions_show_no_markdown_and_no_dead_references(text, shown):
    assert readable(text) == shown


def test_bundled_descriptions_are_readable():
    docs = Docs.load("")
    shown = ([docs.describe(p) for p in docs.options] + [docs.table(t) for t in docs.tables]
             + [docs.intro(p) for p in docs.pages])
    assert any(shown)
    assert not [text for text in shown if "`" in text or text.endswith(":")]
