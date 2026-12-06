"""Where Umbriel's diagnostics belong: option paths, pages and lines (no GTK).

`umbriel config validate --json` reports each finding with the file, line and
column and names the key in the message (``unknown key general.foo``,
``ignoring output.DP-1.mode (…)``, ``window_rule[1].opacity = 7 out of range``).
The index in such a message counts the entries of all files together (the
included ones first), so the key is taken from the file at the reported line
when there is one; the message only adds what the line cannot tell (a key
inside an inline table) and is the fallback without a location.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .umbriel import Diagnostic, Validation

Path_ = tuple  # config path: tuple[str | int, ...]

_BARE = re.compile(r"[A-Za-z0-9_-]+")
_SEGMENT = r"[A-Za-z0-9_+-]+(?:\[\d+\])*"
_MESSAGE_PATH = re.compile(rf"(?<![\w.'\"/-])[A-Za-z_][A-Za-z0-9_-]*(?:\[\d+\])*(?:\.{_SEGMENT})*")
_KEYBIND = re.compile(r"\bkeybind '((?:[^'\\]|\\.)+)'")


# --------------------------------------------------------------------------- TOML keys by line


def _parse_key(text: str, pos: int) -> tuple[list[str], int] | None:
    """A (dotted) TOML key at ``pos``: its parts and the position after it."""
    parts: list[str] = []
    n = len(text)
    while True:
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos >= n:
            return None
        c = text[pos]
        if c == '"':
            out, pos = [], pos + 1
            while pos < n and text[pos] != '"':
                if text[pos] == "\\" and pos + 1 < n:
                    esc = text[pos + 1]
                    out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(esc, esc))
                    pos += 2
                    continue
                out.append(text[pos])
                pos += 1
            if pos >= n:
                return None
            parts.append("".join(out))
            pos += 1
        elif c == "'":
            end = text.find("'", pos + 1)
            if end < 0:
                return None
            parts.append(text[pos + 1:end])
            pos = end + 1
        else:
            m = _BARE.match(text, pos)
            if not m:
                return None
            parts.append(m.group())
            pos = m.end()
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos < n and text[pos] == ".":
            pos += 1
            continue
        return parts, pos


def key_lines(text: str) -> list[tuple[int, Path_]]:
    """``(line, path)`` for every table header and key in a TOML text (lines from 1).

    Entries of arrays of tables get their index within this file:
    ``[[window_rule]]`` twice, then ``opacity = 1`` → ``("window_rule", 1, "opacity")``.
    Lines inside multi-line strings are skipped; it never fails on broken TOML."""
    out: list[tuple[int, Path_]] = []
    table: Path_ = ()
    counts: dict[Path_, int] = {}  # array of tables (resolved path) -> index of its last entry
    in_string = ""
    for no, line in enumerate(text.splitlines(), 1):
        if in_string:
            if line.count(in_string) % 2:
                in_string = ""
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            array = stripped.startswith("[[")
            parsed = _parse_key(stripped, 2 if array else 1)
            if parsed is None or not stripped.startswith("]]" if array else "]", parsed[1]):
                continue
            path: Path_ = ()
            for part in parsed[0]:
                path += (part,)
                if path in counts:
                    path += (counts[path],)
            if array:
                if path and isinstance(path[-1], int):
                    path = path[:-1]
                counts[path] = counts.get(path, -1) + 1
                # a new entry forgets the sub-arrays of the previous one
                for key in [k for k in counts if len(k) > len(path) and k[:len(path)] == path]:
                    del counts[key]
                path += (counts[path],)
            table = path
            out.append((no, table))
            continue
        parsed = _parse_key(line, 0)
        if parsed is None or parsed[1] >= len(line) or line[parsed[1]] != "=":
            continue
        out.append((no, table + tuple(parsed[0])))
        value = line[parsed[1] + 1:]
        for quote in ('"""', "'''"):
            if value.count(quote) % 2:
                in_string = quote
                break
    return out


def line_of(text: str, path: Path_) -> int | None:
    """The line (from 1) that sets ``path`` in a TOML text: the key itself, else the
    closest table or key above it (a key inside an inline table, say)."""
    path = tuple(path)
    best, best_len = None, 0
    for no, found in key_lines(text):
        if found == path:
            return no
        n = len(found)
        if n > best_len and path[:n] == found:
            best, best_len = no, n
    return best


def path_at(text: str, line: int) -> Path_ | None:
    """The key (or table) a line of a TOML text belongs to."""
    found = None
    for no, path in key_lines(text):
        if no > line:
            break
        found = path
    return found


# --------------------------------------------------------------------------- paths in messages


def parse_path(text: str) -> Path_:
    """``window_rule[0].match.app_id`` → ``("window_rule", 0, "match", "app_id")``."""
    out: list[str | int] = []
    for part in text.split("."):
        name, *indices = part.split("[")
        out.append(name)
        out += [int(i.rstrip("]")) for i in indices]
    return tuple(out)


def render_path(path: Path_) -> str:
    """The inverse of :func:`parse_path` (``[0]`` for indices)."""
    text = ""
    for seg in path:
        text += f"[{seg}]" if isinstance(seg, int) else (f".{seg}" if text else str(seg))
    return text


def _names(path: Path_) -> tuple:
    return tuple(seg for seg in path if not isinstance(seg, int))


def message_path(message: str, sections: Iterable[str] | None = None) -> Path_ | None:
    """The config key a message names, e.g. ``ignoring output.DP-1.mode (…)``.

    Only words starting with a known top-level section count (all when
    ``sections`` is None), so plain words of the message are not taken for keys."""
    m = _KEYBIND.search(message)
    if m:
        return ("keybinds", m.group(1).replace("\\'", "'"))
    known = set(sections) if sections is not None else None
    for m in _MESSAGE_PATH.finditer(message):
        path = parse_path(m.group())
        if known is None and len(path) < 2:
            continue
        if known is None or path[0] in known:
            return path
    return None


def _merge(line_path: Path_ | None, msg_path: Path_ | None) -> Path_ | None:
    """The line knows the file's own indices, the message keys inside inline tables."""
    if line_path is None:
        return msg_path
    if msg_path is None:
        return line_path
    names, more = _names(line_path), _names(msg_path)
    if len(more) > len(names) and more[:len(names)] == names:
        return line_path + more[len(names):]
    return line_path


# --------------------------------------------------------------------------- located diagnostics


@dataclass(frozen=True)
class Located:
    """A diagnostic and the key it belongs to.

    ``path`` is the config path in ``diag.file`` (indices of arrays of tables
    counted in that file), ``schema_path`` the schema option it is an instance
    of (``output.<name>.mode``), None for keys the schema does not know."""

    diag: Diagnostic
    path: Path_ | None = None
    schema_path: str | None = None

    @property
    def section(self) -> str | None:
        return str(self.path[0]) if self.path else None

    @property
    def file(self) -> str | None:
        return self.diag.file

    @property
    def is_error(self) -> bool:
        return self.diag.is_error


def locate(validation: Validation | Iterable[Diagnostic], *, read_text: Callable[[str], str | None] | None = None,
           schema=None, sections: Iterable[str] | None = None) -> list[Located]:
    """Attach the config path (and schema path) to each diagnostic.

    ``read_text(file)`` returns the text Umbriel validated for that file (None
    when unknown); ``schema`` is a :class:`umbrielmod.schema.Schema` or None."""
    diags = validation.diagnostics if isinstance(validation, Validation) else list(validation)
    if sections is None and schema is not None:
        sections = set(schema.sections()) | {"keybinds"}
    texts: dict[str, str | None] = {}
    out = []
    for d in diags:
        line_path = None
        if d.file and d.line and read_text is not None:
            if d.file not in texts:
                try:
                    texts[d.file] = read_text(d.file)
                except (OSError, ValueError):
                    texts[d.file] = None
            if texts[d.file] is not None:
                line_path = path_at(texts[d.file], d.line)
        path = _merge(line_path, message_path(d.message, sections))
        schema_path = None
        if path and schema is not None:
            schema_path = schema.schema_path(path)
            if schema_path is not None and schema_path not in schema.options:
                schema_path = None
        out.append(Located(d, path, schema_path))
    return out


class Diagnostics:
    """The located findings of one validation, with the lookups the UI needs."""

    def __init__(self, items: Iterable[Located] = (), *, main: str | None = None):
        self.items = list(items)
        self.main = os.path.realpath(main) if main else None  # the main config file

    def __bool__(self) -> bool:
        return bool(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    def __eq__(self, other) -> bool:
        return isinstance(other, Diagnostics) and self.items == other.items

    __hash__ = None

    @staticmethod
    def _same_file(a: str | None, b: str | None) -> bool:
        return bool(a and b) and os.path.realpath(a) == os.path.realpath(b)

    def for_option(self, path: Path_, file: str | None = None) -> list[Located]:
        """Findings for the key ``path`` as shown by a row editing ``file``.

        Keys inside arrays of tables are counted per file, so they match only
        in that file; other keys match in every file (Umbriel merges them)."""
        path = tuple(path)
        out = []
        for it in self.items:
            if it.path != path:
                continue
            if any(isinstance(seg, int) for seg in path) and file is not None and it.file is not None \
                    and not self._same_file(it.file, file):
                continue
            out.append(it)
        return out

    def under(self, prefix: Path_, file: str | None = None) -> list[Located]:
        """Findings for ``prefix`` itself or any key below it."""
        prefix = tuple(prefix)
        out = []
        for it in self.items:
            if it.path is None or it.path[:len(prefix)] != prefix:
                continue
            if any(isinstance(seg, int) for seg in prefix) and file is not None and it.file is not None \
                    and not self._same_file(it.file, file):
                continue
            out.append(it)
        return out

    def for_sections(self, sections: Iterable[str]) -> list[Located]:
        wanted = set(sections)
        return [it for it in self.items if it.section in wanted]

    def for_file(self, file: str) -> list[Located]:
        return [it for it in self.items if self._same_file(it.file, file)]

    def is_main(self, file: str | None) -> bool:
        return self.main is not None and self._same_file(file, self.main)


# --------------------------------------------------------------------------- findings with and without a row


@dataclass(frozen=True)
class RowKey:
    """The key a row of a page edits (an option row) or stands for (a keybind, a rule entry).

    ``file`` is the real path of the file the row edits; None when unknown."""

    path: Path_
    file: str | None = None


def has_row(item: Located, rows: Iterable[RowKey]) -> bool:
    """Whether one of ``rows`` is the row of the key ``item`` names (not just an entry around it).

    Keys inside arrays of tables are counted per file, so they match only a
    row of that file; other keys match in every file (Umbriel merges them)."""
    if item.path is None:
        return False
    path = tuple(item.path)
    indexed = any(isinstance(seg, int) for seg in path)
    for row in rows:
        if tuple(row.path) != path:
            continue
        if indexed and item.file and row.file and not Diagnostics._same_file(item.file, row.file):
            continue
        return True
    return False


def split_by_row(items: Iterable[Located], rows: Iterable[RowKey]) -> tuple[list[Located], list[Located]]:
    """(findings shown at a row of their key, findings without one) – together all of ``items``.

    A page lists the second part on its own, so every finding its badge counts can be found there."""
    rows = list(rows)
    shown, unrowed = [], []
    for it in items:
        (shown if has_row(it, rows) else unrowed).append(it)
    return shown, unrowed


_UNKNOWN_KEY = re.compile(r"\bunknown key\b", re.IGNORECASE)


def removable(item: Located, text: str) -> bool:
    """Whether "Remove key" may delete the key ``item`` names from the TOML ``text`` it was found in.

    Only for keys Umbriel reports as unknown (it ignores them, so removing one changes
    nothing it does) and that the schema does not know either, when the key is a plain
    ``key = value`` line of that file: not a table, not a dotted key, not a key inside
    an inline table. The path must come from that file (file and line known), so the
    indices of arrays of tables are this file's."""
    d = item.diag
    if item.path is None or item.schema_path is not None or not d.file or not d.line:
        return False
    if not _UNKNOWN_KEY.search(d.message) or not isinstance(item.path[-1], str):
        return False
    path = tuple(item.path)
    lines = text.splitlines()
    for no, found in key_lines(text):
        if found != path:
            continue
        line = lines[no - 1]
        if line.lstrip().startswith("["):
            return False  # a table header: everything below it would go
        parsed = _parse_key(line, 0)
        return parsed is not None and len(parsed[0]) == 1
    return False


def count_label(items: list[Located]) -> tuple[int, str]:
    """(number, "error" or "warning") for a badge: errors win."""
    return len(items), ("error" if any(it.is_error for it in items) else "warning")


def short_location(diag: Diagnostic, base: str | None = None) -> str:
    """``file:line`` (no column) relative to ``base`` when below it."""
    if not diag.file:
        return ""
    name = diag.file
    if base and os.path.isabs(name) and name.startswith(base.rstrip(os.sep) + os.sep):
        name = os.path.relpath(name, base)
    return f"{name}:{diag.line}" if diag.line else name
