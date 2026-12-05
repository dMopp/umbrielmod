"""Options that Umbriel does not apply on a live reload.

Umbriel watches its configuration and applies most changes as soon as the file
is saved. The options below are only read while the compositor starts, so a
change takes effect after Umbriel is restarted (log out and back in).

Sources are Umbriel's documentation and code at commit 05b15f74 of
https://github.com/noctalia-dev/umbriel (``docs/user`` is also what
``data/docs.json`` is built from). ``tests/test_restart.py`` checks that every
option description in the bundled docs that mentions a restart is listed here,
so a new Umbriel version that adds one shows up as a failing test.
"""

from __future__ import annotations

import copy
from pathlib import Path

import tomlkit

from .config import Config, TomlFile, plain

# Schema paths (``<name>`` matches any key) whose changes need a restart.
RESTART: tuple[str, ...] = (
    # docs/user/configuration.md:109 "Changes require a restart."; only spawned at startup:
    # src/server/server.cpp:1505, docs/design/configuration-reload.md:46
    "general.autostart",
    # docs/user/configuration.md:111 "Changes require a restart."; Xwayland is created once:
    # src/server/server.cpp:1431, docs/design/configuration-reload.md:47
    "general.xwayland",
    # docs/user/configuration.md:112 "Changes require a restart."; read in the Xwayland
    # constructor: src/xwayland/xwayland.cpp:72
    "general.xwayland_native_resolution",
    # docs/user/configuration.md:113 "Changes require a restart."; src/xwayland/xwayland.cpp:73
    "general.xwayland_xsettings",
    # docs/user/configuration.md:116 "Show the keybind cheatsheet when Umbriel starts.";
    # only shown at startup: src/server/server.cpp:1494
    "general.show_cheatsheet",
    # docs/user/configuration.md:152 "Changes require a restart."; GPUs are selected before the
    # backend exists: src/server/server.cpp:725, a reload only logs a warning:
    # src/server/server_events.cpp:1005, docs/design/configuration-reload.md:48
    "drm.ignored_devices",
    "drm.ignored_pci_addresses",
    # docs/user/configuration.md:187 "Environment changes require an Umbriel restart.";
    # exported only at startup: src/server/server.cpp:208/1463, docs/design/configuration-reload.md:49
    "environment.<name>",
    # docs/user/outputs.md:43 "Move the mouse cursor to this monitor on startup.";
    # only done at startup: src/server/server.cpp:1324
    "output.<name>.focus_at_startup",
)


def _matches(pattern: str, segments: tuple) -> bool:
    parts = pattern.split(".")
    if len(parts) != len(segments):
        return False
    return all(p == "<name>" or p == str(s) for p, s in zip(parts, segments, strict=True))


def needs_restart(schema_path: str) -> bool:
    """Whether changing the option at ``schema_path`` only takes effect after a restart."""
    return schema_path in RESTART


def restart_option(path: tuple) -> str | None:
    """The entry of RESTART a config path such as ("output", "DP-1", "focus_at_startup") falls under."""
    return next((p for p in RESTART if _matches(p, path)), None)


# --------------------------------------------------------------------------- what a save changes

_MISSING = object()


def _merge(into: dict, layer: dict) -> None:
    """Apply one file on top of the merged result: tables merge by key, everything else is replaced
    (docs/user/configuration.md:63-65)."""
    for key, value in layer.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = copy.deepcopy(value)


def _leaves(value, prefix: tuple = ()) -> dict[tuple, object]:
    if isinstance(value, dict) and (value or not prefix):
        out = {}
        for key, child in value.items():
            out.update(_leaves(child, prefix + (key,)))
        return out
    return {prefix: value}


def changed_paths(before: list[dict], after: list[dict]) -> set[tuple]:
    """Config paths whose effective value differs between two file sets.

    ``before`` and ``after`` hold the parsed files in the order Umbriel applies
    them. Tables are compared key by key; lists and other values as a whole."""
    old, new = {}, {}
    for layer in before:
        _merge(old, layer)
    for layer in after:
        _merge(new, layer)
    old_leaves, new_leaves = _leaves(old), _leaves(new)
    return {path for path in old_leaves.keys() | new_leaves.keys()
            if old_leaves.get(path, _MISSING) != new_leaves.get(path, _MISSING)}


def restart_keys(paths) -> list[str]:
    """The paths of RESTART among ``paths``, as sorted dotted config paths."""
    return sorted({".".join(map(str, path)) for path in paths if restart_option(path)})


def changed(before: list[dict], after: list[dict]) -> list[str]:
    """Options from RESTART whose effective value differs between two file sets.

    The result names the changed keys as dotted config paths, e.g.
    ``general.xwayland`` or ``environment.SDL_VIDEODRIVER``, sorted."""
    return restart_keys(changed_paths(before, after))


def apply_order(cfg: Config) -> list[TomlFile]:
    """The files of ``cfg`` in the order Umbriel applies them: each file's includes in list order,
    then the including file (docs/user/configuration.md:61)."""
    order: list[TomlFile] = []

    def visit(tf: TomlFile) -> None:
        for child in cfg.files:
            if child.included_by is tf:
                visit(child)
        order.append(tf)

    visit(cfg.main)
    return order


def _parse(text: str) -> dict:
    try:
        return plain(tomlkit.parse(text))
    except Exception:  # tomlkit raises its own exception hierarchy
        return {}


def _on_disk(path: Path) -> dict:
    try:
        return _parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def edits(cfg: Config) -> set[tuple]:
    """Config paths whose effective value saving ``cfg`` now would change.

    Compares what is on disk (what Umbriel reads) with what would be on disk
    after the save. Call it before ``Config.save()``."""
    files = apply_order(cfg)
    before = [_on_disk(f.real_path) for f in files]
    after = [plain(f.doc) if f.dirty else b for f, b in zip(files, before, strict=True)]
    return changed_paths(before, after)


def pending(cfg: Config) -> list[str]:
    """Restart-only options that saving ``cfg`` now would change (call it before ``Config.save()``)."""
    return restart_keys(edits(cfg))
