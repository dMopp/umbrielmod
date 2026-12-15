"""Move sections of the main file into files of their own ("Split into files"). No GTK.

The main file is cut into blocks at its table headers, so the moved text keeps its
comments and formatting byte for byte. Umbriel applies a file's includes before
the file itself; :func:`apply` only keeps a split after which the merged
configuration is exactly what it was.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import tomlkit

from .config import Config, TomlFile, merge_files, plain, toml_array
from .diffview import Changes, diff_file, label_for
from .i18n import _

# file name proposed for the sections of a sidebar page; others take the page's id
PAGE_FILES = {"outputs": "outputs", "window_rule": "rules", "layer_rule": "rules", "shaders": "effects",
              "global_shortcuts": "shortcuts", "animation": "animations"}
# pages whose proposed files are ticked from the start
PRESELECTED = frozenset({"outputs.toml", "keybinds.toml", "rules.toml", "appearance.toml"})


class SplitError(ValueError):
    pass


@dataclass
class Plan:
    main_text: str
    new_files: dict[str, str] = field(default_factory=dict)  # file name -> content
    changes: Changes = field(default_factory=Changes)


def default_file(section: str, pages: list[tuple[str, tuple[str, ...]]]) -> str:
    """The proposed file of ``section``; ``pages`` are (page id, sections it shows)."""
    page = next((pid for pid, sections in pages if section in sections), section)
    return f"{PAGE_FILES.get(page, page)}.toml"


def _headers(lines: list[str]) -> list[tuple[int, str]]:
    """(line index, top-level key) of each table header. A line starting with ``[`` is one
    when everything before it parses, so it is not inside a multi-line array or string."""
    out = []
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("["):
            continue
        try:
            tomllib.loads("".join(lines[:i]))
            table = tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            continue
        out.append((i, next(iter(table))))
    return out


def _blocks(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """``text`` as the lines before the first table header and one (top-level key, lines)
    per header. The comment lines directly above a header belong to it (not the file's
    first lines, which introduce the file)."""
    lines = [line + "\n" for line in text.split("\n")]
    lines[-1] = lines[-1][:-1]
    starts: list[tuple[int, str]] = []
    floor = 0
    for index, key in _headers(lines):
        start = index
        while start > floor and lines[start - 1].lstrip().startswith("#"):
            start -= 1
        if start == 0 and start < index:
            start = index
        try:
            tomllib.loads("".join(lines[:start]))
        except tomllib.TOMLDecodeError:  # "#" lines at the end of a multi-line string
            start = index
        starts.append((start, key))
        floor = index + 1
    first = starts[0][0] if starts else len(lines)
    blocks = [(key, lines[start:(starts[n + 1][0] if n + 1 < len(starts) else len(lines))])
              for n, (start, key) in enumerate(starts)]
    return lines[:first], blocks


def _join(blocks: list[list[str]]) -> str:
    """Blocks as one file: one blank line between them where they had none, one line break at the end."""
    parts = ["".join(block).rstrip() for block in blocks]
    return "\n\n".join(p.lstrip("\n") for p in parts if p) + "\n"


def sections(cfg: Config) -> dict[str, str | None]:
    """The top-level sections of the main file in its order: None when the section can be
    moved, else why it stays."""
    if cfg.main.error is not None:
        return {}
    text = cfg.main.as_string()
    preamble, _blocks_ = _blocks(text)
    root = tomllib.loads("".join(preamble))
    out: dict[str, str | None] = {}
    for key in tomllib.loads(text):
        if key == "include":
            continue
        holder = next((f for f in cfg.includes() if f.has((key,))), None)
        if holder is not None:
            out[key] = _("Already in {file}").format(file=holder.path.name)
        elif key in root:
            out[key] = _("Written before the first [table] header")
        else:
            out[key] = None
    return out


def _check_name(cfg: Config, name: str) -> Path:
    if not name.endswith(".toml") or name.startswith(".") or name != os.path.basename(name):
        raise SplitError(_("{name} is not a file name ending in .toml").format(name=name or "–"))
    path = cfg.dir / name
    if os.path.lexists(path) or cfg.file_for(path) is not None:
        raise SplitError(_("{name} already exists").format(name=name))
    return path


def _with_includes(text: str, names: list[str]) -> str:
    """``text`` with ``names`` added at the end of ``include.files``."""
    doc = tomlkit.parse(text)
    include = doc.get("include")
    if include is None:
        entries = toml_array(names).as_string()
        return f"{text.rstrip()}\n\n[include]\nfiles = {entries}\n"
    if not isinstance(include, dict):
        raise SplitError(_("“include” in the main file is not a table"))
    files = include.get("files")
    if files is None:
        include["files"] = toml_array(names)
    elif isinstance(files, list):
        for name in names:
            files.append(name)
    else:
        raise SplitError(_("“include.files” in the main file is not a list"))
    return doc.as_string()


def plan(cfg: Config, assignment: dict[str, str]) -> Plan:
    """What moving each section of ``assignment`` into its file changes. Sections that
    name the same file go there together. Raises SplitError."""
    if not assignment:
        raise SplitError(_("Choose at least one section"))
    main = cfg.main
    if main.error is not None:
        raise SplitError(_("The main file is not valid TOML: {error}").format(error=main.error))
    if cfg.unwritable([main], {}):
        raise SplitError(_("{file} cannot be written").format(file=main.path))
    movable = sections(cfg)
    for section in assignment:
        if section not in movable:
            raise SplitError(_("{section} is not set in the main file").format(section=section))
        if movable[section] is not None:
            raise SplitError(f"{section}: {movable[section]}")
    paths = {name: _check_name(cfg, name) for name in dict.fromkeys(assignment.values())}

    before = main.as_string()
    preamble, blocks = _blocks(before)
    kept = [preamble] + [lines for key, lines in blocks if key not in assignment]
    new_files = {name: _join([lines for key, lines in blocks if assignment.get(key) == name]) for name in paths}
    main_text = _with_includes(_join(kept), list(paths))

    out = Plan(main_text, new_files)
    old = main.path.read_text(encoding="utf-8") if main.exists else None
    out.changes.files.append(diff_file(label_for(main.abs_path, cfg.dir), old, main_text))
    for name, text in new_files.items():
        out.changes.files.append(diff_file(name, None, text, included_by=label_for(main.abs_path, cfg.dir)))

    # the same configuration afterwards, or no split at all
    layers = [plain(f.doc) for f in cfg.apply_order() if f is not main]
    layers += [tomllib.loads(text) for text in new_files.values()]
    if merge_files([*layers, tomllib.loads(main_text)]) != cfg.merged():
        raise SplitError(_("Splitting would change the configuration, so nothing was done"))
    return out


def apply(cfg: Config, split: Plan) -> list[TomlFile]:
    """Make the edits of ``split`` as one undo step and unlock the new files. Nothing is
    written yet; saving writes the new files before the main file. Returns the new files."""
    before_main, merged = cfg.main.as_string(), cfg.merged()
    cfg.main.set_text(split.main_text)
    cfg.resolve_includes()
    out = []
    for name, text in split.new_files.items():
        tf = cfg.file_for(cfg.dir / name)
        tf.set_text(text)
        out.append(tf)
    if cfg.merged() != merged:
        for tf in out:
            tf.set_text("")
        cfg.main.set_text(before_main)
        cfg.resolve_includes()
        raise SplitError(_("Splitting would change the configuration, so nothing was done"))
    cfg.undo_stack.append(((cfg.main.real_path, before_main), *((tf.real_path, "") for tf in out)))
    cfg.redo_stack.clear()
    for tf in out:
        cfg.set_unlocked(tf, True)
    return out
