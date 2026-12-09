"""Options that only take effect after Umbriel restarts (umbrielmod/restart.py)."""

from __future__ import annotations

import json
import re
import shutil

import pytest

from umbrielmod import docs, restart
from umbrielmod.config import Config

# Wording Umbriel's docs use for options that are not applied on reload.
RESTART_WORDS = re.compile(
    r"\brestart|\brelaunch(ing)? (umbriel|the compositor)|log (out|in) again|re-?login|not (be )?(live[- ])?reloaded|no(t)? live reload"
    r"|when umbriel starts|\b(at|on|during) startup\b|next start",
    re.I,
)


def bundled() -> dict:
    return json.loads(docs.BUNDLED.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- the list against the docs


def test_every_entry_is_documented():
    options = bundled()["options"]
    for path in restart.RESTART:
        # environment.<name> is documented as the [environment] table
        assert path in options or path.rsplit(".", 1)[0] in options, path


@pytest.mark.skipif(shutil.which("umbriel") is None, reason="the schema comes from the umbriel binary")
def test_every_entry_is_in_the_schema(tmp_path, monkeypatch):
    from umbrielmod.schema import Schema

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    schema = Schema.load()
    for path in restart.RESTART:
        assert path in schema.options, path


def test_every_restart_mention_in_the_docs_is_listed():
    """A new Umbriel version that documents another restart-only option fails here:
    add it to RESTART with its source, then regenerate data/docs.json."""
    data = bundled()
    missing = [path for path, info in data["options"].items()
               if RESTART_WORDS.search(info.get("desc", "")) and not restart.needs_restart(path)]
    missing += [table for table, desc in data["tables"].items()
                if RESTART_WORDS.search(desc) and not any(p.startswith(table + ".") for p in restart.RESTART)]
    assert missing == []


def test_the_docs_check_is_not_vacuous():
    data = bundled()
    found = {path for path, info in data["options"].items() if RESTART_WORDS.search(info.get("desc", ""))}
    assert {"general.autostart", "general.xwayland", "general.xwayland_native_resolution",
            "general.xwayland_xsettings"} <= found
    # ordinary wording about starting things is no restart hint
    for text in ("Time inside the zone before scrolling starts.", "Center or start-align an underfull strip.",
                 "to start each as a tab group",
                 "Hide the scratchpad when its last window closes, so the next toggle relaunches."):
        assert not RESTART_WORDS.search(text), text


# --------------------------------------------------------------------------- matching config paths


@pytest.mark.parametrize(("path", "entry"), [
    (("general", "xwayland"), "general.xwayland"),
    (("general", "autostart"), "general.autostart"),
    (("general", "mod_key"), None),
    (("general",), None),
    (("drm", "ignored_devices"), "drm.ignored_devices"),
    (("environment", "SDL_VIDEODRIVER"), "environment.<name>"),
    (("environment",), None),
    (("output", "DP-1", "focus_at_startup"), "output.<name>.focus_at_startup"),
    (("output", "Dell Inc. U2720Q", "focus_at_startup"), "output.<name>.focus_at_startup"),
    (("output", "DP-1", "scale"), None),
    (("output", "DP-1", "focus_at_startup", "x"), None),
])
def test_restart_option(path, entry):
    assert restart.restart_option(path) == entry


def test_needs_restart_takes_schema_paths():
    assert restart.needs_restart("output.<name>.focus_at_startup")
    assert restart.needs_restart("environment.<name>")
    assert not restart.needs_restart("output.<name>.scale")
    assert not restart.needs_restart("general.xwayland_primary_output")  # "Applies on reload."


# --------------------------------------------------------------------------- what changed


def test_changed_lists_only_restart_options():
    before = [{"general": {"xwayland": True, "mod_key": "Super"}, "layout": {"gap": 4}}]
    after = [{"general": {"xwayland": False, "mod_key": "Alt"}, "layout": {"gap": 8}}]
    assert restart.changed(before, after) == ["general.xwayland"]
    assert restart.changed(before, before) == []


def test_changed_names_placeholder_keys():
    before = [{"output": {"DP-1": {"scale": 1.0}}, "environment": {"A": "1"}}]
    after = [{"output": {"DP-1": {"scale": 2.0, "focus_at_startup": True}}, "environment": {"A": "1", "B": "2"}}]
    assert restart.changed(before, after) == ["environment.B", "output.DP-1.focus_at_startup"]


def test_changed_counts_removed_tables_and_lists():
    before = [{"environment": {"A": "1"}, "drm": {"ignored_devices": ["/dev/dri/card1"]},
               "general": {"autostart": ["kitty"]}}]
    assert restart.changed(before, [{"drm": {}, "general": {"autostart": ["kitty", "foot"]}}]) == [
        "drm.ignored_devices", "environment.A", "general.autostart"]


def test_changed_applies_includes_first_and_the_including_file_last():
    # docs/user/configuration.md: "The including file is applied last."
    include, main = {"general": {"xwayland": False}}, {"general": {"xwayland": True}}
    assert restart.changed([include, main], [{"general": {"xwayland": True}}, main]) == []
    assert restart.changed([include, main], [include, {"general": {}}]) == ["general.xwayland"]
    # tables merge by key: an include's variable stays when the main file adds another
    assert restart.changed([{"environment": {"A": "1"}}, {}],
                           [{"environment": {"A": "1"}}, {"environment": {"B": "2"}}]) == ["environment.B"]


# --------------------------------------------------------------------------- a real configuration


def make_config(tmp_path, main: str, extra: str = "", nested: str = "") -> Config:
    (tmp_path / "config.toml").write_text('[include]\nfiles = ["extra.toml"]\n\n' + main)
    (tmp_path / "extra.toml").write_text('[include]\nfiles = ["nested.toml"]\n\n' + extra)
    (tmp_path / "nested.toml").write_text(nested)
    return Config(tmp_path / "config.toml")


def test_apply_order(tmp_path):
    cfg = make_config(tmp_path, "")
    assert [f.path.name for f in cfg.apply_order()] == ["nested.toml", "extra.toml", "config.toml"]


def test_pending_sees_unsaved_edits(tmp_path):
    cfg = make_config(tmp_path, "[general]\nxwayland = true\n")
    assert restart.pending(cfg) == []
    cfg.main.set(("layout", "gap"), 8)
    assert restart.pending(cfg) == []
    cfg.main.set(("general", "xwayland"), False)
    cfg.files[1].set(("environment", "SDL_VIDEODRIVER"), "wayland")
    cfg.files[2].set(("output", "DP-1", "focus_at_startup"), True)
    assert restart.pending(cfg) == ["environment.SDL_VIDEODRIVER", "general.xwayland", "output.DP-1.focus_at_startup"]


def test_pending_ignores_a_value_the_main_file_overrides(tmp_path):
    cfg = make_config(tmp_path, "[general]\nautostart = [\"kitty\"]\n", nested='[general]\nautostart = ["foot"]\n')
    cfg.files[2].set(("general", "autostart"), ["foot", "waybar"])
    assert restart.pending(cfg) == []  # Umbriel still runs the main file's list


def test_pending_compares_with_the_files_on_disk(tmp_path):
    cfg = make_config(tmp_path, "[general]\nxwayland = true\n")
    # changed by another tool since loading; no edit here, so saving does not change it
    (tmp_path / "extra.toml").write_text('[general]\nautostart = ["foot"]\n')
    assert restart.pending(cfg) == []
    # overwriting it with the loaded content would
    cfg.files[1].set(("layout", "gap"), 2)
    assert restart.pending(cfg) == ["general.autostart"]


def test_pending_is_empty_after_saving(tmp_path, monkeypatch):
    from umbrielmod import umbriel

    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([], ""))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = make_config(tmp_path, "")
    cfg.main.set(("general", "xwayland"), False)
    assert restart.pending(cfg) == ["general.xwayland"]
    assert cfg.save(overwrite_external=True).ok
    assert restart.pending(cfg) == []


def test_pending_with_a_new_main_file(tmp_path):
    cfg = Config(tmp_path / "missing" / "config.toml")
    assert restart.pending(cfg) == []
    cfg.main.set(("drm", "ignored_pci_addresses"), ["0000:01:00.0"])
    assert restart.pending(cfg) == ["drm.ignored_pci_addresses"]
