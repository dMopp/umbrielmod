"""Finding options: the global search and the "Changed only" filter. No GTK in this module.

The search runs over every schema option (its dotted key, the title its row
shows, its section and its description, translated and as Umbriel's docs word
it), the pages themselves and what the special pages list (keybinds, window and
layer rules). Results are ranked: exact key, then key prefix, then title, then
description.

The filter decides which options differ from Umbriel's default: set in the main
file or an include, changed and not saved yet, or overridden at runtime.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import tomlkit

from .config import Config, TomlFile, plain
from .runtime_overrides import override_for

_MISSING = object()

# rank of a match, best first
EXACT, PREFIX, TITLE, DESCRIPTION = range(4)


def fold(text: str) -> str:
    """Lower case without accents, so "ubersicht" finds "Übersicht"."""
    decomposed = unicodedata.normalize("NFKD", str(text).casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def words(query: str) -> list[str]:
    return fold(query).split()


def matches(query: str, haystack: str) -> bool:
    """Every word of ``query`` occurs in ``haystack`` (empty queries match everything)."""
    text = fold(haystack)
    return all(w in text for w in words(query))


@dataclass(frozen=True)
class Entry:
    """Something the search can find and go to."""

    kind: str  # "option", "collection", "page", "keybind", "rule"
    key: str  # what people type in config files: "layout.gap", "Mod+Q", "window_rule"
    title: str  # as the row shows it
    page: str  # page id
    page_title: str
    section: str = ""  # the group on the page, translated
    description: str = ""  # translated
    original: str = ""  # Umbriel's description, untranslated
    path: tuple = ()  # config path of the row to go to; () for none
    file: str = ""  # real path of the file the row edits, when that matters (rule entries)
    group: str = ""  # schema path of the list or map to go to when there is no row of its own
    extra: str = ""  # further text to match (an action, a rule's match)
    _folded: dict = field(default_factory=dict, compare=False, repr=False)

    def folded(self, name: str) -> str:
        if name not in self._folded:
            self._folded[name] = fold(getattr(self, name))
        return self._folded[name]

    @property
    def where(self) -> str:
        """"Page › Section" for the result list (the section only when it says more than the page)."""
        return " › ".join(p for p in (self.page_title, self.section if self.section != self.page_title else "") if p)


def _key_forms(key: str) -> list[str]:
    """The key as written in the schema and as people type it: ``window_rule[].opacity``
    is also ``window_rule.opacity``, ``output.<name>.scale`` also ``output.scale``."""
    plain_key = key.replace("[]", "").replace(".<name>", "")
    return [key] if plain_key == key else [key, plain_key]


def score(entry: Entry, query: str) -> tuple[int, int] | None:
    """(rank, finer order within it) of a match, lower is better; None when it does not match.

    Within PREFIX the whole key starting with the query comes first, then a
    key segment equal to it (``touchpad`` in ``input.touchpad.tap``), then a
    segment starting with it; within TITLE a title starting with the query."""
    q = " ".join(words(query))
    if not q:
        return None
    keys = [fold(k) for k in _key_forms(entry.key)]
    qk = q.replace(" ", "_")  # "tab bar" is the key tab_bar
    if qk in keys:
        return EXACT, 0
    if any(k.startswith(qk) for k in keys):
        return PREFIX, 0
    segments = [seg for k in keys for seg in k.replace("[]", "").split(".")]
    if qk in segments:
        return PREFIX, 1
    if any(seg.startswith(qk) for seg in segments):
        return PREFIX, 2
    terms = q.split()
    title = entry.folded("title")
    if all(t in title for t in terms):
        return TITLE, 0 if title.startswith(q) else 1
    text = " ".join([*keys, title, entry.folded("section"), entry.folded("page_title"), entry.folded("description"),
                     entry.folded("original"), entry.folded("extra"), entry.folded("group")])
    if all(t in text for t in terms):
        return DESCRIPTION, 0
    return None


def rank(entry: Entry, query: str) -> int | None:
    """How well ``entry`` matches ``query`` (EXACT best), None when it does not."""
    found = score(entry, query)
    return None if found is None else found[0]


KIND_ORDER = {"option": 0, "collection": 1, "page": 2, "keybind": 3, "rule": 4}


def search(entries: Iterable[Entry], query: str, limit: int = 60) -> list[Entry]:
    """The entries that match, best first. An empty query finds nothing."""
    found = []
    for e in entries:
        sc = score(e, query)
        if sc is not None:
            found.append((sc, KIND_ORDER.get(e.kind, 9), e.key.count("."), len(e.key), e.key.lower(), e))
    found.sort(key=lambda t: t[:5])
    return [t[-1] for t in found[:limit]]


# --------------------------------------------------------------------------- building the index


@dataclass
class PageInfo:
    """What the index needs to know about the window's pages (``window.PAGES``)."""

    page_for_section: Callable[[str], str]  # top-level section -> page id
    page_title: Callable[[str], str]  # page id -> translated title
    group_title: Callable[[str], str]  # schema path of a group -> translated title
    pages: list[str] = field(default_factory=list)  # page ids, for page entries


def group_of(schema_path: str) -> str:
    """The group a schema option is shown in: the collection it belongs to, else its parent table."""
    for marker in ("[]", ".<name>"):
        if marker in schema_path:
            return schema_path.split(marker, 1)[0]
    return schema_path.rsplit(".", 1)[0] if "." in schema_path else schema_path


def option_entries(schema, docs, info: PageInfo, humanize: Callable[[str], str]) -> list[Entry]:
    out = []
    for opt in schema.options.values():
        if opt.key == "<name>":
            continue  # the value of a map entry: found through the map
        section = opt.path.split(".", 1)[0].removesuffix("[]")
        page = info.page_for_section(section)
        group = group_of(opt.path)
        in_collection = "[]" in opt.path or "<name>" in opt.path
        original = docs.options.get(opt.path, {}).get("desc", "") if docs is not None else ""
        if opt.is_container:
            if opt.type not in ("map", "array_of_tables") or in_collection and \
                    ("<name>" in opt.path or "[]" in opt.path.removesuffix("[]")):
                continue  # a table, or a list inside an entry: found through its fields
            kind, path, group = "collection", (), opt.path.removesuffix("[]")
        else:
            kind = "option"
            path = () if in_collection else tuple(opt.path.split("."))
        title = info.group_title(opt.path.removesuffix("[]")) if kind == "collection" else humanize(opt.key)
        if kind == "collection" and title == info.page_title(page):
            continue  # the list is the whole page (window rules): the page's own entry finds it
        out.append(Entry(kind, opt.path, title, page, info.page_title(page),
                         section=info.group_title(group) if kind == "option" else "",
                         description=docs.describe(opt.path) if docs is not None else "",
                         original=original, path=path,
                         group=group if in_collection or kind == "collection" else ""))
    return out


def page_entries(info: PageInfo) -> list[Entry]:
    return [Entry("page", pid, info.page_title(pid), pid, info.page_title(pid)) for pid in info.pages]


def keybind_entries(cfg: Config, page_title: str, describe_action: Callable[[str], str]) -> list[Entry]:
    """The keybinds of every file (the special page lists them by action)."""
    out = []
    for f in cfg.files:
        binds = f.get(("keybinds",))
        for key, value in (binds if isinstance(binds, dict) else {}).items():
            action = str(value.get("action", "") if isinstance(value, dict) else value)
            desc = describe_action(action)
            out.append(Entry("keybind", key, desc or action, "keybinds", page_title, section=_file_note(cfg, f),
                             path=("keybinds", key), file=str(f.real_path), extra=action))
    return out


def rule_entries(cfg: Config, section: str, page: str, page_title: str,
                 summary: Callable[[str, dict], tuple[str, str]]) -> list[Entry]:
    """The entries of a rule list (window or layer rules), in the order Umbriel applies them."""
    out = []
    for f, i in cfg.collected((section,)):
        entry = f.get((section, i)) or {}
        title, sub = summary(section, entry)
        out.append(Entry("rule", section, title, page, page_title, section=_file_note(cfg, f),
                         path=(section, i), file=str(f.real_path), extra=section, description=sub))
    return out


def _file_note(cfg: Config, f: TomlFile) -> str:
    return "" if f is cfg.main else f.path.name


# --------------------------------------------------------------------------- "changed only"


class Changes:
    """Which options differ from Umbriel's default right now.

    Built once per refresh: it parses what each file held when it was loaded,
    to see unsaved changes, including a key reset and not saved yet."""

    def __init__(self, cfg: Config, overrides: dict | None = None):
        self.cfg = cfg
        self.overrides = overrides or {}
        self._files = list(cfg.files)
        self._dirty = [f for f in self._files if f.dirty]  # renders each file once, not per option
        self._saved: dict[TomlFile, object] = {}

    def _saved_value(self, f: TomlFile, path: tuple):
        if f not in self._saved:
            try:
                self._saved[f] = plain(tomlkit.parse(f.text)) if f.exists else {}
            except Exception:  # tomlkit raises its own exception hierarchy
                self._saved[f] = {}
        cur = self._saved[f]
        for seg in path:
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            elif isinstance(cur, list) and isinstance(seg, int) and 0 <= seg < len(cur):
                cur = cur[seg]
            else:
                return _MISSING
        return cur

    def why(self, path: Iterable) -> str | None:
        """"override", "unsaved" or "set", or None for an option at its default."""
        path = tuple(path)
        if override_for(self.overrides, path) is not None:
            return "override"
        for f in self._dirty:
            if self._saved_value(f, path) != f.get(path, _MISSING):
                return "unsaved"
        if any(f.has(path) for f in self._files):
            return "set"
        return None

    def changed(self, path: Iterable) -> bool:
        return self.why(path) is not None

    def count(self, paths: Iterable[tuple]) -> int:
        return sum(1 for p in paths if self.changed(p))


def page_paths(schema, sections: list[str]) -> list[tuple]:
    """The config paths a schema page counts for "Changed only": its plain options and its
    lists and maps as a whole."""
    out = []
    for section in sections:
        opt = schema.options.get(section)
        if opt is not None and opt.type in ("array_of_tables", "map"):
            out.append((section,))
            continue
        out += [tuple(o.path.split(".")) for o in schema.leaves(section)]
        out += [tuple(c.path.removesuffix("[]").split(".")) for c in schema.collections(section)]
    return out
