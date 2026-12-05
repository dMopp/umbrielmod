"""Runtime overrides (`umbriel config set`) next to the configuration file.

Umbriel keeps an override until the compositor exits; it wins over the file,
also after the file is saved. ``AppContext.overrides`` holds what
``umbriel.overrides()`` found (config path -> active value); the helpers here
relate it to option rows and to what a save changes. No GTK in this module.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from .config import plain, toml_literal
from .umbriel import config_key

Key = tuple[str, ...]


def _segments(path: Iterable) -> tuple[str, ...]:
    return tuple(str(s) for s in path)


def override_for(overrides: dict[Key, object], path: Iterable) -> tuple[Key, object] | None:
    """The override that covers ``path``: the same key, or a key above it (an
    overridden rule list covers the options of its entries)."""
    segs = _segments(path)
    for key, value in overrides.items():
        if segs[:len(key)] == key:
            return key, value
    return None


def untried(overrides: dict[Key, object], path: Iterable, value, saved) -> bool:
    """Whether a row's ``value`` is an edit worth trying: it differs from what the
    file holds on disk (``saved``), and no override with this very value is active."""
    value, saved = plain(value), plain(saved)
    if value == saved:
        return False
    return overrides.get(_segments(path), _NONE) != value


_NONE = object()


def touched(overrides: dict[Key, object], edited: Iterable[tuple]) -> list[Key]:
    """Overrides that keep winning over changed values: ``edited`` are the
    config paths a save changes (``restart.edits``). A changed table or list
    above an override counts as well as a change below an overridden list."""
    paths = [_segments(p) for p in edited]
    return sorted(key for key in overrides
                  if any(p[:len(key)] == key or key[:len(p)] == p for p in paths))


def display_value(value, limit: int = 60) -> str:
    """A value as `umbriel config get` prints it: strings bare, the rest as TOML."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = toml_literal(value)
        except Exception:  # None (no value) and anything tomlkit cannot write
            text = json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def dotted(key: Key) -> str:
    """The key as people type it after `umbriel config unset`."""
    return config_key(key)


def summary(overrides: dict[Key, object], keys: Iterable[Key] | None = None) -> str:
    """``key = value`` lines (for dialogs and tooltips)."""
    keys = sorted(overrides) if keys is None else list(keys)
    return "\n".join(f"{dotted(k)} = {display_value(overrides[k])}" for k in keys if k in overrides)


def can_try(path: Iterable) -> bool:
    """Whether ``umbriel config set`` can set this key on its own: not an entry
    of a rule list (a list is replaced as a whole) and not ``include``."""
    segs = tuple(path)
    return bool(segs) and segs[0] != "include" and all(isinstance(s, str) for s in segs)
