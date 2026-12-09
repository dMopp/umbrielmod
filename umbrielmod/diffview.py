"""What a save or a backup restore changes, as a unified diff per file. No GTK.

``pending(cfg)`` compares what is on disk with what saving would write;
``restore(cfg, tf, text)`` compares the editor's state of a file with a
backup. Both return :class:`Changes`, which is empty when nothing would
change (the dialog is then skipped). The dialog is in ``diff_dialog``.
"""

from __future__ import annotations

import difflib
import os
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config, TomlFile
from .i18n import _

CONTEXT = 3  # unchanged lines around each change
NO_NEWLINE = "\\ No newline at end of file"


@dataclass
class FileDiff:
    """One file: ``old`` is None for a file that does not exist yet, ``new`` None for one that goes away."""

    label: str  # the path as shown: relative to the config directory, absolute outside it
    old: str | None
    new: str | None
    included_by: str = ""  # label of the file that includes it; "" for the main file and other files
    lines: list[str] = field(default_factory=list)  # hunks: "@@ … @@", then " ", "+", "-" and "\" lines
    added: int = 0
    removed: int = 0

    @property
    def status(self) -> str:
        """"new", "deleted" or "changed"."""
        return "new" if self.old is None else "deleted" if self.new is None else "changed"

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def stat(self) -> str:
        return f"+{self.added} −{self.removed}"

    def stat_spoken(self) -> str:
        """The counts in words, for screen readers (the visible "+3 −1" relies on its signs)."""
        return _lines_phrase(self.added, self.removed)


@dataclass
class Changes:
    files: list[FileDiff] = field(default_factory=list)
    broken: list[tuple[str, str]] = field(default_factory=list)  # (label, error): not valid TOML, not written

    @property
    def empty(self) -> bool:
        return not self.files

    @property
    def added(self) -> int:
        return sum(f.added for f in self.files)

    @property
    def removed(self) -> int:
        return sum(f.removed for f in self.files)

    def summary(self) -> str:
        """"2 files: 5 lines added, 3 removed (1 new file)"."""
        n = len(self.files)
        text = (_("1 file: {lines}") if n == 1 else _("{n} files: {lines}")).format(
            n=n, lines=_lines_phrase(self.added, self.removed))
        new = sum(f.status == "new" for f in self.files)
        gone = sum(f.status == "deleted" for f in self.files)
        notes = ([_("1 new file") if new == 1 else _("{n} new files").format(n=new)] if new else []) + \
                ([_("1 file deleted") if gone == 1 else _("{n} files deleted").format(n=gone)] if gone else [])
        return f"{text} ({', '.join(notes)})" if notes else text


def _lines_phrase(added: int, removed: int) -> str:
    return (_("1 line added") if added == 1 else _("{n} lines added").format(n=added)) + ", " + \
        (_("1 removed") if removed == 1 else _("{n} removed").format(n=removed))


def _split(text: str | None) -> list[str]:
    """Lines with their line breaks; a missing break at the end gets git's marker line."""
    if not text:
        return []
    # only "\n" ends a line, as in Umbriel's TOML parser: str.splitlines() would also
    # split at U+2028, form feeds and the like inside strings
    lines = [line + "\n" for line in text.split("\n")]
    if text.endswith("\n"):
        lines.pop()
    else:
        lines[-1] = lines[-1][:-1] + "\n" + NO_NEWLINE + "\n"
    return lines


def diff_file(label: str, old: str | None, new: str | None, *, included_by: str = "",
              context: int = CONTEXT) -> FileDiff | None:
    """The diff from ``old`` to ``new`` (None: the file does not exist), or None when they are the same."""
    if old == new:
        return None
    out = FileDiff(label, old, new, included_by)
    hunks = difflib.unified_diff(_split(old), _split(new), n=context, lineterm="")
    for line in hunks:
        if line.startswith(("---", "+++")) and not out.lines:
            continue  # the file headers: the dialog shows the path above the diff
        # a line carries its own break (and a marker line after it, see _split)
        first, _sep, rest = line.rstrip("\n").partition("\n")
        out.lines.append(first.replace("\r", "␍"))  # a changed line ending stays visible
        if rest:
            out.lines.append(rest.rstrip("\n"))
        if first.startswith("+"):
            out.added += 1
        elif first.startswith("-"):
            out.removed += 1
    if not out.lines:  # an empty file that is created or deleted
        out.lines.append(_("(empty file)"))
    return out


def label_for(path: Path, base: Path) -> str:
    for b in (base, Path(os.path.realpath(base))):
        if path.is_relative_to(b):
            return str(path.relative_to(b))
    return str(path)


def _label(cfg: Config, tf: TomlFile) -> str:
    return label_for(tf.abs_path, cfg.dir)


def _on_disk(path: Path, loaded: str | None) -> str | None:
    """The file's content now; None when it does not exist (yet)."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return loaded  # unreadable: saving fails with its own message


def pending(cfg: Config, overrides: dict[Path, str] | None = None) -> Changes:
    """What saving would write, against what is on disk now. ``overrides``
    maps real paths to text not applied yet (the raw editor's typed text)."""
    overrides = overrides or {}
    out = Changes()
    for tf in cfg.files:
        typed = overrides.get(tf.real_path)
        if typed is None and tf.error is not None:
            out.broken.append((_label(cfg, tf), tf.error))  # never written while it does not parse
            continue
        if typed is None and not tf.dirty:
            continue
        new = typed if typed is not None else tf.as_string()
        old = _on_disk(tf.real_path, tf.text if tf.exists else None)
        parent = _label(cfg, tf.included_by) if tf.included_by is not None else ""
        if (d := diff_file(_label(cfg, tf), old, new, included_by=parent)) is not None:
            out.files.append(d)
    for path, text in cfg.dirty_raw().items():  # shader sources and other files that are not TOML
        if (d := diff_file(label_for(path, cfg.dir), _on_disk(path, None), text)) is not None:
            out.files.append(d)
    return out


def restore(cfg: Config, tf: TomlFile, text: str) -> Changes:
    """Loading the backup ``text`` of ``tf``: from the editor's state of it (not the disk's) to the backup."""
    out = Changes()
    parent = _label(cfg, tf.included_by) if tf.included_by is not None else ""
    if (d := diff_file(_label(cfg, tf), tf.as_string(), text, included_by=parent)) is not None:
        out.files.append(d)
    return out


def edits(cfg: Config, files: list[TomlFile], edit) -> Changes:
    """What ``edit(tf)`` would change in each of ``files``, from the editor's state of
    them, without keeping the change: each file gets its text back afterwards."""
    out = Changes()
    for tf in files:
        old = tf.as_string()
        try:
            edit(tf)
            new = tf.as_string()
        finally:
            if tf.as_string() != old:
                tf.set_text(old)
        parent = _label(cfg, tf.included_by) if tf.included_by is not None else ""
        if (d := diff_file(_label(cfg, tf), old, new, included_by=parent)) is not None:
            out.files.append(d)
    return out
