"""Keep-or-revert for display settings, without GTK.

After a save that changed how an output is driven (mode, scale, position …)
the outputs page asks whether to keep it. Without an answer within
``CONFIRM_SECONDS`` the previous settings are written back, so a black or
unusable screen repairs itself. This module holds the parts that need no
widgets: which changes count, what the files looked like before, how to put
them back and the countdown.
"""

from __future__ import annotations

import math
import time
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

CONFIRM_SECONDS = 15

# Keys of `[output.<name>]` that change what the screens show, or where.
DISPLAY_KEYS = ("enabled", "mode", "scale", "position", "transform", "render_scale", "bit_depth", "hdr", "vrr")

MISSING = object()  # a key the previous state did not set


def _data(text: str) -> dict | None:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def _outputs(data: dict) -> dict:
    outputs = data.get("output")
    return outputs if isinstance(outputs, dict) else {}


def display_settings(text: str) -> dict[tuple, object]:
    """``{("output", name, key): value}`` of the display keys a config text sets."""
    return _display_of(_data(text) or {})


def _display_of(data: dict) -> dict[tuple, object]:
    out = {}
    for name, table in _outputs(data).items():
        if isinstance(table, dict):
            for key in DISPLAY_KEYS:
                if key in table:
                    out[("output", name, key)] = table[key]
    return out


def changed_display_paths(old_text: str, new_text: str) -> list[tuple]:
    """Display keys whose value differs between two texts of one file (set, changed or removed)."""
    old, new = display_settings(old_text), display_settings(new_text)
    return sorted(p for p in old.keys() | new.keys() if old.get(p, MISSING) != new.get(p, MISSING))


def _without_display(text: str) -> dict | None:
    data = _data(text)
    if data is None:
        return None
    outputs = _outputs(data)
    for name in list(outputs):
        table = outputs[name]
        if isinstance(table, dict):
            for key in DISPLAY_KEYS:
                table.pop(key, None)
            if not table:
                del outputs[name]
    if "output" in data and not outputs:
        del data["output"]
    return data


def only_display_changed(old_text: str, new_text: str) -> bool:
    """True when the two texts differ in display keys only (formatting aside)."""
    old = _without_display(old_text)
    return old is not None and old == _without_display(new_text)


def revert_plan(previous: str, saved: str) -> list[tuple[tuple, object]]:
    """``(path, value)`` that put the display keys of ``saved`` back as in
    ``previous``; ``MISSING`` means: remove the key."""
    before = display_settings(previous)
    return [(p, before.get(p, MISSING)) for p in changed_display_paths(previous, saved)]


@dataclass
class SavedChange:
    """One file whose display settings a save changed."""

    path: Path  # where the config links it in (TomlFile.abs_path: stays when a link becomes a copy)
    previous: str  # its text before the save
    saved: str  # the text the save wrote
    paths: list[tuple] = field(default_factory=list)
    whole: bool = False  # goes back as a whole: loading a profile changed it (see profile_changes)


class SaveTracker:
    """Notices which files a save changed in their display settings.

    ``remember`` keeps what each file holds on disk and whether it has unsaved
    edits; call it whenever the files may have changed (an edit, a page
    refresh, after a save). ``saved`` (right after a successful save) reports
    the files that had edits then and now hold different text on disk: those
    the save wrote. Files without edits are never written by a save, so one
    reloaded from disk meanwhile does not count."""

    def __init__(self) -> None:
        self._known: dict[Path, tuple[str, bool]] = {}  # abs_path -> (on disk, has edits)

    def remember(self, files: Iterable) -> None:
        """``files``: TomlFile-like objects (``abs_path``, ``text``, ``dirty``)."""
        self._known = {f.abs_path: (f.text, f.dirty) for f in files}

    def saved(self, files: Iterable) -> list[SavedChange]:
        files = list(files)
        known = self._known
        out = []
        for f in files:
            previous, had_edits = known.get(f.abs_path, (None, False))
            if not had_edits or previous is None or f.text == previous or f.dirty:
                continue
            paths = changed_display_paths(previous, f.text)
            if paths:
                out.append(SavedChange(f.abs_path, previous, f.text, paths))
        self.remember(files)
        return out


def profile_changes(before: dict, after: dict, writes: Iterable[tuple[Path, str | None, str]]) -> list[SavedChange]:
    """The files loading a profile wrote (path, old text, new text), if that changed the
    display settings of the whole configuration (``before`` -> ``after``, merged), else none.
    All of them go back together: a profile may also change which files are included."""
    old, new = _display_of(before), _display_of(after)
    paths = sorted(p for p in old.keys() | new.keys() if old.get(p, MISSING) != new.get(p, MISSING))
    return [SavedChange(path, was or "", now, paths, whole=True) for path, was, now in writes] if paths else []


def apply_revert(tf, change: SavedChange) -> None:
    """Put the display settings of ``change`` back in the TomlFile ``tf``.

    The previous text itself when nothing else changed since; otherwise only the
    display keys, so other edits in the same file stay."""
    if change.whole or tf.as_string() == change.saved and only_display_changed(change.previous, change.saved):
        tf.set_text(change.previous)
        return
    for path, value in revert_plan(change.previous, change.saved):
        if value is MISSING:
            if tf.has(path):
                tf.delete(path, prune=True)
        else:
            tf.set(path, value)


class Countdown:
    """Seconds left until an unanswered question counts as "revert"."""

    def __init__(self, seconds: int = CONFIRM_SECONDS, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.deadline = clock() + seconds

    def remaining(self) -> int:
        """Whole seconds left, rounded up (15, 14, … 1, then 0)."""
        return max(0, math.ceil(self.deadline - self._clock()))

    @property
    def expired(self) -> bool:
        return self._clock() >= self.deadline
