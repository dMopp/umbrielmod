"""Settings older Umbriel versions spelled differently, and how to switch them (no GTK).

Umbriel 1.0 renamed, moved and removed a few settings and changed how actions
take their arguments. It reports the old spellings as unknown keys, ignored
values or unknown actions. For each such finding :func:`fix_for` looks the key
up in a curated table and returns a :class:`Fix`: the edits that switch the
setting to the new name or value, plus a note when the behaviour changes on
the way. Every entry names the Umbriel commit (noctalia-dev/umbriel) that made
the change.

Nothing here is tied to one Umbriel version: a fix is offered only when the
running schema knows the new key or value (and no longer knows the old key), so
an older Umbriel that still reads the old spelling gets no fix.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .config import toml_literal
from .diagnostics import Located, render_path
from .i18n import N_, _

_MISSING = object()

Path_ = tuple


# --------------------------------------------------------------------------- the changes


@dataclass(frozen=True)
class Change:
    """One change in Umbriel that the table follows."""

    id: str
    commit: str  # in noctalia-dev/umbriel
    summary: str  # English, translated when shown

    @property
    def url(self) -> str:
        return f"https://github.com/noctalia-dev/umbriel/commit/{self.commit}"


CHANGES: dict[str, Change] = {c.id: c for c in (
    Change("scroll-step", "1fbc21af",
           N_("input.mouse.scroll_wheel_step moved to layout.scrolling.scroll_step.")),
    Change("follows-mouse", "fabf4001",
           N_("input.focus.follows_mouse takes “off”, “sloppy” or “always” instead of true or false.")),
    Change("button-glyph", "b1c3efc4",
           N_("The title bar's button_icons and button_icons_on_hover became button_glyph "
              "(“always”, “hover” or “never”).")),
    Change("resize-wait", "acbdaa26",
           N_("animation.windows_resize.wait_for_redraw was removed: Umbriel now always waits "
              "for resized windows to redraw.")),
    Change("scratchpad-placement", "7b9ad2ed",
           N_("The scale, maximize and fullscreen keys of animation.scratchpad were removed: "
              "window rules place scratchpad windows now (default_floating_size, "
              "default_maximize_to_edges, default_fullscreen).")),
    Change("scratchpad-modal", "65d13967",
           N_("general.scratchpad_modal was removed: set modal on a named scratchpad instead; "
              "the default scratchpad is always modal.")),
    Change("title-bar-modes", "9ef6bc38",
           N_("Title bar mode “auto” is called “on” now; the old “on” is called “forced”.")),
    Change("stacking", "b95c1ae5",
           N_("The layout “floating” is called “stacking” now; window-snap and window-unsnap "
              "became window-set-region and window-clear-region.")),
    Change("drop-zones", "b95c1ae5",
           N_("input.window_snapping became layout.stacking.drop_zones; drop zones now work "
              "in the stacking layout only.")),
    Change("action-words", "e8ab5b00",
           N_("Actions take their arguments as separate words: “workspace-switch --index 2” "
              "instead of “workspace-switch:2”.")),
)}


# keys that moved: old path -> (new path, change id)
MOVED: dict[Path_, tuple[Path_, str]] = {
    ("input", "mouse", "scroll_wheel_step"): (("layout", "scrolling", "scroll_step"), "scroll-step"),
    ("input", "window_snapping"): (("layout", "stacking", "drop_zones"), "drop-zones"),
}

# keys that are gone without a direct successor: path -> change id
REMOVED: dict[Path_, str] = {
    ("animation", "windows_resize", "wait_for_redraw"): "resize-wait",
    ("animation", "scratchpad", "scale"): "scratchpad-placement",
    ("animation", "scratchpad", "maximize"): "scratchpad-placement",
    ("animation", "scratchpad", "fullscreen"): "scratchpad-placement",
    ("general", "scratchpad_modal"): "scratchpad-modal",
}

TITLE_BAR = ("appearance", "title_bar")
GLYPH_KEYS = ("button_icons", "button_icons_on_hover")


def _layout_modes(value):
    return {"floating": "stacking"}.get(value) if isinstance(value, str) else None


@dataclass(frozen=True)
class ValueRule:
    """Old values of a key and what they are called now (``new(value)``: None when not old)."""

    matches: Callable[[tuple], bool]  # the key's names (indices left out)
    new: Callable[[object], object]
    change: str


VALUE_RULES: tuple[ValueRule, ...] = (
    ValueRule(lambda n: n == ("input", "focus", "follows_mouse"),
              lambda v: ("sloppy" if v else "off") if isinstance(v, bool) else None, "follows-mouse"),
    ValueRule(lambda n: n in (TITLE_BAR + ("mode",), ("window_rule", "title_bar")),
              lambda v: {"auto": "on"}.get(v) if isinstance(v, str) else None, "title-bar-modes"),
    ValueRule(lambda n: n[-2:] == ("layout", "mode") or n == ("window_rule", "match", "layout"),
              _layout_modes, "stacking"),
)

# default values that changed: schema path -> (old default, change id)
DEFAULT_CHANGES: dict[str, tuple[object, str]] = {
    "appearance.title_bar.button_glyph": ("always", "button-glyph"),
    "animation.dim_unfocused.enabled": (False, "dim-unfocused"),
    "appearance.blur.passes": (3, "blur-passes"),
}
CHANGES.update({c.id: c for c in (
    Change("dim-unfocused", "33d80bc6", N_("Unfocused windows are dimmed by default.")),
    Change("blur-passes", "54abe527", N_("Blur uses 2 passes by default instead of 3.")),
)})


# --------------------------------------------------------------------------- actions

# old name -> new name
RENAMED_ACTIONS = {"window-snap": "window-set-region", "window-unsnap": "window-clear-region"}
# take the whole rest as one shell command
_VERBATIM = {"spawn", "spawn-floating"}
# `<workspace>[/<output>]`
_WORKSPACE = {"workspace-switch", "window-move-to-workspace", "window-move-to-workspace-silent",
              "column-move-to-workspace"}
# `<first>[/<window-id>]` and `<first>[/<output>]`
_WINDOW_QUALIFIED = {"effect-border-cycle", "effect-border-set", "effect-window-cycle", "effect-window-set"}
_OUTPUT_QUALIFIED = {"effect-screen-cycle", "effect-screen-set", "output-sdr-white"}
# positional words separated by "/", then an optional window id
_POSITIONAL = {"window-move-by": 2, "window-move-to": 3}
MAX_WORKSPACE_INDEX = 64

_OLD_ACTION = re.compile(r"([a-z][a-z0-9-]*):(.*)", re.S)
_PLAIN_WORD = re.compile(r"[^\s'\"\\]+")


def quote_word(word: str) -> str:
    """A word as Umbriel splits config strings: quoted when it holds spaces or quotes."""
    if _PLAIN_WORD.fullmatch(word):
        return word
    if "'" not in word:
        return f"'{word}'"
    return '"' + word.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _qualified(arg: str, flag: str) -> list[str]:
    first, _sep, extra = arg.partition("/")
    words = [quote_word(first)] if first else []
    return words + ([flag, quote_word(extra)] if extra else [])


def _workspace(arg: str) -> list[str] | None:
    selector, _sep, output = arg.partition("/")
    if len(selector) >= 2 and selector[0] == selector[-1] == '"':  # forced name lookup: "3"
        name = selector[1:-1]
    elif selector.isdigit() and 1 <= int(selector) <= MAX_WORKSPACE_INDEX:
        return ["--index", selector] + (["--output", quote_word(output)] if output else [])
    else:
        name = selector
    if not name or output:
        return None  # names are global now: a name restricted to one output has no new form
    return [quote_word(name)]


def _layout(arg: str) -> list[str] | None:
    if arg == "toggle":
        return ["toggle"]
    if arg.startswith("toggle:"):
        modes = [m.strip() for m in arg[len("toggle:"):].split(",")]
        if not all(modes):
            return None
        return ["toggle", *(_layout_modes(m) or m for m in modes)]
    return [_layout_modes(arg) or arg] if arg else None


def _arguments(name: str, arg: str) -> list[str] | None:
    if name in _VERBATIM:
        return [arg] if arg.strip() else None
    if not arg:
        return []
    if name in _WORKSPACE:
        return _workspace(arg)
    if name == "workspace-set-layout":
        return _layout(arg)
    if name in _WINDOW_QUALIFIED:
        return _qualified(arg, "--window")
    if name in _OUTPUT_QUALIFIED:
        return _qualified(arg, "--output")
    if name in _POSITIONAL:
        parts = arg.split("/")
        n = _POSITIONAL[name]
        if len(parts) not in (n, n + 1) or not all(parts):
            return None
        return [quote_word(p) for p in parts[:n]] + (["--window", quote_word(parts[n])] if len(parts) > n else [])
    return [quote_word(arg)]


def convert_action(action: str, known: Iterable[str] | None = None) -> str | None:
    """An action as older Umbriel wrote it (``workspace-switch:2``, ``spawn:kitty``,
    ``window-unsnap``) in today's form (``workspace-switch --index 2``), or None when
    it is not an old form or has no exact new one. With ``known`` (the action names
    the running Umbriel lists) the new name must be one of them."""
    if not isinstance(action, str):
        return None
    text = action.strip()
    m = _OLD_ACTION.fullmatch(text)
    if m:
        name, arg = m.group(1), m.group(2)
    elif text in RENAMED_ACTIONS:
        name, arg = text, ""
    else:
        return None
    new_name = RENAMED_ACTIONS.get(name, name)
    known = set(known) if known is not None else None
    if known is not None and (new_name not in known or (name != new_name and name in known)):
        return None
    words = _arguments(new_name, arg)
    if words is None:
        return None
    return " ".join([new_name, *words])


def _action_change(old: str, new: str) -> str:
    """The change a converted action follows: a renamed action or layout, else the word arguments."""
    old_name = re.split(r"[:\s]", old.strip(), maxsplit=1)[0]
    return "stacking" if old_name in RENAMED_ACTIONS or "floating" in old else "action-words"


# --------------------------------------------------------------------------- fixes


@dataclass(frozen=True)
class Op:
    """One edit: ``set`` a value, ``delete`` a key, ``move`` a key to the path in ``value`` (with its
    comment), or ``rename`` a key in place (with a new value)."""

    kind: str
    path: Path_
    value: object = None
    new_key: str = ""


@dataclass(frozen=True)
class Fix:
    """How to switch one finding to today's spelling.

    ``path`` is the key as the file ``file`` has it; ``target`` what it becomes
    (shown as "Switch to …"), "" when the key is only removed; ``note`` says what
    else changes on the way (a new default, a narrower behaviour)."""

    change: Change
    file: str
    path: Path_
    target: str
    ops: tuple[Op, ...]
    note: str = ""

    @property
    def label(self) -> str:
        return _("Switch to {new}").format(new=self.target) if self.target else _("Remove")

    @property
    def explanation(self) -> str:
        """The change in Umbriel, the note and the commit, for a tooltip or a dialog."""
        parts = [_(self.change.summary)]
        if self.note:
            parts.append(_(self.note))
        parts.append(_("Umbriel commit {commit}").format(commit=self.change.commit))
        return "\n".join(parts)


class _Reader:
    """``get``/``has`` of a TOML file (a :class:`umbrielmod.config.TomlFile` or a plain dict)."""

    def __init__(self, tf):
        self.tf = tf

    def get(self, path: Path_, default=_MISSING):
        if isinstance(self.tf, dict):
            cur = self.tf
            for seg in path:
                try:
                    cur = cur[seg]
                except (KeyError, IndexError, TypeError):
                    return default
            return cur
        return self.tf.get(path, default)

    def has(self, path: Path_) -> bool:
        return self.get(path) is not _MISSING


def _known(schema, path: Path_) -> bool:
    return schema is None or schema.lookup(path) is not None


def _values_of(schema, path: Path_) -> list | None:
    opt = schema.lookup(path) if schema is not None else None
    return list(opt.values) if opt is not None and opt.values else None


def _moved(path, names, rd, schema, actions, file) -> Fix | None:
    if path not in MOVED or not rd.has(path):
        return None
    new, change = MOVED[path]
    if schema is not None and (schema.lookup(path) is not None or schema.lookup(new) is None):
        return None
    target = render_path(new)
    if rd.has(new):  # set under the new name too: that one wins, the old key goes
        return Fix(CHANGES[change], file, path, target, (Op("delete", path),),
                   N_("The new key is already set in this file; only the old one is removed."))
    return Fix(CHANGES[change], file, path, target, (Op("move", path, new),))


def _removed(path, names, rd, schema, actions, file) -> Fix | None:
    if path not in REMOVED or not rd.has(path) or (schema is not None and schema.lookup(path) is not None):
        return None
    return Fix(CHANGES[REMOVED[path]], file, path, "", (Op("delete", path),))


def _glyph(path, names, rd, schema, actions, file) -> Fix | None:
    if len(path) != 3 or path[:2] != TITLE_BAR or path[2] not in GLYPH_KEYS or not rd.has(path):
        return None
    new = TITLE_BAR + ("button_glyph",)
    if schema is not None and (schema.lookup(path) is not None or "hover" not in (_values_of(schema, new) or [])):
        return None
    icons = rd.get(TITLE_BAR + ("button_icons",), True)
    hover = rd.get(TITLE_BAR + ("button_icons_on_hover",), False)
    if not isinstance(icons, bool) or not isinstance(hover, bool):
        return None
    present = [TITLE_BAR + (k,) for k in GLYPH_KEYS if rd.has(TITLE_BAR + (k,))]
    note = N_("Umbriel now shows the symbols only while a button is hovered unless button_glyph says otherwise; "
              "this keeps what the old keys said.")
    if rd.has(new):
        return Fix(CHANGES["button-glyph"], file, path, render_path(new), tuple(Op("delete", p) for p in present),
                   N_("The new key is already set in this file; only the old ones are removed."))
    glyph = "never" if not icons else "hover" if hover else "always"
    ops = (Op("rename", present[0], glyph, "button_glyph"), *(Op("delete", p) for p in present[1:]))
    return Fix(CHANGES["button-glyph"], file, path, f"button_glyph = {toml_literal(glyph)}", ops, note)


def _value(path, names, rd, schema, actions, file) -> Fix | None:
    value = rd.get(path)
    if value is _MISSING:
        return None
    for rule in VALUE_RULES:
        if not rule.matches(names):
            continue
        if isinstance(value, list):
            mapped = [rule.new(v) or v for v in value]
            new = mapped if mapped != value else None
            wanted = [v for v, old in zip(mapped, value, strict=True) if v != old]
        else:
            new = rule.new(value)
            wanted = [new] if new is not None else []
        if new is None:
            return None
        allowed = _values_of(schema, path)
        if schema is not None and (allowed is None or not all(v in allowed for v in wanted)):
            return None
        return Fix(CHANGES[rule.change], file, path, f"{path[-1]} = {toml_literal(new)}", (Op("set", path, new),))
    return None


def _actions(path, names, rd, schema, actions, file) -> Fix | None:
    is_bind = len(path) == 2 and path[0] == "keybinds"
    is_corner = len(path) == 3 and path[0] == "hot_corners" and path[2] == "action"
    if not (is_bind or is_corner):
        return None
    value = rd.get(path)
    if isinstance(value, str):
        new = convert_action(value, actions)
        if new is None:
            return None
        return Fix(CHANGES[_action_change(value, new)], file, path, new, (Op("set", path, new),))
    if is_bind and isinstance(value, dict):
        ops, shown, change = [], "", "action-words"
        for key in ("action", "release"):
            old = value.get(key)
            new = convert_action(old, actions) if isinstance(old, str) else None
            if new is not None:
                ops.append(Op("set", path + (key,), new))
                shown = shown or new
                change = _action_change(old, new) if key == "action" else change
        if ops:
            return Fix(CHANGES[change], file, path, shown, tuple(ops))
    return None


_FINDERS = (_moved, _removed, _glyph, _value, _actions)


def fix_for(item: Located, tf, *, schema=None, actions: Iterable[str] | None = None) -> Fix | None:
    """The fix for a finding of Umbriel's validation, read from ``tf`` (the file the
    finding is in: a TomlFile or a dict); None when the table has none for it.

    ``schema`` (the running Umbriel's) and ``actions`` (its action names) keep the
    fixes to what that Umbriel reads; without them every table entry applies."""
    if item.path is None or tf is None or not item.diag.file:
        return None
    path = tuple(item.path)
    names = tuple(seg for seg in path if not isinstance(seg, int))
    rd = _Reader(tf)
    actions = list(actions) if actions is not None else None
    for finder in _FINDERS:
        fix = finder(path, names, rd, schema, actions, item.diag.file)
        if fix is not None:
            return fix
    return None


def unique(fixes: Iterable[Fix]) -> list[Fix]:
    """Each fix once (two findings can need the same edits, the two glyph keys say)."""
    seen, out = set(), []
    for fix in fixes:
        key = (fix.file, fix.ops)
        if key not in seen:
            seen.add(key)
            out.append(fix)
    return out


def summarize(fixes: Iterable[Fix]) -> list[str]:
    """One line per change in Umbriel (translated): what changed, the notes of its
    fixes, the commit and how many settings follow it."""
    groups: dict[str, list[Fix]] = {}
    for fix in fixes:
        groups.setdefault(fix.change.id, []).append(fix)
    out = []
    for own in groups.values():
        change = own[0].change
        notes = list(dict.fromkeys(_(f.note) for f in own if f.note))
        n = len(own)
        count = _("1 setting") if n == 1 else _("{n} settings").format(n=n)
        out.append(" ".join([_(change.summary), *notes,
                             _("({count}, Umbriel commit {commit})").format(count=count, commit=change.commit)]))
    return out


def apply(tf, fix: Fix) -> None:
    """Make the edits of ``fix`` in ``tf`` (a TomlFile). Keys that are gone already are skipped,
    so fixes that touch the same keys can be applied one after the other."""
    for op in fix.ops:
        if op.kind == "set":
            tf.set(op.path, op.value)
        elif op.kind == "delete":
            if tf.has(op.path):
                tf.delete(op.path, prune=False)
        elif op.kind == "move":  # value: the new path
            if tf.has(op.path):
                tf.move(op.path, op.value)
        elif op.kind == "rename":
            parent = op.path[:-1] + (op.new_key,)
            if tf.has(parent):
                tf.set(parent, op.value)
                if tf.has(op.path):
                    tf.delete(op.path, prune=False)
            elif tf.has(op.path):
                tf.rename(op.path, op.new_key, op.value)
            else:
                tf.set(parent, op.value)
        else:
            raise ValueError(op.kind)


# --------------------------------------------------------------------------- notes


_UNKNOWN_KEY = re.compile(r"\bunknown key\b", re.IGNORECASE)


def note_for(item: Located) -> str:
    """Extra words for a finding whose consequence the message does not tell (translated), or ""."""
    path = item.path or ()
    names = tuple(seg for seg in path if not isinstance(seg, int))
    if len(names) >= 3 and names[0] in ("window_rule", "layer_rule") and names[1] == "match" \
            and _UNKNOWN_KEY.search(item.diag.message):
        # 6108c0c6: such a rule is dropped as a whole, not just the key
        return _("Umbriel ignores the whole rule while its match has a key it does not know.")
    return ""


def default_change(opt) -> tuple[object, Change] | None:
    """(old default, change) for an option whose default changed, when the running
    schema has the new default; None otherwise."""
    entry = DEFAULT_CHANGES.get(getattr(opt, "path", ""))
    if entry is None or not getattr(opt, "has_default", False) or opt.default == entry[0]:
        return None
    return entry[0], CHANGES[entry[1]]
