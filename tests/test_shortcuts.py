"""Global shortcuts and input-capture permissions (umbrielmod/shortcuts.py), without GTK.

The replies come from Umbriel 1.0's IPC documentation (docs/user/ipc.md) and from a
headless Umbriel 1.0.0 recorded in ``tests/fixtures/shortcuts``; the fake socket is the
one ``test_overrides`` uses. ``test_against_an_isolated_umbriel`` runs the installed
binary with its own runtime directory and config (skipped without it).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_overrides import fake_umbriel, isolated_umbriel  # noqa: F401  (fixtures)

from umbrielmod import shortcuts
from umbrielmod.config import Config, TomlFile
from umbrielmod.shortcuts import App, CaptureGrant, Shortcut

RECORDED = json.loads((Path(__file__).resolve().parent / "fixtures" / "shortcuts" / "umbriel-1.0.0-replies.json")
                      .read_text())

# a reply as docs/user/ipc.md describes it, with one shortcut in every state
LISTING = [
    {"application": "org.example.Voice", "live": True, "shortcuts": [
        {"id": "push-to-talk", "description": "Talk while held", "trigger": "Super+Shift+M", "candidate": None,
         "source": "stored", "conflict": "none", "session": 3, "pending": False},
        {"id": "mute", "description": "Mute", "trigger": None, "candidate": "Super+M", "source": "preferred",
         "conflict": "in_use", "session": 3, "pending": False},
        {"id": "push-to-talk", "description": "second session", "trigger": "Super+Shift+M", "candidate": None,
         "source": "stored", "conflict": "none", "session": 4, "pending": False},
    ]},
    {"application": "com.example.Recorder", "live": False, "shortcuts": [
        {"id": "start", "description": "", "trigger": None, "candidate": None, "source": "none",
         "conflict": "unassigned", "session": None, "pending": True},
    ]},
    "not an application",
    {"application": 7},
    {"application": "broken.Shortcuts", "live": "yes", "shortcuts": [{"id": 1}, "x", {"id": "ok", "session": True}]},
]


# --------------------------------------------------------------------------- parsing the replies


def test_parse_global_shortcuts():
    apps = shortcuts.parse_global_shortcuts(LISTING)
    assert [a.application for a in apps] == ["org.example.Voice", "com.example.Recorder", "broken.Shortcuts"]
    voice, recorder, broken = apps
    assert voice.live and not recorder.live and not broken.live  # "yes" is not true
    assert voice.shortcuts[0] == Shortcut("push-to-talk", "Talk while held", "Super+Shift+M", None, "stored", "none",
                                          3, False)
    assert voice.shortcuts[1].candidate == "Super+M" and voice.shortcuts[1].conflict == "in_use"
    assert recorder.shortcuts[0].pending and recorder.shortcuts[0].session is None
    # entries of another shape are skipped, a bool is no session number
    assert broken.shortcuts == (Shortcut("ok"),)
    assert shortcuts.parse_global_shortcuts({"apps": []}) is None
    assert shortcuts.parse_global_shortcuts(RECORDED["global-shortcuts"]["ok"]) == []


def test_parse_capture_grants():
    data = [{"id": "a1", "application": "org.deskflow.deskflow", "capabilities": 3, "persist_mode": 2},
            {"id": "b2", "application": "", "capabilities": True, "persist_mode": "x"},
            {"id": "", "application": "no id"}, {"application": "no id either"}, 5]
    assert shortcuts.parse_capture_grants(data) == [CaptureGrant("a1", "org.deskflow.deskflow", 3, 2),
                                                    CaptureGrant("b2", "", 0, 0)]
    assert shortcuts.parse_capture_grants(None) is None
    assert shortcuts.parse_capture_grants(RECORDED["input-capture-permissions"]["ok"]) == []


def test_capabilities_and_lifetimes_read_as_words():
    assert shortcuts.capability_names(0) == []
    assert shortcuts.capability_names(3) == ["Keyboard", "Pointer"]
    assert shortcuts.capability_names(4 | 8) == ["Touchscreen", "other (8)"]
    assert shortcuts.persist_label(0) == "This session only"
    assert shortcuts.persist_label(1) == "While the application runs"
    assert shortcuts.persist_label(2) == "Until revoked"


# --------------------------------------------------------------------------- talking to Umbriel


def _replay(request):
    key = " ".join([request["cmd"], *request.get("args", [])])
    return RECORDED.get(key, {"err": f"unknown command: {request['cmd']}"})


def test_queries_and_revoking_send_what_umbriel_expects(fake_umbriel):  # noqa: F811
    server = fake_umbriel(_replay)
    assert shortcuts.global_shortcuts().value == []
    assert shortcuts.capture_grants().value == []
    assert shortcuts.revoke_global_shortcuts("org.example.Unknown") == (True, "")
    assert shortcuts.revoke_global_shortcuts(shortcuts.ALL) == (True, "")
    assert shortcuts.revoke_capture(shortcuts.ALL) == (True, "")
    ok, err = shortcuts.revoke_capture("no-such-id")
    assert not ok and "invalid id" in err
    assert server.requests == [
        {"cmd": "global-shortcuts"}, {"cmd": "input-capture-permissions"},
        {"cmd": "global-shortcuts-revoke", "args": ["org.example.Unknown"]},
        {"cmd": "global-shortcuts-revoke", "args": ["all"]},
        {"cmd": "input-capture-revoke", "args": ["all"]},
        {"cmd": "input-capture-revoke", "args": ["no-such-id"]},
    ]


def test_an_older_umbriel_says_it_cannot(fake_umbriel):  # noqa: F811
    fake_umbriel(lambda request: {"err": f"unknown command: {request['cmd']}"})
    for answer in (shortcuts.global_shortcuts(), shortcuts.capture_grants()):
        assert not answer.ok and answer.unsupported


def test_odd_replies_and_no_compositor(fake_umbriel, monkeypatch):  # noqa: F811
    fake_umbriel(lambda request: {"ok": {"not": "a list"}})
    answer = shortcuts.global_shortcuts()
    assert not answer.ok and not answer.unsupported and "global-shortcuts" in answer.error
    monkeypatch.delenv("UMBRIEL_SOCKET")
    answer = shortcuts.capture_grants()
    assert not answer.ok and not answer.unsupported and answer.error
    assert shortcuts.revoke_capture("x")[0] is False


def test_listing_a_running_umbriel(fake_umbriel):  # noqa: F811
    fake_umbriel(lambda request: {"ok": LISTING})
    answer = shortcuts.global_shortcuts()
    assert answer.ok and len(answer.value) == 3


def test_against_an_isolated_umbriel(isolated_umbriel):  # noqa: F811
    from umbrielmod import umbriel

    if "global-shortcuts" not in (umbriel.ipc("global-shortcuts").get("err") or "global-shortcuts"):
        pytest.skip("the installed Umbriel has no global shortcuts (older than 1.0)")
    assert shortcuts.global_shortcuts().value == []
    assert shortcuts.capture_grants().value == []
    assert shortcuts.revoke_global_shortcuts("org.example.App") == (True, "")
    assert shortcuts.revoke_capture(shortcuts.ALL) == (True, "")
    assert shortcuts.revoke_capture("no-such-id")[0] is False


# --------------------------------------------------------------------------- the configuration


def _config(tmp_path, *texts):
    paths = []
    for n, text in enumerate(texts):
        p = tmp_path / f"{n}.toml"
        p.write_text(text)
        paths.append(p)
    main = paths[0]
    if len(paths) > 1:
        # [include] last: a key after it would land in that table; included files apply first
        main.write_text(main.read_text() + "\n[include]\nfiles = [" + ", ".join(f'"{p.name}"' for p in paths[1:]) + "]\n")
    return Config(main)


def test_overrides_merge_all_files(tmp_path):
    cfg = _config(tmp_path,
                  '[global_shortcuts."org.example.Voice"]\n"push-to-talk" = "Mod+Shift+M"\nmute = "Mod+F9"\n',
                  '[global_shortcuts."org.example.Voice"]\nmute = ""\n'
                  '[global_shortcuts."com.example.Recorder"]\nstart = "Ctrl+Alt+R"\nbroken = 4\n')
    assert shortcuts.overrides(cfg) == {
        "org.example.Voice": {"push-to-talk": "Mod+Shift+M", "mute": "Mod+F9"},
        "com.example.Recorder": {"start": "Ctrl+Alt+R"},
    }
    (tmp_path / "empty").mkdir()
    assert shortcuts.overrides(_config(tmp_path / "empty", "[layout]\ngap = 4\n")) == {}


def test_writing_an_override_quotes_the_application_id(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("# mine\n[layout]\ngap = 4\n")
    tf = TomlFile(p)
    tf.set((shortcuts.SECTION, "org.example.App", "push-to-talk"), "Mod+Shift+M")
    tf.set((shortcuts.SECTION, "org.example.App", "toggle-overlay"), "")
    text = tf.as_string()
    assert text.startswith("# mine\n[layout]\ngap = 4\n")
    assert '[global_shortcuts."org.example.App"]' in text
    assert 'push-to-talk = "Mod+Shift+M"' in text and 'toggle-overlay = ""' in text


def test_groups_join_configuration_and_report():
    reported = shortcuts.parse_global_shortcuts(LISTING)
    configured = {"org.example.Voice": {"mute": "Mod+F9", "extra": ""}, "net.example.Offline": {"go": "Mod+G"},
                  "a.example.First": {"x": "Mod+X"}}
    groups = shortcuts.groups(configured, reported)
    # running applications first, then remembered ones, then those only in the configuration; by name within
    assert [(g.application, g.live) for g in groups] == [
        ("org.example.Voice", True), ("broken.Shortcuts", False), ("com.example.Recorder", False),
        ("a.example.First", None), ("net.example.Offline", None)]
    voice = groups[0]
    assert [(e.id, e.override) for e in voice.entries] == [("extra", ""), ("mute", "Mod+F9"), ("push-to-talk", None)]
    # the second session of push-to-talk is not listed twice
    assert voice.entries[2].reported.session == 3
    assert voice.entries[1].reported.conflict == "in_use"
    assert voice.entries[0].reported is None
    assert shortcuts.groups({}, None) == []


# --------------------------------------------------------------------------- chords


@pytest.mark.parametrize(("chord", "mod_key", "expected"), [
    ("Mod+Shift+A", "Super", "super+shift+a"),
    ("shift+super+a", "Super", "super+shift+a"),
    ("Mod+Shift+A", "Alt", "alt+shift+a"),
    ("Logo+Control+F1", "Super", "super+ctrl+f1"),
    ("Ctrl+Alt+Escape", "Super", "ctrl+alt+escape"),
    ("XF86AudioMute", "Super", "xf86audiomute"),
])
def test_normalize(chord, mod_key, expected):
    assert shortcuts.normalize(chord, mod_key) == expected


@pytest.mark.parametrize(("chord", "fine"), [
    ("", True), ("Mod+Shift+M", True), ("F12", True), ("Mod+M", True),
    ("Mod+Shift", False), ("Super", False), ("Mod+mouse:272", False), ("Mod+wheel_up", False),
    ("submap[resize],Mod+H", False),
])
def test_chords_umbriel_refuses(chord, fine):
    assert (shortcuts.chord_problem(chord) == "") is fine


def test_clashes():
    keybinds = {"Mod+Q": "close", "Mod+S": {"action": "submap capture", "submap": "reset"},
                "submap[capture],Mod+M": "spawn grim"}
    configured = {"org.example.Voice": {"push-to-talk": "Mod+Shift+M", "mute": ""},
                  "org.example.Other": {"talk": "super+shift+m"}}
    reported = shortcuts.parse_global_shortcuts(LISTING) + [
        App("org.example.Third", True, (Shortcut("t", trigger="Super+Shift+M"),))]
    kw = {"keybinds": keybinds, "configured": configured, "reported": reported, "mod_key": "Super"}

    # a keybind of the default submap wins, also when its "submap" field is a transition
    assert shortcuts.clashes("Super+Q", "a", "b", **kw) == [shortcuts.Clash("keybind", "Mod+Q → close", True)]
    assert shortcuts.clashes("Mod+S", "a", "b", **kw) == [
        shortcuts.Clash("keybind", "Mod+S → submap capture", True)]
    # a submap's own bind does not count
    assert shortcuts.clashes("Mod+M", "a", "b", **kw) == []
    assert shortcuts.clashes("Ctrl+Alt+F3", "a", "b", **kw) == [shortcuts.Clash("reserved", "Ctrl+Alt+F3", True)]
    # other overrides and shortcuts other applications hold; never the shortcut itself
    found = shortcuts.clashes("Mod+Shift+M", "org.example.Voice", "push-to-talk", **kw)
    assert found == [shortcuts.Clash("override", "org.example.Other / talk", False),
                     shortcuts.Clash("shortcut", "org.example.Third / t", False)]
    # push-to-talk is reported with Super+Shift+M, but its override is compared instead
    found = shortcuts.clashes("Mod+Shift+M", "new.App", "x", **kw)
    assert [c.what for c in found] == ["org.example.Voice / push-to-talk", "org.example.Other / talk",
                                       "org.example.Third / t"]
    # an empty chord disables: nothing clashes
    assert shortcuts.clashes("", "a", "b", **kw) == []
    assert [shortcuts.clash_text(c) for c in shortcuts.clashes("Mod+Shift+M", "new.App", "x", **kw)][-1] == \
        "org.example.Third / t uses this chord now"


def test_state_text():
    assert shortcuts.state_text(Shortcut("a", trigger="Super+M", source="stored")) == "active: Super+M · approved"
    assert shortcuts.state_text(Shortcut("a", trigger="Super+M", source="config")) == "active: Super+M"
    assert shortcuts.state_text(Shortcut("a", candidate="Super+M", conflict="in_use")) == \
        "wants Super+M · in use by another shortcut"
    assert shortcuts.state_text(Shortcut("a", conflict="unassigned", pending=True)) == \
        "waiting for approval · not assigned"
    assert shortcuts.state_text(Shortcut("a")) == ""
