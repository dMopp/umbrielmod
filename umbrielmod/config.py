"""Comment-preserving access to Umbriel's TOML configuration.

All edits go through tomlkit so comments, ordering and formatting survive
round-trips (including trailing markers such as `# game-hz`). Saving validates
the whole configuration with `umbriel config validate` on a scratch copy of
the config directory before anything on disk is replaced.
"""

from __future__ import annotations

import copy
import ctypes
import datetime as _dt
import difflib
import errno
import os
import secrets
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

import tomlkit
from tomlkit.container import Container, OutOfOrderTableProxy
from tomlkit.items import AoT, Array, InlineTable, Item, String, StringType, Table, Whitespace

from . import paths, settings, umbriel
from .i18n import _

Path_ = tuple  # tuple[str | int, ...]

_MISSING = object()

# UmbrielMod's own settings (umbrielmod/settings.py)
EDITABLE_SETTING = "editable_includes"  # included files to edit in UmbrielMod, by path
TARGET_SETTING = "new_entry_files"  # top-level section -> the file new entries of it go to


def config_dir() -> Path:
    return paths.config_home() / "umbriel"


def default_config_path() -> Path:
    return config_dir() / "config.toml"


def packaged_config() -> Path | None:
    """The file Umbriel falls back to without a user configuration: each
    ``$XDG_CONFIG_DIRS/umbriel/config.toml``, then the one packaged with the
    selected Umbriel (``umbriel.binary()``, which may be a test build)."""
    dirs = [Path(d) / "umbriel" for d in os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg").split(":") if d]
    binary = shutil.which(umbriel.binary())
    if binary:
        dirs.append(Path(os.path.realpath(binary)).parent.parent / "share" / "umbriel")
    data_dirs = [d for d in os.environ.get("XDG_DATA_DIRS", "").split(":") if d]
    dirs += [Path(d) / "umbriel" for d in (*data_dirs, "/usr/local/share", "/usr/share")]
    return next((d / "config.toml" for d in dirs if (d / "config.toml").is_file()), None)


def state_dir() -> Path:
    return paths.state_home() / "umbrielmod"


def backup_dir() -> Path:
    return state_dir() / "backups"


# --------------------------------------------------------------------------- helpers


def _body(container) -> Container:
    """The underlying tomlkit Container of a document/table/inline table."""
    if isinstance(container, Container):
        return container
    return container.value


# tomlkit has no public API to insert a key at a position or to rename a key in
# place. Container._insert_at(index, key, item) and Container._replace(old, new,
# item) are private but exist unchanged from 0.13 to 0.15.3 (checked for every
# release in that range); tests/test_config.py::test_private_tomlkit_api fails
# as soon as a release drops one of them. At runtime a missing method is
# reported on stderr and the edit still happens, only at a worse position.
_INSERT_AT = "_insert_at"
_REPLACE = "_replace"
_reported_missing: set[str] = set()


def _private_api(container, name: str):
    """The private tomlkit Container method ``name``, or None after reporting
    once on stderr that this tomlkit version lacks it."""
    method = getattr(_body(container), name, None)
    if method is None and name not in _reported_missing:
        _reported_missing.add(name)
        print(
            f"umbrielmod: tomlkit {getattr(tomlkit, '__version__', '?')} has no "
            f"Container.{name}; new or renamed keys are placed at the end of their table",
            file=sys.stderr,
        )
    return method


def _is_split(container) -> bool:
    """``container`` is a table whose parts are not next to each other in the file
    (``[a]``, ``[b]``, ``[a.c]``, or ``a.x`` and ``a.y`` at the top level). tomlkit
    gives a proxy for it that has no body of its own."""
    return isinstance(container, OutOfOrderTableProxy)


def _insert_index(container, is_table: bool) -> int | None:
    """Body index right after the last key/value pair (for a sub-table: after
    the last key of any kind), so new keys are not appended after a comment
    that introduces the next section. None if there is no such key."""
    body = _body(container).body
    for idx in range(len(body) - 1, -1, -1):
        key, item = body[idx]
        if key is not None and (is_table or not isinstance(item, (Table, AoT))):
            return idx + 1
    return None


def _insert(container, key: str, value) -> None:
    """Insert a new key at a sensible position inside ``container``."""
    if isinstance(container, InlineTable):
        container[key] = value
        return
    if _is_split(container):  # its parts are apart in the file: tomlkit picks the place
        container[key] = value
        return
    is_table = isinstance(value, (Table, AoT))
    if isinstance(container, tomlkit.TOMLDocument) and is_table:
        container.add(key, value)
        return
    idx = _insert_index(container, is_table)
    # _insert_at cannot append: an index past the last entry means "at the end".
    if idx is None or idx >= len(_body(container).body):
        container.add(key, value)
        return
    insert_at = _private_api(container, _INSERT_AT)
    if insert_at is None:
        container.add(key, value)
        return
    insert_at(idx, key, value)
    _mirror(container, key)


def _mirror(container, key: str) -> None:
    """A Table also keeps its keys in its own dict; Container._insert_at only
    fills the body, and without this ``del table[key]`` raises KeyError."""
    if isinstance(container, Table):
        dict.__setitem__(container, key, _body(container)[key])


def _literal_string(item) -> bool:
    """``item`` is a literal string ('…': backslashes are kept as they are)."""
    return isinstance(item, String) and item.type == StringType.SLL


def _can_be_literal(value: str) -> bool:
    return "'" not in value and not any(c != "\t" and (ord(c) < 32 or c == "\x7f") for c in value)


def _copy_trivia(old: Item, new: Item) -> Item:
    if isinstance(old, Item) and isinstance(new, Item) and not isinstance(new, (Table, AoT)):
        new.trivia.comment = old.trivia.comment
        new.trivia.comment_ws = old.trivia.comment_ws
        new.trivia.indent = old.trivia.indent
    return new


def _child(container, seg):
    if isinstance(seg, int):
        if isinstance(container, (AoT, list)) and -len(container) <= seg < len(container):
            return container[seg]
        return _MISSING
    if isinstance(container, (Table, InlineTable, Container, dict)) and seg in container:
        return container[seg]
    return _MISSING


def toml_array(items: list):
    """A TOML array that goes multi-line once it holds several entries."""
    arr = tomlkit.array()
    arr.extend(items)
    if len(items) > 1:
        arr.multiline(True)
    return arr


def plain(value):
    """Convert tomlkit items into plain Python values."""
    if hasattr(value, "unwrap"):
        return value.unwrap()
    return value


def toml_literal(value) -> str:
    """Render a Python value as an inline TOML literal."""
    doc = tomlkit.document()
    doc["v"] = value
    return doc.as_string().split("=", 1)[1].strip()


def parse_literal(text: str):
    """Parse an inline TOML literal (raises ValueError on syntax errors)."""
    try:
        return tomlkit.parse(f"v = {text}")["v"].unwrap()
    except Exception as exc:  # tomlkit raises its own exception hierarchy
        raise ValueError(str(exc)) from exc


def text_or_list_shown(value) -> str:
    """What the field of a "string or list of strings" option (the regexes of rules)
    shows: one string as it is, without quotes or escaping; a list as a TOML list."""
    return value if isinstance(value, str) else toml_literal(value)


def text_or_list_value(text: str) -> str | list[str]:
    """The value typed into such a field: a TOML list of strings when it is one
    (``["firefox", "chromium"]``), else the text itself, backslashes and all; a
    regex that only starts with a bracket (``[Ff]irefox``) stays text."""
    if text.lstrip().startswith("["):
        try:
            value = parse_literal(text.strip())
        except ValueError:
            return text
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return value
    return text


# --------------------------------------------------------------------------- one TOML file


_BOM = b"\xef\xbb\xbf"


def read_text(path: Path) -> str:
    """A file's text as it is edited: line ends as ``\\n``, without a byte order
    mark (Umbriel skips it, tomlkit does not). ``atomic_write`` puts both back."""
    return Path(path).read_text(encoding="utf-8").removeprefix("\ufeff")


def _lines(text: str) -> list[str]:
    """The lines of ``text`` with their line break; only ``\\n`` ends a line in TOML."""
    lines = text.split("\n")
    return [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])


def _line_map(src: list[str], base: list[str]) -> list[int | None]:
    """For each line of ``base``, the index of the same line in ``src``.

    ``base`` holds the lines of ``src`` in another order (whole blocks moved),
    so the longest common runs are matched first and what is left over is
    matched again, until nothing more pairs up."""
    out: list[int | None] = [None] * len(base)
    left_b, left_s = list(range(len(base))), list(range(len(src)))
    while left_b and left_s:
        matcher = difflib.SequenceMatcher(None, [base[i] for i in left_b], [src[j] for j in left_s],
                                          autojunk=False)
        blocks = [m for m in matcher.get_matching_blocks() if m.size]
        if not blocks:
            break
        for a, b, size in blocks:
            for k in range(size):
                out[left_b[a + k]] = left_s[b + k]
        used_b = {left_b[a + k] for a, _b, size in blocks for k in range(size)}
        used_s = {left_s[b + k] for _a, b, size in blocks for k in range(size)}
        left_b = [i for i in left_b if i not in used_b]
        left_s = [j for j in left_s if j not in used_s]
    return out


def _replay(src: str, base: str, rendered: str) -> str | None:
    """The edits that turn ``base`` into ``rendered``, made on ``src`` instead.

    ``base`` is what tomlkit renders for the unedited ``src``. Where it does not
    give ``src`` back – tomlkit pulls a ``[[name]]`` entry that stands after
    other tables up to the first entry of that name – saving ``rendered`` would
    move the user's blocks around. Changed, added and removed lines are put
    where the lines next to them stand in ``src`` instead. ``None`` when that
    does not give the same configuration as ``rendered``."""
    src_lines, new_lines = _lines(src), _lines(rendered)
    base_keys, new_keys = [line.rstrip("\n") for line in _lines(base)], [line.rstrip("\n") for line in new_lines]
    where = _line_map([line.rstrip("\n") for line in src_lines], base_keys)
    if None in where:
        return None
    drop: set[int] = set()
    after: dict[int, list[str]] = {}  # src line index (-1: before the first) -> lines to add after it
    for op, b1, b2, n1, n2 in difflib.SequenceMatcher(None, base_keys, new_keys, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        old = [where[i] for i in range(b1, b2)]
        drop.update(old)
        added = new_lines[n1:n2]
        if old:
            anchor = min(old)
        elif b1 == len(base_keys) and next((s for s in map(str.strip, added) if s), "").startswith("["):
            anchor = len(src_lines) - 1  # a table tomlkit adds at the end goes to the end of the file
        else:
            anchor = where[b1 - 1] if b1 else -1
        after.setdefault(anchor, []).extend(added)
    lines = list(after.get(-1, []))
    for i, line in enumerate(src_lines):
        if i not in drop:
            lines.append(line)
        lines.extend(after.get(i, []))
    out: list[str] = []
    for line in lines:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"  # the last line of src had no line break
        out.append(line)
    text = "".join(out)
    try:
        if tomlkit.parse(text).unwrap() != tomlkit.parse(rendered).unwrap():
            return None
    except Exception:  # tomlkit raises its own exception hierarchy
        return None
    return text


def _header_path(line: str) -> tuple[str, ...]:
    """``[a."b.c"]`` or ``[[a.b]]`` -> its keys; raises TOMLDecodeError."""
    out: list[str] = []
    node = tomllib.loads(line)
    while isinstance(node, dict) and node:
        key, node = next(iter(node.items()))
        out.append(key)
    return tuple(out)


@dataclass
class _Block:
    """The lines of one table header and what stands below it, up to the next header."""

    path: tuple[str, ...]
    array: bool  # [[path]]
    start: int  # with the comment lines directly above the header, which belong to it
    header: int
    end: int = 0


def _table_blocks(lines: list[str]) -> list[_Block]:
    out: list[_Block] = []
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("["):
            continue
        try:  # a header only where a table may end: not inside a multi-line array or string
            tomllib.loads("".join(lines[out[-1].header if out else 0:i]))
            path = _header_path(line)
        except tomllib.TOMLDecodeError:
            continue
        start, floor = i, out[-1].header + 1 if out else 0
        while start > floor and lines[start - 1].lstrip().startswith("#"):
            start -= 1
        if start == 0:
            start = i  # the first lines introduce the file
        if start < i:
            try:
                tomllib.loads("".join(lines[floor - 1 if out else 0:start]))
            except tomllib.TOMLDecodeError:  # "#" lines at the end of a multi-line string
                start = i
        if out:
            out[-1].end = start
        out.append(_Block(path, line.lstrip().startswith("[["), start, i))
    if out:
        out[-1].end = len(lines)
    return out


def _entries(blocks: list[_Block], path: Path_) -> list[list[_Block]]:
    """The blocks of each ``[[path]]`` entry: its own and those of its sub-tables."""
    out: list[list[_Block]] = []
    for b in blocks:
        if b.array and b.path == path:
            out.append([b])
        elif out and b.path[:len(path)] == path:
            out[-1].append(b)
    return out


def _without(lines: list[str], blocks: list[_Block], *, keep_comments: bool = False) -> str:
    drop = {i for b in blocks for i in range(b.header if keep_comments else b.start, b.end)}
    text = "".join(line for i, line in enumerate(lines) if i not in drop)
    if len(lines) - 1 in drop and text.strip():
        text = text.rstrip("\n") + "\n"  # no blank lines left over at the end
    return text


class TomlFile:
    def __init__(self, path: Path, *, included_by: TomlFile | None = None, optional: bool = False,
                 seed: Path | None = None):
        self.path = Path(path)
        self.seed = seed  # starting content while the file does not exist yet
        self.included_by = included_by
        self.optional = optional
        self.exists = False
        self.text = ""
        self.doc = tomlkit.document()
        # the text ``doc`` was parsed from and what tomlkit renders for it unedited:
        # they differ where tomlkit moves blocks around (see _replay)
        self._src = self._base = ""
        self._replayed: tuple[str, str] | None = None  # (rendered, as_string()) of the last call
        self.error: str | None = None
        self.reload()

    @property
    def real_path(self) -> Path:
        return Path(os.path.realpath(self.path))

    @property
    def abs_path(self) -> Path:
        """Where the file is linked in. Umbriel resolves relative includes from here."""
        return Path(os.path.abspath(self.path))

    def reload(self) -> bool:
        """Read the file again; True when its text is another one than before."""
        before = self.text
        self._load()
        return self.text != before

    def _load(self) -> None:
        self.error = None
        self.unreadable = False  # what is on disk was no text when it was loaded
        try:
            self.text = read_text(self.path)
            self.exists = True
        except FileNotFoundError:
            self.text, self.exists = "", False
            if self.seed is not None:
                try:
                    self.text = read_text(self.seed)
                except (OSError, ValueError):
                    self.text = ""
        except (OSError, ValueError) as exc:  # unreadable, a directory, not UTF-8
            self.text, self.exists = "", True
            self.unreadable = True
            self._parse("")
            self.error = str(exc)
            return
        try:
            self._parse(self.text)
        except Exception as exc:
            self._parse("")
            self.error = str(exc)

    def _parse(self, text: str) -> None:
        """Make ``doc`` the parsed ``text``; tomlkit's exceptions pass through."""
        doc = tomlkit.parse(text)
        self.doc, self._src, self._base, self._replayed = doc, text, doc.as_string(), None

    def saved(self, path: Path_, default=None):
        """The value of ``path`` as the file holds it on disk (as loaded or last saved),
        whatever was edited since; ``default`` when it is not set there."""
        if getattr(self, "_saved_text", None) != self.text:
            try:
                self._saved_doc = plain(tomlkit.parse(self.text))
            except Exception:
                self._saved_doc = {}
            self._saved_text = self.text
        node = self._saved_doc
        for seg in path:
            try:
                node = node[seg]
            except (KeyError, IndexError, TypeError):
                return default
        return node

    @property
    def dirty(self) -> bool:
        # A file that could not be parsed has an empty document: it must never
        # count as changed, or saving would replace it with nothing.
        return self.error is None and self.as_string() != self.text

    def as_string(self) -> str:
        if self.error is not None:
            return self.text
        rendered = self.doc.as_string()
        if rendered == self._base:
            return self._src  # unedited, also where tomlkit would reorder it
        if self._src == self._base:
            return rendered
        if self._replayed is None or self._replayed[0] != rendered:
            replayed = _replay(self._src, self._base, rendered)
            self._replayed = (rendered, rendered if replayed is None else replayed)
        return self._replayed[1]

    def set_text(self, text: str) -> None:
        """Replace the whole document (raw editor); raises ValueError."""
        try:
            self._parse(text)
        except Exception as exc:
            raise ValueError(str(exc)) from exc
        self.error = None

    # ----------------------------------------------------------------- paths

    def get(self, path: Path_, default=None):
        cur = self.doc
        for seg in path:
            cur = _child(cur, seg)
            if cur is _MISSING:
                return default
        return plain(cur)

    def get_item(self, path: Path_):
        cur = self.doc
        for seg in path:
            cur = _child(cur, seg)
            if cur is _MISSING:
                return None
        return cur

    def has(self, path: Path_) -> bool:
        return self.get_item(path) is not None

    def set(self, path: Path_, value) -> None:
        """Set a value, creating intermediate tables as needed.

        Intermediate tables below an array-of-tables entry or inside an inline
        table are created inline (``match = { ... }``); everything else gets a
        regular ``[a.b]`` table.
        """
        if not path:
            raise ValueError("empty path")
        cur = self.doc
        inline = False
        for i, seg in enumerate(path[:-1]):
            nxt = _child(cur, seg)
            if nxt is _MISSING:
                if isinstance(seg, int):
                    raise KeyError(f"index {seg} out of range in {path[:i]}")
                if inline or isinstance(cur, InlineTable) or isinstance(path[i - 1] if i else None, int):
                    nxt = tomlkit.inline_table()
                else:
                    nxt = tomlkit.table()
                    nxt.trivia.indent = ""
                    # trailing blank line keeps the next [header] visually separated;
                    # later keys are inserted before it (see _insert_index)
                    nxt.value.body.append((None, Whitespace("\n")))
                _insert(cur, seg, nxt)
                nxt = cur[seg]
            if isinstance(seg, int):
                inline = True  # children of [[x]] entries default to inline tables
            if isinstance(nxt, InlineTable):
                inline = True
            cur = nxt
        key = path[-1]
        if isinstance(key, int):
            cur[key] = value
            return
        new = tomlkit.item(value)
        old_item = cur.item(key) if key in cur and hasattr(cur, "item") else None
        if isinstance(value, str) and _literal_string(old_item) and _can_be_literal(value):
            new = tomlkit.string(value, literal=True)  # a hand-written '…' (a regex, say) stays one
        if isinstance(new, Table):  # dict values are always written inline
            it = tomlkit.inline_table()
            it.update(value)
            new = it
        if key in cur:
            old = cur.item(key) if hasattr(cur, "item") else cur[key]
            if plain(old) == value and type(plain(old)) is type(value):
                return
            cur[key] = _copy_trivia(old, new)
        else:
            _insert(cur, key, new)

    def _edit_blocks(self, make: Callable[[list[str], list[_Block]], str | None], expected: Callable[[dict], None],
                     tidy: Callable[[dict], None] = lambda data: None) -> bool:
        """Edit whole ``[table]`` blocks as text, so each keeps the comments above its header.
        tomlkit counts those to the table before. ``make`` returns the new text (None: not
        possible); it is used only when it gives the configuration ``expected`` makes of the
        present one, else nothing is changed and False returned. ``tidy`` removes from
        both what does not matter in that comparison."""
        lines = _lines(self.as_string())
        try:
            text = make(lines, _table_blocks(lines))
            if text is None:
                return False
            want = plain(self.doc)
            expected(want)
            got = tomllib.loads(text)
            tidy(got)
            tidy(want)
            if got != want:
                return False
            self.set_text(text)
        except (ValueError, KeyError, IndexError, TypeError):
            return False
        return True

    def _delete_blocks(self, path: Path_, prune: bool) -> bool:
        """``delete`` for a ``[path]`` table or a ``[[path]]`` entry written with headers."""
        *parents, last = path
        table = tuple(parents) if isinstance(last, int) else tuple(path)
        if not all(isinstance(seg, str) for seg in table):
            return False

        def make(lines: list[str], blocks: list[_Block]) -> str | None:
            if isinstance(last, int):
                return _without(lines, _entries(blocks, table)[last])
            gone = [b for b in blocks if b.path[:len(table)] == table]
            return _without(lines, gone, keep_comments=prune) if gone else None

        def expected(data: dict) -> None:
            for seg in parents:
                data = data[seg]
            del data[last]

        def tidy(data: dict) -> None:  # an empty parent: there only because of what was in it
            for n in range(len(parents), 0, -1):
                holder = data
                for seg in parents[:n - 1]:
                    holder = holder.get(seg, {})
                if not holder.get(parents[n - 1], True):
                    del holder[parents[n - 1]]

        return self._edit_blocks(make, expected, tidy)

    def delete(self, path: Path_, *, prune: bool = False) -> None:
        item = self.get_item(path)
        if isinstance(item, Table) and not isinstance(item, InlineTable) and self._delete_blocks(path, prune):
            if prune and len(path) > 1 and self.get(path[:-1]) == {}:
                self.delete(path[:-1], prune=True)
            return
        parent = self.get_item(path[:-1]) if len(path) > 1 else self.doc
        if parent is None:
            return
        key = path[-1]
        if isinstance(key, int):
            if isinstance(parent, AoT) and -len(parent) <= key < len(parent):
                body = parent.body
                body.pop(key)
            elif isinstance(parent, Array) and -len(parent) <= key < len(parent):
                del parent[key]  # inline array: `window_rule = [{ ... }]`
            return
        if key in parent:
            del parent[key]
        if prune and len(path) > 1 and not isinstance(path[-2], int):
            if isinstance(parent, (Table, InlineTable)) and len(parent) == 0:
                self.delete(path[:-1], prune=True)

    def move(self, path: Path_, new_path: Path_) -> None:
        """Move a value to another place (another table, created as needed) with its trailing
        comment; comments on lines of their own stay where they are."""
        old = self.get_item(path)
        if old is None:
            raise KeyError(path)
        self.set(new_path, plain(old))
        new = self.get_item(new_path)
        if isinstance(old, Item) and isinstance(new, Item) and not isinstance(new, (Table, AoT)):
            new.trivia.comment, new.trivia.comment_ws = old.trivia.comment, old.trivia.comment_ws
        self.delete(path)

    def rename(self, path: Path_, new_key: str, value=_MISSING) -> None:
        """Rename a key in place (keeps its position and trailing comment).

        A sub-table (``[keybinds."Mod+X"]``) keeps its header position, the
        comments above it and those of the keys that stay."""
        parent = self.get_item(path[:-1]) if len(path) > 1 else self.doc
        old_key = path[-1]
        if parent is None or old_key not in parent:
            raise KeyError(path)
        if new_key != old_key and new_key in parent:
            raise KeyError(f"{new_key} already exists")
        old = parent.item(old_key) if hasattr(parent, "item") else parent[old_key]
        if isinstance(old, Table) and not isinstance(old, InlineTable):
            if value is _MISSING or isinstance(value, dict):
                self._rename_table(parent, old_key, new_key, old, value)
                return
            # a table becomes a plain value: it belongs among the keys, not after the sub-tables
            del parent[old_key]
            _insert(parent, new_key, tomlkit.item(value))
            return
        new = old if value is _MISSING else _copy_trivia(old, tomlkit.item(value))
        if isinstance(new, Table) and not isinstance(new, InlineTable) and value is not _MISSING:
            it = tomlkit.inline_table()
            it.update(value)
            new = _copy_trivia(old, it)
        if new_key == old_key:
            parent[old_key] = new
            return
        replace = None if _is_split(parent) else _private_api(parent, _REPLACE)
        if replace is None:
            del parent[old_key]
            _insert(parent, new_key, new)
            return
        replace(old_key, new_key, new)

    def _rename_table(self, parent, old_key: str, new_key: str, old: Table, value) -> None:
        if value is not _MISSING:
            _sync_table(old, value)
        if new_key == old_key:
            return
        body = [] if _is_split(parent) else _body(parent).body
        idx = next((i for i, (k, item) in enumerate(body) if k is not None and k.key == old_key and item is old), None)
        moved = Table(old.value, old.trivia, old.is_aot_element(), is_super_table=old.is_super_table(), name=new_key)
        del parent[old_key]  # leaves a placeholder at idx, so the index stays valid
        insert_at = _private_api(parent, _INSERT_AT) if idx is not None else None
        if insert_at is None:
            _insert(parent, new_key, moved)
            return
        insert_at(idx, new_key, moved)
        _mirror(parent, new_key)

    def append_table(self, path: Path_, value: dict | None = None) -> int:
        """Append an entry to an array of tables; returns its index.

        An inline array (``window_rule = [{ ... }]``) gets an inline table, so
        the file stays valid TOML."""
        aot = self.get_item(path)
        if isinstance(aot, Array):
            entry = tomlkit.inline_table()
            entry.update(value or {})
            aot.append(entry)
            return len(aot) - 1
        if aot is not None and not isinstance(aot, AoT):
            raise ValueError(f"{'.'.join(map(str, path))} is not an array of tables")
        table = tomlkit.table()
        for k, v in (value or {}).items():
            table[k] = v
        if aot is None:
            new = tomlkit.aot()
            new.append(table)
            parent = self.get_item(path[:-1]) if len(path) > 1 else self.doc
            parent.add(path[-1], new) if parent is self.doc else _insert(parent, path[-1], new)
            return 0
        aot.append(table)
        return len(aot) - 1

    def _move_blocks(self, path: Path_, index: int, new_index: int) -> bool:
        """``move_table`` for entries written with ``[[path]]`` headers."""
        def make(lines: list[str], blocks: list[_Block]) -> str | None:
            entries = _entries(blocks, path)
            moved, target = entries[index], entries[new_index]
            taken = [i for b in moved for i in range(b.start, b.end)]
            own = "".join(lines[i] for i in taken).rstrip("\n") + "\n"
            at = target[0].start if new_index < index else target[-1].end
            before = "".join(line for i, line in enumerate(lines[:at]) if i not in set(taken))
            after = "".join(line for i, line in enumerate(lines[at:], at) if i not in set(taken))
            if before and not before.endswith("\n"):
                before += "\n"
            if new_index > index and before.strip() and not before.endswith("\n\n"):
                before += "\n"
            return (before + own + ("\n" if after.strip() else "") + after).rstrip("\n") + "\n"

        def expected(data: dict) -> None:
            node = data
            for seg in path:
                node = node[seg]
            node.insert(new_index, node.pop(index))

        return index != new_index and all(isinstance(s, str) for s in path) and self._edit_blocks(make, expected)

    def move_table(self, path: Path_, index: int, new_index: int) -> None:
        aot = self.get_item(path)
        if not isinstance(aot, (AoT, Array)) or not (0 <= index < len(aot) and 0 <= new_index < len(aot)):
            return
        if isinstance(aot, Array):  # inline array: tomlkit keeps commas and comments in order
            entry = aot[index]
            del aot[index]
            aot.insert(new_index, entry)
            return
        if self._move_blocks(tuple(path), index, new_index):
            return
        body = aot.body
        body.insert(new_index, body.pop(index))
        # tomlkit renders from the AoT body list, so this keeps comments in tables


def _sync_table(table: Table, value: dict) -> None:
    """Make ``table`` hold exactly ``value``, keeping the comments of keys that stay."""
    for key in [k for k in table if k not in value]:
        del table[key]
    for key, v in value.items():
        new = tomlkit.item(v)
        if isinstance(new, Table):
            new = tomlkit.inline_table()
            new.update(v)
        if key in table:
            old = table.item(key)
            if plain(old) == v and type(plain(old)) is type(v):
                continue
            table[key] = _copy_trivia(old, new)
        else:
            _insert(table, key, new)


# --------------------------------------------------------------------------- merging files


def _tables_only(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, dict) for v in value)


def merge_value(base, overlay):
    """``overlay`` (a later file's value) applied on ``base`` the way Umbriel merges
    files (``deepMerge`` in src/config/config_merge.cpp): tables merge by key, a
    non-empty list of tables adds to a list of tables (rule lists collect), and
    everything else – also an empty list, which drops what came before – replaces."""
    if isinstance(overlay, dict):
        if isinstance(base, dict):
            out = dict(base)
            for key, value in overlay.items():
                out[key] = merge_value(out.get(key, _MISSING), value)
            return out
        return copy.deepcopy(overlay)
    if isinstance(overlay, list) and overlay and _tables_only(overlay) and isinstance(base, list) \
            and _tables_only(base):
        return list(base) + copy.deepcopy(overlay)
    return copy.deepcopy(overlay)


def merge_files(layers: list[dict]) -> dict:
    """Parsed files (in apply order) merged into one table. Each file's ``include``
    only says what it reads, so it is left out."""
    out: dict = {}
    for layer in layers:
        out = merge_value(out, {k: v for k, v in layer.items() if k != "include"})
    return out


# --------------------------------------------------------------------------- whole config


class Config:
    """The main config file plus everything it includes."""

    def __init__(self, path: Path | None = None, *, test_build: bool = False):
        path = Path(path or default_config_path())
        self.test_build = test_build  # a Test Drive build's copy, with its own community effects
        self.main = TomlFile(path, seed=packaged_config() if path == default_config_path() else None)
        self.files: list[TomlFile] = []
        # files with unsaved edits that nothing includes any more: they come back with their edits
        self.detached: list[TomlFile] = []
        self.pending_raw: dict[Path, str] = {}  # non-TOML files (shaders) to write on save
        # one step: the texts of the files it changes, to restore together
        self.undo_stack: list[tuple[tuple[Path, str], ...]] = []
        self.redo_stack: list[tuple[tuple[Path, str], ...]] = []
        unlocked = settings.get(EDITABLE_SETTING, [])
        self.unlocked: set[str] = set(unlocked) if isinstance(unlocked, list) else set()
        targets = settings.get(TARGET_SETTING, {})
        self.entry_targets: dict[str, str] = dict(targets) if isinstance(targets, dict) else {}
        self.resolve_includes()

    @property
    def dir(self) -> Path:
        # not the link's target: a config linked into the Nix store lives next to
        # its includes in ~/.config/umbriel, not in /nix/store
        return self.main.abs_path.parent

    def resolve_includes(self) -> None:
        old = {f.real_path: f for f in [*self.detached, *self.files[1:]]}
        files = [self.main]
        order: list[TomlFile] = []
        self._walk(self.main, depth=0, seen={self.main.real_path}, old=old, out=files, order=order)
        order.append(self.main)
        self._order = order
        # one assignment: a validation running in a thread (LiveCheck) never sees a half-built list
        self.files = files
        self.detached = [f for f in old.values() if f not in files and f.dirty]

    def _forget_steps(self, tf: TomlFile) -> None:
        """Another program changed ``tf``: undo steps hold whole texts, so going back past
        that change would silently take it back. The steps up to it are dropped."""
        real = tf.real_path
        for stack in (self.undo_stack, self.redo_stack):
            last = max((i for i, step in enumerate(stack) if any(r == real for r, _text in step)), default=-1)
            del stack[:last + 1]

    def _walk(self, tf: TomlFile, depth: int, seen: set, old: dict, out: list[TomlFile],
              order: list[TomlFile]) -> None:
        if depth > 8:
            return
        for optional, key in ((False, ("include", "files")), (True, ("include", "optional", "files"))):
            entries = tf.get(key, [])
            for entry in entries if isinstance(entries, list) else []:
                if not isinstance(entry, str):
                    continue
                p = Path(os.path.expanduser(str(entry)))
                if not p.is_absolute():
                    p = Path(os.path.normpath(tf.abs_path.parent / p))
                real = Path(os.path.realpath(p))
                if real in seen:
                    continue
                seen.add(real)
                # the same object stays: rows and dialogs hold on to the file they edit
                child = old.get(real)
                if child is None:
                    child = TomlFile(p, included_by=tf, optional=optional)
                else:
                    child.path, child.included_by, child.optional = p, tf, optional
                    if not child.dirty and child.reload():
                        self._forget_steps(child)
                out.append(child)
                self._walk(child, depth + 1, seen, old, out, order)
                order.append(child)  # after its own includes

    def includes(self) -> list[TomlFile]:
        return self.files[1:]

    def file_for(self, path: Path) -> TomlFile | None:
        real = Path(os.path.realpath(path))
        return next((f for f in self.files if f.real_path == real), None)

    def dirty_files(self) -> list[TomlFile]:
        return [f for f in self.files if f.dirty]

    @property
    def dirty(self) -> bool:
        return any(f.dirty for f in self.files) or bool(self.dirty_raw())

    def raw_text(self, path: Path) -> str:
        real = Path(os.path.realpath(path))
        if real in self.pending_raw:
            return self.pending_raw[real]
        return read_text(real)

    def set_raw(self, path: Path, text: str) -> None:
        self.pending_raw[Path(os.path.realpath(path))] = text

    def dirty_raw(self) -> dict[Path, str]:
        out = {}
        for p, text in self.pending_raw.items():
            try:
                if read_text(p) == text:
                    continue
            except (OSError, ValueError):
                pass
            out[p] = text
        return out

    def apply_order(self) -> list[TomlFile]:
        """The files in the order Umbriel applies them: each file's includes in
        list order (``files`` before ``optional.files``), each after its own
        includes, and the including file last – so the main file comes last and
        wins (docs/user/configuration.md, "Include").

        ``files`` keeps the order the files are found in (main file first), for
        lists of files; this is the order for values."""
        return list(self._order)

    def definers(self, path: Path_) -> list[TomlFile]:
        """Files that set ``path``, in the order Umbriel applies them (the one that wins last).

        ``include`` is no value that merges: each file's own includes only apply to it."""
        if path and path[0] == "include":
            return [self.main] if self.main.has(path) else []
        return [f for f in self._order if f.has(path)]

    def winner(self, path: Path_) -> TomlFile | None:
        """The file whose value of ``path`` Umbriel uses: the last one to set it.

        For a rule list (``[[window_rule]]``) every file adds entries; this is
        then the file that sets it last."""
        found = self.definers(path)
        return found[-1] if found else None

    def effective(self, path: Path_, default=None):
        """Value as Umbriel sees it, with the files merged in apply order."""
        value = _MISSING
        for f in self.definers(path):
            value = merge_value(value, f.get(path))
        return default if value is _MISSING else value

    def merged(self) -> dict:
        """The whole configuration as Umbriel sees it (without ``include``)."""
        return merge_files([plain(f.doc) for f in self._order])

    def collected(self, path: Path_) -> list[tuple[TomlFile, int]]:
        """Where the entries of a rule list such as ``("window_rule",)`` come from:
        (file, index in that file) in the order Umbriel applies them. A file
        that sets the list to ``[]`` drops what files before it added."""
        out: list[tuple[TomlFile, int]] = []
        collecting = True  # what came before is a rule list (or nothing), so entries add up
        for f in self._order:
            value = f.get(path, _MISSING)
            if value is _MISSING:
                continue
            if isinstance(value, list) and value and _tables_only(value):
                out = (out if collecting else []) + [(f, i) for i in range(len(value))]
                collecting = True
            else:
                out, collecting = [], isinstance(value, list) and not value
        return out

    # ----------------------------------------------------------------- where edits go

    @staticmethod
    def _key(tf: TomlFile) -> str:
        """How the settings name a file: where it is linked in (stable across Nix rebuilds)."""
        return str(tf.abs_path)

    def unlock_blocker(self, tf: TomlFile) -> str | None:
        """Why the included file ``tf`` can never be edited in UmbrielMod, None when it can."""
        if tf.error is not None:
            return _("It is not valid TOML: {error}").format(error=tf.error)
        if not tf.exists and not tf.dirty:
            return _("The file does not exist.")
        if not _writable(tf.real_path) or (tf.real_path.exists() and not os.access(tf.real_path, os.W_OK)):
            if str(tf.real_path).startswith(_NIX_STORE):
                return _("It is in the Nix store: change it in your Nix configuration.")
            return _("It cannot be written (read-only).")
        return None

    def is_unlocked(self, tf: TomlFile) -> bool:
        """The user wants to edit this included file (it may still be blocked, see unlock_blocker)."""
        return self._key(tf) in self.unlocked

    def editable(self, tf: TomlFile) -> bool:
        return tf is self.main or (tf in self.files and self.is_unlocked(tf) and self.unlock_blocker(tf) is None)

    def set_unlocked(self, tf: TomlFile, on: bool) -> None:
        if on:
            self.unlocked.add(self._key(tf))
        else:
            self.unlocked.discard(self._key(tf))
        settings.set(EDITABLE_SETTING, sorted(self.unlocked) or None)

    def editable_files(self) -> list[TomlFile]:
        """The main file and the unlocked includes, in the order Umbriel applies them."""
        return [f for f in self._order if self.editable(f)]

    def set_entry_target(self, section: str, tf: TomlFile | None) -> None:
        """Where new entries of ``section`` go (None: decide by where the section is)."""
        if tf is None:
            self.entry_targets.pop(section, None)
        else:
            self.entry_targets[section] = self._key(tf)
        settings.set(TARGET_SETTING, self.entry_targets or None)

    def chosen_entry_file(self, section: str) -> TomlFile | None:
        """The file picked for new entries of ``section``, when it can still be edited."""
        key = self.entry_targets.get(section)
        return None if key is None else next((f for f in self.editable_files() if self._key(f) == key), None)

    def new_entry_file(self, section: str, *, picked: bool = True) -> TomlFile:
        """The file a new entry of ``section`` is written to: the one picked for it,
        else the unlocked include that already has the section (the last applied of
        several), else the main file. ``picked=False``: as if none was picked."""
        chosen = self.chosen_entry_file(section) if picked else None
        if chosen is not None:
            return chosen
        value = self.effective((section,))
        lists = isinstance(value, list) and _tables_only(value)
        alive = {f.real_path for f, _i in self.collected((section,))} if lists else set()
        for f in reversed(self.editable_files()):
            if f is not self.main and f.has((section,)) and (not lists or f.real_path in alive):
                return f
        return self.main

    def write_file(self, path: Path_) -> TomlFile:
        """The file an edit of ``path`` is written to.

        A value that is set is edited where Umbriel takes it from, when that file
        can be edited; otherwise the main file gets it (and the row shows it as
        locked until then). A new value goes to the file of the entry it belongs
        to (``[output.DP-1]``, a bind, a preset), else to ``new_entry_file``.
        Entries of rule lists belong to their file and are not looked up here."""
        winner = self.winner(path)
        if winner is not None:
            return winner if self.editable(winner) else self.main
        for i in range(len(path) - 1, 1, -1):
            winner = self.winner(path[:i])
            if winner is not None and self.editable(winner):
                return winner
        return self.new_entry_file(path[0])

    def shadowing(self, tf: TomlFile, path: Path_) -> TomlFile | None:
        """A file applied after ``tf`` that sets ``path``: what ``tf`` writes there would have no effect."""
        if tf not in self._order:
            return None
        later = [f for f in self._order[self._order.index(tf) + 1:] if f.has(path)]
        return later[-1] if later else None

    # ----------------------------------------------------------------- undo

    def checkpoint(self, *files: TomlFile) -> None:
        """One undo step for ``files`` (the main file when none is given)."""
        step = tuple((tf.real_path, tf.as_string()) for tf in files or (self.main,))
        if not self.undo_stack or self.undo_stack[-1] != step:
            self.undo_stack.append(step)
            del self.undo_stack[:-200]
        self.redo_stack.clear()

    def _restore(self, src: list, dst: list) -> bool:
        while src:
            step = src.pop()
            # the main file first: it decides which of the other files are part of the configuration
            main_first = sorted(step, key=lambda item: item[0] != self.main.real_path)
            current = []
            for real, _text in main_first:
                tf = self.file_for(real)
                current.append((real, None if tf is None else tf.as_string()))
            if all(now is None or now == text for (_r, now), (_r2, text) in zip(current, main_first, strict=True)):
                continue
            try:
                # parse before touching the other stack: a step that cannot be
                # restored (text of a file that was broken on disk) is dropped
                for _real, text in main_first:
                    tomlkit.parse(text)
            except Exception:  # tomlkit raises its own exception hierarchy
                continue
            for real, text in main_first:
                tf = self.file_for(real)
                if tf is not None and tf.as_string() != text:
                    tf.set_text(text)
                    if tf is self.main:
                        self.resolve_includes()
            # a file that only comes back with this step was empty before it
            dst.append(tuple((real, "" if now is None else now) for real, now in current))
            return True
        return False

    def undo(self) -> bool:
        return self._restore(self.undo_stack, self.redo_stack)

    def redo(self) -> bool:
        return self._restore(self.redo_stack, self.undo_stack)

    # ----------------------------------------------------------------- disk

    def reload(self) -> None:
        self.detached.clear()
        for f in self.files:
            f.reload()
        self.resolve_includes()
        self.pending_raw.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()

    def changed_files(self) -> list[TomlFile]:
        """Files whose content on disk differs from what was loaded."""
        out = []
        for f in self.files:
            try:
                on_disk = read_text(f.path)
            except FileNotFoundError:
                on_disk = None
            except OSError:
                continue
            except ValueError:  # not UTF-8 (any more)
                if not f.unreadable:
                    out.append(f)
                continue
            if on_disk != (f.text if f.exists else None):
                out.append(f)
        return out

    def changed_on_disk(self) -> bool:
        return bool(self.changed_files())

    def _written(self, dirty: list[TomlFile], raw: dict[Path, str]) -> set[Path]:
        """Real paths of the loaded files that save() would write."""
        return {f.real_path for f in dirty} | set(raw)

    def conflicts(self, dirty: list[TomlFile] | None = None, raw: dict[Path, str] | None = None) -> list[TomlFile]:
        """Files changed on disk that saving would overwrite.

        Included files that are not written (a colour file another tool rewrites,
        say) are no conflict: validation reads them from disk anyway."""
        dirty = self.dirty_files() if dirty is None else dirty
        raw = self.dirty_raw() if raw is None else raw
        written = self._written(dirty, raw)
        return [f for f in self.changed_files() if f.real_path in written]

    def refresh_from_disk(self) -> None:
        """Re-read the files changed on disk that have no unsaved edits."""
        if not self.main.dirty and self.main.real_path not in self.dirty_raw():
            if self.main in self.changed_files():
                self.main.reload()
                self._forget_steps(self.main)
        self.resolve_includes()  # rebuilds every include without unsaved edits from disk

    def check(self, overrides: dict[Path, str] | None = None) -> umbriel.Validation:
        """Validate the configuration with pending changes applied.

        The config directory is copied to a scratch directory so relative
        includes resolve exactly as they will after saving. Paths in the
        result are the real ones, not those of the scratch copy.

        With ``overrides`` given, no TOML document is read – only the file
        paths of the list of files taken once at the start – so it may run in
        a thread while the main loop edits (LiveCheck).
        """
        if overrides is None:
            overrides = {f.real_path: f.as_string() for f in self.dirty_files()}
            overrides.update(self.dirty_raw())  # shader sources waiting to be written
        files = tuple(self.files)
        src = self.dir
        try:
            with tempfile.TemporaryDirectory(prefix="umbrielmod-") as tmp:
                tmp = os.path.realpath(tmp)  # Umbriel reports resolved paths
                root = Path(tmp) / "umbriel"
                main, outside = self._write_copy(root, Path(tmp) / "outside", overrides, files)
                result = umbriel.check(str(main))
                for real, scratch in outside.items():
                    result.replace_path(str(scratch), str(real))
                result.replace_path(str(root), str(src))
                return result
        except CopyTooLarge as exc:  # not validated; saving asks, as for warnings
            message = _("Not validated: {reason}").format(reason=exc)
            return umbriel.Validation([umbriel.Diagnostic("warning", message)], message)
        except OSError as exc:
            return umbriel.Validation([umbriel.Diagnostic("error", str(exc))], str(exc))

    def _write_copy(self, root: Path, outside_dir: Path, overrides: dict[Path, str],
                    files: tuple[TomlFile, ...], exclude: tuple[Path, ...] = ()) -> tuple[Path, dict[Path, Path]]:
        """Copy the config directory to ``root`` (which must not exist yet) with
        the texts of ``overrides`` written over it; the files of the
        configuration outside the config directory go to ``outside_dir/<n>/``
        (with their text from ``overrides`` or from disk). Includes are pinned
        so the copy reads only itself. Returns the copy of the main file and
        {real path outside: its copy}."""
        src = self.dir
        _copy_config_dir(src, root, exclude)
        # every file outside the config dir is copied too (as on disk unless given), so the
        # includes between them point into the copy and an edit of a nested one is seen
        overrides = dict(overrides)
        for f in files:
            if f.real_path not in overrides and self._in_config_dir(f.real_path, files) is None:
                try:
                    overrides[f.real_path] = read_text(f.real_path)
                except (OSError, ValueError):
                    continue  # a missing optional include stays missing
        outside: dict[Path, Path] = {}  # files outside the config dir -> their copy
        for real in overrides:
            resolved = Path(os.path.realpath(real))
            # a shader file outside is not listed: the config refers to it by its own path
            if self._in_config_dir(Path(real), files) is None and any(f.real_path == resolved for f in files):
                outside[resolved] = outside_dir / str(len(outside)) / Path(real).name
        for real, text in overrides.items():
            rel = self._in_config_dir(Path(real), files)
            if rel is None:
                target = outside.get(Path(os.path.realpath(real)))
                if target is None:
                    continue
                # its includes: into the copy of the config dir, or the copy of another file outside
                text = _absolute_includes(text, self._linked_dir(Path(real), files), src, root, outside)
            else:
                target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        self._pin_outside_includes(src, root, outside, files)
        return root / self._in_config_dir(self.main.real_path, files), outside

    def copy_to(self, root: Path, exclude: tuple[Path, ...] = ()) -> Path:
        """A complete, writable copy of the configuration as saved on disk in
        ``root`` (which must not exist yet): the config directory, plus every
        included file from outside it in ``root/outside/<n>/``, with the
        includes pointing into the copy. Read-only sources (a link into
        ``/etc/xdg`` or the Nix store) become regular, writable files.
        Without a configuration of one's own the copy starts from the default
        Umbriel would use. Unsaved edits are not part of it (use a freshly
        loaded Config). ``exclude``: directories never to copy (see
        ``_copy_config_dir``, which raises CopyTooLarge). Returns the copy of
        the main file."""
        files = tuple(self.files)
        main, _outside = self._write_copy(root, root / "outside", {}, files, exclude)
        if not main.exists():
            main.parent.mkdir(parents=True, exist_ok=True)
            main.write_text(self.main.text, encoding="utf-8")  # the packaged default, or empty
        for directory, _dirs, names in os.walk(root):
            for name in names:  # copies of read-only files must be editable
                path = os.path.join(directory, name)
                if not os.path.islink(path):
                    os.chmod(path, (os.stat(path).st_mode & 0o777) | 0o600)
        return main

    def validate(self, overrides: dict[Path, str] | None = None) -> tuple[bool, str]:
        """(ok, message) of `check`: warnings alone do not make it fail."""
        result = self.check(overrides)
        return result.ok, result.message(str(self.dir))

    def _in_config_dir(self, real: Path, files: tuple[TomlFile, ...]) -> Path | None:
        """Path of a file relative to the config dir, also when it is linked in."""
        path = next((f.abs_path for f in files if f.real_path == real), real)
        return _below(path, self.dir)

    def _linked_dir(self, real: Path, files: tuple[TomlFile, ...]) -> Path:
        """Directory a file's relative includes are resolved from."""
        path = next((f.abs_path for f in files if f.real_path == Path(os.path.realpath(real))), real)
        return path.parent

    def _pin_outside_includes(self, src: Path, root: Path, outside: dict[Path, Path],
                              files: tuple[TomlFile, ...]) -> None:
        """Make the includes of the scratch copy point where they will point
        after saving: relative ones leaving the config dir (``../noctalia/x.toml``)
        become absolute, absolute or ``~`` ones into the config dir point at
        the scratch copy (which holds the edits), and edited files outside
        (``outside``) at their scratch copy."""
        for f in files:
            rel = self._in_config_dir(f.real_path, files)
            if rel is None:
                continue
            target = root / rel
            try:
                doc = tomlkit.parse(read_text(target))
            except Exception:  # unreadable or invalid
                continue
            changed = False
            for table in _include_tables(doc):
                entries = table.get("files")
                if not isinstance(entries, list):
                    continue
                pinned = []
                for entry in entries:
                    p = Path(os.path.expanduser(str(entry)))
                    real = p if p.is_absolute() else Path(os.path.normpath(f.abs_path.parent / p))
                    copy = outside.get(Path(os.path.realpath(real)))
                    inside = _below(real, src)
                    if copy is not None:
                        p, changed = copy, True
                    elif p.is_absolute() and inside is not None:
                        p, changed = root / inside, True
                    elif not p.is_absolute() and inside is None:
                        p, changed = real, True
                    pinned.append(str(p))
                if changed:
                    table["files"] = pinned
            # shaders and colour profiles: a relative path within the config dir works in the copy, too
            changed |= _pin_named_files(doc, f.abs_path.parent, lambda p: p if _below(p, src) is None else None)
            if changed:
                target.write_text(doc.as_string(), encoding="utf-8")

    # ----------------------------------------------------------------- saving

    def unwritable(self, files: list[TomlFile] | None = None, raw: dict[Path, str] | None = None) -> list[Path]:
        files = self.dirty_files() if files is None else files
        raw = self.dirty_raw() if raw is None else raw
        return [p for p in (*raw, *(f.real_path for f in files)) if not _writable(p)]

    def can_make_own_copy(self, tf: TomlFile) -> bool:
        """``tf`` is a link to a file that cannot be written (``/etc/xdg/…``,
        the Nix store) from a directory that can: the link can become a
        regular file of its own."""
        link = tf.abs_path
        return os.path.islink(link) and not _writable(tf.real_path) and _writable(link)

    def make_own_copy(self, tf: TomlFile) -> Path:
        """Replace the link ``tf`` by a regular, writable file with the
        content of its target, atomically. The target itself is never
        written; a backup is made first. Returns the former target."""
        link, target = tf.abs_path, tf.real_path
        backup_file(link)  # the target's content, under the link's name
        try:
            data = target.read_bytes()
            mode = (os.stat(target).st_mode & 0o777) | 0o600
        except FileNotFoundError:
            data, mode = tf.text.encode("utf-8"), 0o644
        fd, tmp = tempfile.mkstemp(prefix=f".{link.name}.", suffix=".umbrielmod", dir=link.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, link)  # replaces the link itself, not what it points to
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        new_real = tf.real_path
        for stack in (self.undo_stack, self.redo_stack):
            stack[:] = [tuple((new_real if r == target else r, text) for r, text in step) for step in stack]
        return target

    def save(self, *, accept_warnings: bool = False, overwrite_external: bool | dict[Path, bytes | None] = False,
             review: bool = False) -> SaveResult:
        """Validate and write every changed file.

        Refuses (``reason``) when files changed on disk since they were loaded
        ("conflict", unless ``overwrite_external``: True, or the ``on_disk`` of
        such a result to overwrite only what it held then), when Umbriel reports errors
        ("invalid") or only warnings ("warnings", unless ``accept_warnings``),
        and when files cannot be written ("blocked"). With ``review`` it
        stops when everything else would let it write ("review"), so the
        changes can be shown first; saving again without it writes them."""
        dirty = self.dirty_files()
        raw = self.dirty_raw()
        if not dirty and not raw:
            return SaveResult(True, "No changes")
        if overwrite_external is not True:
            changed = self.conflicts(dirty, raw)
            on_disk = {f.real_path: _bytes_of(f.real_path) for f in changed}
            if overwrite_external and all(overwrite_external.get(real, b"") == now for real, now in on_disk.items()):
                changed = []  # the user has seen exactly this and wants it overwritten
            if changed:
                return SaveResult(False, _("Changed outside UmbrielMod since it was loaded:\n{files}").format(
                    files="\n".join(str(f.path) for f in changed)), "conflict", changed=changed, on_disk=on_disk)
        validation = self.check()
        message = validation.message(str(self.dir))
        if not validation.ok:
            return SaveResult(False, message, "invalid", validation)
        if validation.warnings and not accept_warnings:
            return SaveResult(False, message, "warnings", validation)
        blocked = self.unwritable(dirty, raw)
        if blocked:
            own = [f for f in dirty if f.real_path in blocked and self.can_make_own_copy(f)]
            return SaveResult(False, _("These files cannot be written (read-only or managed by another tool?):\n{files}").format(
                files="\n".join(map(str, blocked))), "blocked", validation, blocked=blocked, own_copy=own)
        if review:
            return SaveResult(False, message, "review", validation)
        stamp = backup_stamp()
        try:
            for path, text in raw.items():
                write_with_backup(path, text, stamp)
                self.pending_raw.pop(path, None)
            # includes before the files that include them: a new one exists before it is read
            for f in [f for f in self._order if f in dirty]:
                text = f.as_string()
                write_with_backup(f.real_path, text, stamp)
                f.text = text
                f.exists, f.unreadable = True, False
            if raw and not dirty and self.main.exists:
                # Shaders are compiled when the config loads. Opening the main file for
                # writing and closing it makes Umbriel's config watcher load it again;
                # nothing is written, so there is nothing to lose. When it is read-only (a
                # link to the Nix store, say), a new time stamp of the file or link does it.
                try:
                    os.close(os.open(self.main.real_path, os.O_WRONLY | os.O_APPEND | os.O_CLOEXEC))
                except OSError:
                    os.utime(self.main.abs_path, follow_symlinks=False)
        except OSError as exc:
            return SaveResult(False, str(exc), "error", validation)
        self.pending_raw.clear()
        self.resolve_includes()
        return SaveResult(True, message, validation=validation)


class SaveResult(tuple):
    """``(ok, message)`` of Config.save, plus why it refused: ``reason`` is
    "" (saved), "conflict", "invalid", "warnings", "blocked", "review" or "error"."""

    def __new__(cls, ok: bool, message: str, reason: str = "", validation: umbriel.Validation | None = None, *,
                changed: list[TomlFile] = (), on_disk: dict[Path, bytes | None] | None = None, blocked: list[Path] = (), own_copy: list[TomlFile] = ()):
        self = super().__new__(cls, (ok, message))
        self.reason = reason
        self.validation = validation
        self.changed = list(changed)  # files changed on disk ("conflict")
        self.on_disk = on_disk or {}  # and what they held then, by real path
        self.blocked = list(blocked)  # files that cannot be written ("blocked")
        self.own_copy = list(own_copy)  # of those: links that can become files of their own
        return self

    @property
    def ok(self) -> bool:
        return self[0]

    @property
    def message(self) -> str:
        return self[1]


def _bytes_of(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _below(path: Path, base: Path) -> Path | None:
    """``path`` relative to ``base`` (or to where ``base`` links to); None outside."""
    for b in (base, Path(os.path.realpath(base))):
        if path.is_relative_to(b):
            return path.relative_to(b)
    return None


def _include_tables(doc) -> list:
    """``[include]`` and ``[include.optional]`` when they are tables (a
    config being edited may have anything there)."""
    inc = doc.get("include")
    if not isinstance(inc, dict):
        return []
    opt = inc.get("optional")
    return [inc] + ([opt] if isinstance(opt, dict) else [])


def _pin_named_files(doc, base: Path, pinned: Callable[[Path], Path | None]) -> bool:
    """Rewrite the shaders and colour profiles named in ``doc``, which Umbriel resolves against the
    file naming them (``base`` is its directory). ``pinned`` gets the absolute path and returns
    what to write, None to keep it. Returns whether anything changed."""
    effects = doc.get("effects")
    tables = [(effects.get("preset") if isinstance(effects, dict) else None, "shader"),
              (doc.get("output"), "color_profile")]
    changed = False
    for entries, key in tables:
        for entry in entries.values() if isinstance(entries, dict) else ():
            value = entry.get(key) if isinstance(entry, dict) else None
            if not isinstance(value, str) or not value or value.startswith("$"):
                continue
            path = Path(os.path.normpath(base / os.path.expanduser(value)))
            if key == "color_profile" and not path.is_file():
                continue  # a keyword such as "edid"
            new = pinned(path)
            if new is not None and str(new) != value:
                entry[key] = str(new)
                changed = True
    return changed


def _absolute_includes(text: str, base: Path, src: Path | None = None, root: Path | None = None,
                       outside: dict[Path, Path] | None = None) -> str:
    """``text`` with its relative includes, shaders and colour profiles made absolute against ``base``
    (for a copy that is validated somewhere else); includes into the config
    dir ``src`` point at its scratch copy ``root``, includes of files in
    ``outside`` (real path -> copy) at their copy."""
    try:
        doc = tomlkit.parse(text)
    except Exception:
        return text  # the validator reports the syntax error

    def pinned(p: Path) -> Path:
        p = p if p.is_absolute() else Path(os.path.normpath(base / p))
        copy = (outside or {}).get(Path(os.path.realpath(p)))
        if copy is not None:
            return copy
        inside = _below(p, src) if src is not None and root is not None else None
        return p if inside is None else root / inside

    for table in _include_tables(doc):
        entries = table.get("files")
        if isinstance(entries, list):
            table["files"] = [str(pinned(Path(os.path.expanduser(str(e))))) for e in entries]
    _pin_named_files(doc, base, pinned)
    return doc.as_string()


# A copy of the config directory (validation, Umbriel Test Drive) stops here:
# a configuration is a few files, so more means the directory holds other
# things too (`umbrielmod -c ~/config.toml` copies the home directory).
COPY_MAX_FILES = 5000
COPY_MAX_BYTES = 100 * 1024 * 1024

# never part of a configuration: version control, caches, state, out-links of
# `nix build` (whole store paths), backups, pictures, UmbrielMod's own files
_COPY_SKIP_NAMES = frozenset({".git", ".hg", ".svn", ".jj", ".direnv", "__pycache__", "node_modules",
                              ".cache", "cache", "state", ".umbrielmod-preview.toml"})
_COPY_SKIP_PATTERNS = ("*.bak", "*.png", "*.gif", "*.jpg")
_NIX_STORE = "/nix/store/"


class CopyTooLarge(OSError):
    """The config directory holds more than a configuration (COPY_MAX_FILES, COPY_MAX_BYTES)."""

    def __init__(self, src: Path, where: str):
        super().__init__(_("{dir} holds more than a configuration: over {files} files or {mb} MB, for example in "
                           "{where}. Keep the configuration in a directory of its own.").format(
            dir=src, files=COPY_MAX_FILES, mb=COPY_MAX_BYTES // (1024 * 1024), where=where))
        self.src, self.where = src, where


def _copy_config_dir(src: Path, root: Path, exclude: tuple[Path, ...] = ()) -> None:
    """Copy the config directory to ``root`` (which must not exist yet).

    Copies the whole directory, not only the files the configuration names:
    Umbriel refers to files by paths in many places (includes, shaders,
    scripts run by keybinds or autostart), so an unknown directory next to
    ``config.toml`` may well be part of it. Left out is only what never is:
    ``_COPY_SKIP_NAMES`` and ``_COPY_SKIP_PATTERNS``, sockets and dangling
    links; ``root`` itself, the builds of the Test Drive and ``exclude``, also
    when reached through a link, so a copy never copies itself; the XDG data,
    state and cache directories when they lie in the config directory itself
    (not when a link points into them: a shader directory may well be linked
    in from ``~/.local/share``); and any directory holding one of them. Links
    to directories are followed, except back to a directory being copied and
    out-links of ``nix build`` (``result``, ``result-*``) into the Nix store.

    Raises CopyTooLarge beyond COPY_MAX_FILES or COPY_MAX_BYTES, leaving the
    partial copy for the caller to remove; unreadable files are skipped (the
    validator reports what is really needed)."""
    if not src.is_dir():
        root.mkdir(parents=True)
        return
    from .testdrive import builds_dir  # no GTK, no config: a light import

    src_real = os.path.realpath(src)
    always = [os.path.realpath(path) for path in (root, builds_dir(), *exclude)]  # also through links
    unlinked = []  # only where reached without a link
    for path in (paths.data_home(), paths.state_home(), paths.cache_home()):
        real = os.path.realpath(path)
        if not (src_real == real or src_real.startswith(real + os.sep)):  # not where the config itself lies
            unlinked.append(real)
    by_pattern = shutil.ignore_patterns(*_COPY_SKIP_PATTERNS)
    count = {"files": 0, "bytes": 0}

    def related(real: str, avoid: list[str]) -> bool:
        return any(real == a or real.startswith(a + os.sep) or a.startswith(real + os.sep) for a in avoid)

    def copy_dir(directory: str, target: str, chain: tuple[str, ...], linked: bool) -> None:
        os.makedirs(target, mode=0o700, exist_ok=True)
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            return
        skipped = set(by_pattern(directory, names)) | (_COPY_SKIP_NAMES & set(names))
        for name in names:
            path = os.path.join(directory, name)
            real = os.path.realpath(path)
            is_link = os.path.islink(path)
            if name in skipped or related(real, always) or (not (linked or is_link) and related(real, unlinked)):
                continue
            if is_link and real.startswith(_NIX_STORE) and (name == "result" or name.startswith("result-")):
                continue
            if os.path.isdir(path):
                if real in chain or any(c.startswith(real + os.sep) for c in chain):
                    continue  # a link back to a directory being copied
                copy_dir(path, os.path.join(target, name), (*chain, real), linked or is_link)
            elif os.path.isfile(path):
                try:
                    size = os.stat(path).st_size
                except OSError:
                    continue
                count["files"] += 1
                count["bytes"] += size
                if count["files"] > COPY_MAX_FILES or count["bytes"] > COPY_MAX_BYTES:
                    raise CopyTooLarge(src, directory)
                try:
                    shutil.copyfile(path, os.path.join(target, name))
                except OSError:
                    pass

    copy_dir(str(src), str(root), (src_real,), False)
    for directory, _dirs, _files in os.walk(root):
        os.chmod(directory, 0o700)  # the source may be read-only (e.g. the Nix store)


def _writable(path: Path) -> bool:
    """Files are replaced atomically, so what counts is the directory."""
    parent = Path(path).parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    return os.access(parent, os.W_OK | os.X_OK)


def _encoded(text: str, old: bytes | None) -> bytes:
    """``text`` with the byte order mark and the line ends of the file it replaces
    (``\\r\\n`` only when every line of it ends so)."""
    data = text.encode("utf-8")
    if old is None:
        return data
    if b"\n" in old and old.count(b"\n") == old.count(b"\r\n"):
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return _BOM + data if old.startswith(_BOM) and not data.startswith(_BOM) else data


def _new_temp(path: Path) -> tuple[int, str]:
    """An empty file next to ``path``, with the permissions any new file gets (mkstemp: 0600)."""
    while True:
        tmp = f"{path.parent}/.{path.name}.{secrets.token_hex(4)}.umbrielmod"
        try:
            return os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o666), tmp
        except FileExistsError:
            continue


def _temp_with(path: Path, text: str) -> tuple[str, bytes]:
    """A temporary file next to ``path`` that can replace it, holding ``text``; its name and bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _encoded(text, _bytes_of(path))
    if path.exists():
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".umbrielmod", dir=path.parent)
    else:
        fd, tmp = _new_temp(path)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
    except BaseException:
        os.unlink(tmp)
        raise
    return tmp, data


def atomic_write(path: Path, text: str) -> None:
    path = Path(os.path.realpath(path))
    tmp, _data = _temp_with(path, text)
    try:
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


_AT_FDCWD = -100
_RENAME_NOREPLACE, _RENAME_EXCHANGE = 1, 2  # linux/fs.h


def _renameat2(old: str | Path, new: str | Path, flags: int) -> None:
    """renameat2(2), which Python does not offer: only with it a file can be replaced
    without losing what another program saved there a moment before."""
    call = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if call is None:  # an old C library
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), str(old))
    if call(_AT_FDCWD, os.fsencode(old), _AT_FDCWD, os.fsencode(new), ctypes.c_uint(flags)) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(old), None, str(new))


def _put_in_place(tmp: str, path: Path) -> bool:
    """Move ``tmp`` to ``path``. True when a file stood there: ``tmp`` holds that one now."""
    flags = _RENAME_EXCHANGE
    while True:
        try:
            _renameat2(tmp, path, flags)
            return flags == _RENAME_EXCHANGE
        except FileNotFoundError:
            if flags == _RENAME_NOREPLACE:
                raise  # not ``path`` is missing, but ``tmp`` or the directory
            flags = _RENAME_NOREPLACE
        except FileExistsError:
            flags = _RENAME_EXCHANGE  # it appeared just now
        except OSError as exc:
            if exc.errno not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
                raise
            os.replace(tmp, path)  # the file system (or C library) cannot: as good as it gets
            return False


def _drop_displaced(tmp: str, path: Path, known: bytes | None, stamp: str, ours: bytes | None) -> None:
    """Delete ``tmp``, which stood at ``path`` until now, after a backup unless it holds
    ``known``. When that backup fails it goes back to ``path``; ``ours`` comes out again."""
    try:
        if Path(tmp).read_bytes() != known:
            backup_file(path, stamp, source=Path(tmp))
    except OSError as exc:
        if _put_in_place(tmp, path) and _bytes_of(Path(tmp)) != ours:
            raise OSError(exc.errno, exc.strerror or str(exc), tmp) from exc  # yet another text: left there
        Path(tmp).unlink(missing_ok=True)
        raise
    os.unlink(tmp)


def write_with_backup(path: Path, text: str, stamp: str, own: bytes | None = None) -> bytes:
    """Replace ``path`` by ``text`` and back up what stood there, also what another program
    saves at the last moment; ``own`` is content that needs no backup. Returns the bytes written."""
    path = Path(os.path.realpath(path))
    known = _bytes_of(path)
    if known is None or known != own:
        saved = backup_file(path, stamp)
        known = saved.read_bytes() if saved else None
    tmp, data = _temp_with(path, text)
    try:
        displaced = _put_in_place(tmp, path)
    except OSError:
        os.unlink(tmp)
        raise
    if displaced:
        _drop_displaced(tmp, path, known, stamp, data)
    return data


def remove_with_backup(path: Path, own: bytes, stamp: str) -> None:
    """Delete ``path``; anything but ``own`` is backed up."""
    tmp = f"{path.parent}/.{path.name}.{secrets.token_hex(4)}.umbrielmod"
    try:
        os.rename(path, tmp)
    except FileNotFoundError:
        return
    _drop_displaced(tmp, path, own, stamp, None)


_STAMP = "%Y%m%d-%H%M%S-%f"  # microseconds: two saves within a second keep both backups
_OLD_STAMP = "%Y%m%d-%H%M%S"


def backup_stamp() -> str:
    return _dt.datetime.now().strftime(_STAMP)


def _parse_stamp(stamp: str) -> tuple[_dt.datetime, int] | None:
    """(time, counter) of a backup name's stamp (``<time>[.<counter>]``)."""
    when, _sep, counter = stamp.partition(".")
    for fmt in (_STAMP, _OLD_STAMP):
        try:
            return _dt.datetime.strptime(when, fmt), int(counter or 0)
        except ValueError:
            continue
    return None


def backup_file(path: Path, stamp: str | None = None, keep: int = 50, source: Path | None = None) -> Path | None:
    """Store a backup of ``path`` (its content is in ``source`` by now, if given) and delete all
    but the newest ``keep``, never one with the same ``stamp``: it belongs to this save, however
    old it looks next to backups made before the clock was set back."""
    path = Path(path)
    source = source or path
    if not source.exists():
        return None
    stamp = stamp or backup_stamp()
    name = _backup_name(path)
    dest = backup_dir() / f"{stamp}__{name}"
    n = 0
    while dest.exists():  # never overwrite an earlier backup
        n += 1
        dest = backup_dir() / f"{stamp}.{n}__{name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)
    now = _parse_stamp(stamp)
    backups = sorted(((key, f) for f in backup_dir().iterdir()
                      if f.name.partition("__")[2] == name and (key := _parse_stamp(f.name.partition("__")[0]))),
                     key=lambda item: item[0])
    for key, old in backups[:-keep]:
        if now is None or key[0] != now[0]:
            old.unlink(missing_ok=True)
    return dest


def _backup_name(path: Path) -> str:
    """Path relative to the config dir (absolute outside it) as one file name."""
    try:
        rel = str(path.relative_to(config_dir().resolve()))
    except ValueError:
        rel = str(path)
    return quote(rel, safe="").replace("__", "%5F%5F")


def _backup_original(name: str) -> Path:
    # names without "%" come from before paths were quoted
    rel = unquote(name) if "%" in name else name.replace("__", os.sep)
    return config_dir() / rel


def list_backups() -> list[tuple[_dt.datetime, Path, Path]]:
    """(timestamp, backup file, original path) — newest first."""
    out = []
    if not backup_dir().exists():
        return out
    for f in backup_dir().iterdir():
        stamp, sep, name = f.name.partition("__")
        key = _parse_stamp(stamp) if sep else None
        if key is None:
            continue
        out.append((key, f, _backup_original(name)))
    return [(key[0], f, orig) for key, f, orig in sorted(out, key=lambda item: item[0], reverse=True)]
