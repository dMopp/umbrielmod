"""Global shortcuts and the permissions Umbriel remembers for applications (no GTK).

Applications register global shortcuts through Umbriel's portal; ``[global_shortcuts]``
in the configuration overrides their chords (``global_shortcuts."<app>"."<id>" =
"<chord>"``, an empty string disables one; Umbriel commit 8c884ca6). Approved
shortcuts and input capture grants are remembered and can be inspected and revoked
over the IPC socket (Umbriel commit 65de1f48, docs/user/ipc.md):

- ``global-shortcuts`` → ``[{application, live, shortcuts: [{id, description,
  trigger, candidate, source, conflict, session, pending}]}]``
- ``global-shortcuts-revoke <application|all>``
- ``global-shortcuts-configure`` opens the portal's editor
- ``input-capture-permissions`` → ``[{id, application, capabilities, persist_mode}]``
- ``input-capture-revoke <id|all>``

Every function here returns None (or an error text) when the running Umbriel
does not answer or does not know the command, so older versions simply show
less.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from . import umbriel
from .i18n import N_, _

SECTION = "global_shortcuts"
ALL = "all"

# modifiers in a chord (as keybinds write them, see pages/keybinds.py)
_MODS = {"mod", "super", "ctrl", "control", "ctl", "alt", "shift", "logo", "win", "meta"}
_MOD_ALIASES = {"control": "ctrl", "ctl": "ctrl", "logo": "super", "win": "super", "meta": "super"}
_MOD_ORDER = ("super", "ctrl", "alt", "shift")
_POINTER_KEYS = ("wheel", "mouse")
# chords the compositor keeps for itself (docs/user/configuration.md, Global shortcuts)
RESERVED = ("Ctrl+Alt+Escape", *(f"Ctrl+Alt+F{n}" for n in range(1, 13)))


# --------------------------------------------------------------------------- what Umbriel reports


@dataclass(frozen=True)
class Shortcut:
    id: str
    description: str = ""
    trigger: str | None = None  # the chord assigned now
    candidate: str | None = None  # the chord it would get before conflicts
    source: str = "none"  # config, stored, preferred or none
    conflict: str = "none"  # none, unassigned, disabled, reserved or in_use
    session: int | None = None
    pending: bool = False


@dataclass(frozen=True)
class App:
    application: str
    live: bool = False
    shortcuts: tuple[Shortcut, ...] = ()


@dataclass(frozen=True)
class CaptureGrant:
    id: str
    application: str = ""
    capabilities: int = 0
    persist_mode: int = 0


def _text(value) -> str | None:
    return value if isinstance(value, str) else None


def parse_global_shortcuts(data) -> list[App] | None:
    """The applications of a ``global-shortcuts`` reply's ``ok`` value; None for another shape."""
    if not isinstance(data, list):
        return None
    apps = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("application"), str):
            continue
        shortcuts = []
        for s in entry.get("shortcuts") or []:
            if not isinstance(s, dict) or not isinstance(s.get("id"), str):
                continue
            session = s.get("session")
            shortcuts.append(Shortcut(
                s["id"], _text(s.get("description")) or "", _text(s.get("trigger")), _text(s.get("candidate")),
                _text(s.get("source")) or "none", _text(s.get("conflict")) or "none",
                session if isinstance(session, int) and not isinstance(session, bool) else None,
                s.get("pending") is True))
        apps.append(App(entry["application"], entry.get("live") is True, tuple(shortcuts)))
    return apps


def parse_capture_grants(data) -> list[CaptureGrant] | None:
    """The grants of an ``input-capture-permissions`` reply's ``ok`` value; None for another shape."""
    if not isinstance(data, list):
        return None
    out = []
    for g in data:
        if not isinstance(g, dict) or not isinstance(g.get("id"), str) or not g["id"]:
            continue
        caps, mode = g.get("capabilities"), g.get("persist_mode")
        out.append(CaptureGrant(g["id"], _text(g.get("application")) or "",
                                caps if isinstance(caps, int) and not isinstance(caps, bool) else 0,
                                mode if isinstance(mode, int) and not isinstance(mode, bool) else 0))
    return out


@dataclass
class Answer:
    """A query's result: the parsed value, or why there is none."""

    value: object = None
    error: str = ""
    unsupported: bool = False  # the running Umbriel does not know the command

    @property
    def ok(self) -> bool:
        return not self.error and self.value is not None


def _unsupported(err: str) -> bool:
    text = err.lower()
    return "unknown command" in text or "unknown request" in text or "unknown cmd" in text


def _query(cmd: str, parse, timeout: float) -> Answer:
    try:
        reply = umbriel.ipc(cmd, timeout=timeout)
    except umbriel.UmbrielError as exc:
        return Answer(error=str(exc))
    if "err" in reply:
        return Answer(error=reply["err"], unsupported=_unsupported(reply["err"]))
    value = parse(reply.get("ok"))
    return Answer(value) if value is not None else Answer(error=_("unexpected reply to {command}").format(command=cmd))


def global_shortcuts(timeout: float = 2.0) -> Answer:
    """``umbriel global-shortcuts --json``: live and remembered shortcuts by application."""
    return _query("global-shortcuts", parse_global_shortcuts, timeout)


def capture_grants(timeout: float = 2.0) -> Answer:
    """``umbriel input-capture-permissions --json``: remembered input capture grants."""
    return _query("input-capture-permissions", parse_capture_grants, timeout)


def _command(cmd: str, args: list[str]) -> tuple[bool, str]:
    try:
        reply = umbriel.ipc(cmd, args)
    except umbriel.UmbrielError as exc:
        return False, str(exc)
    return ("err" not in reply), reply.get("err", "")


def revoke_global_shortcuts(application: str) -> tuple[bool, str]:
    """Forget every approval of ``application`` (or :data:`ALL`): its shortcuts stop and its sessions close.
    Overrides in the configuration stay."""
    return _command("global-shortcuts-revoke", [application])


def revoke_capture(grant_id: str) -> tuple[bool, str]:
    """Forget an input capture grant (or :data:`ALL`) and stop the sessions using it."""
    return _command("input-capture-revoke", [grant_id])


def open_editor() -> tuple[bool, str]:
    """``umbriel global-shortcuts-configure``: the portal's editor for approved shortcuts."""
    return _command("global-shortcuts-configure", [])


def capability_names(mask: int) -> list[str]:
    """Translated names of the capture capabilities in a mask (InputCapture portal: 1 keyboard, 2 pointer,
    4 touchscreen)."""
    names = [(1, _("Keyboard")), (2, _("Pointer")), (4, _("Touchscreen"))]
    out = [name for bit, name in names if mask & bit]
    rest = mask & ~7
    return out + ([_("other ({mask})").format(mask=rest)] if rest else [])


def persist_label(mode: int) -> str:
    """How long a grant lasts (the portal's persist_mode)."""
    return {1: _("While the application runs"), 2: _("Until revoked")}.get(mode, _("This session only"))


# --------------------------------------------------------------------------- the configuration


def overrides(cfg) -> dict[str, dict[str, str]]:
    """``[global_shortcuts]`` as Umbriel merges it (all files): application → shortcut id → chord."""
    merged = cfg.effective((SECTION,)) or {}
    out: dict[str, dict[str, str]] = {}
    if isinstance(merged, dict):
        for app, table in merged.items():
            if isinstance(table, dict):
                out[str(app)] = {str(k): v for k, v in table.items() if isinstance(v, str)}
    return out


@dataclass
class Entry:
    """One shortcut on the page: what the configuration says and what Umbriel reports."""

    application: str
    id: str
    override: str | None = None  # the chord in the configuration ("" disables it); None: not set
    reported: Shortcut | None = None


@dataclass
class Group:
    application: str
    live: bool | None = None  # None: Umbriel does not know the application (only in the configuration)
    entries: list[Entry] = field(default_factory=list)


def groups(configured: dict[str, dict[str, str]], reported: Iterable[App] | None) -> list[Group]:
    """One group per application, with the shortcuts Umbriel reports and the ones the configuration sets,
    running ones first, then remembered ones, then those only the configuration names; by application
    and shortcut id within."""
    by_app: dict[str, Group] = {}
    for app in reported or ():
        g = by_app.setdefault(app.application, Group(app.application))
        g.live = bool(g.live) or app.live
        for s in app.shortcuts:
            if not any(e.id == s.id for e in g.entries):  # several sessions: the first registration is enough
                g.entries.append(Entry(app.application, s.id, reported=s))
    for app, table in configured.items():
        g = by_app.setdefault(app, Group(app))
        for sid, chord in table.items():
            entry = next((e for e in g.entries if e.id == sid), None)
            if entry is None:
                g.entries.append(Entry(app, sid, override=chord))
            else:
                entry.override = chord
    for g in by_app.values():
        g.entries.sort(key=lambda e: e.id.lower())
    order = {True: 0, False: 1, None: 2}  # running, remembered, only in the configuration
    return sorted(by_app.values(), key=lambda g: (order[g.live], g.application.lower()))


# --------------------------------------------------------------------------- chords


def split_chord(chord: str) -> tuple[list[str], str]:
    parts = [p for p in chord.strip().split("+") if p]
    if not parts:
        return [], ""
    return [_MOD_ALIASES.get(p.lower(), p.lower()) for p in parts[:-1]], parts[-1]


def normalize(chord: str, mod_key: str = "super") -> str:
    """A chord for comparing: modifiers in a fixed order, ``Mod`` as the configured
    modifier key, the key in lower case (``Mod+Shift+A`` == ``shift+super+a``)."""
    mods, key = split_chord(chord)
    mod = _MOD_ALIASES.get(mod_key.lower(), mod_key.lower())
    mods = {mod if m == "mod" else m for m in mods}
    ordered = sorted(mods, key=lambda m: (_MOD_ORDER.index(m) if m in _MOD_ORDER else 99, m))
    return "+".join(ordered + [key.lower()])


def chord_problem(chord: str) -> str:
    """Why Umbriel would refuse ``chord`` as a global shortcut (translated), "" when it is fine.
    An empty chord is fine: it disables the shortcut."""
    text = chord.strip()
    if not text:
        return ""
    if text.lower().startswith("submap["):
        return _("Submaps cannot be used for global shortcuts.")
    mods, key = split_chord(text)
    if not key or key.lower() in _MODS:
        return _("A global shortcut needs a key besides the modifiers.")
    if key.lower().startswith(_POINTER_KEYS):
        return _("Mouse buttons and the wheel cannot be used for global shortcuts.")
    return ""


@dataclass(frozen=True)
class Clash:
    """Something else that uses the same chord."""

    kind: str  # "keybind", "reserved", "override" or "shortcut"
    what: str  # the keybind, the reserved chord, "app / id"
    wins: bool  # whether it takes the chord instead of this shortcut


def clashes(chord: str, application: str, shortcut_id: str, *, keybinds: dict, configured: dict[str, dict[str, str]],
            reported: Iterable[App] | None = None, mod_key: str = "super") -> list[Clash]:
    """What else uses ``chord``: keybinds of the default submap and the compositor's own chords
    (they win: Umbriel keeps them), other overrides, and shortcuts other applications hold now."""
    if not chord.strip():
        return []
    want = normalize(chord, mod_key)
    out: list[Clash] = []
    for key, value in keybinds.items():
        if key.lower().startswith("submap["):
            continue  # a submap's bind: only while that submap is active (a "submap" field is a transition)
        if normalize(key, mod_key) == want:
            action = value.get("action", "") if isinstance(value, dict) else str(value)
            out.append(Clash("keybind", f"{key} → {action}" if action else key, True))
    out += [Clash("reserved", r, True) for r in RESERVED if normalize(r, mod_key) == want]
    for app, table in configured.items():
        for sid, other in table.items():
            if (app, sid) != (application, shortcut_id) and other and normalize(other, mod_key) == want:
                out.append(Clash("override", f"{app} / {sid}", False))
    seen = {c.what for c in out}
    for app in reported or ():
        for s in app.shortcuts:
            what = f"{app.application} / {s.id}"
            if (app.application, s.id) == (application, shortcut_id) or what in seen or not s.trigger:
                continue
            if configured.get(app.application, {}).get(s.id) is not None:
                continue  # its override was compared above
            if normalize(s.trigger, mod_key) == want:
                out.append(Clash("shortcut", what, False))
                seen.add(what)
    return out


def clash_text(c: Clash) -> str:
    if c.kind == "keybind":
        return _("Keybind {key} has this chord and wins").format(key=c.what)
    if c.kind == "reserved":
        return _("{chord} is reserved by Umbriel").format(chord=c.what)
    if c.kind == "override":
        return _("Also set for {shortcut}").format(shortcut=c.what)
    return _("{shortcut} uses this chord now").format(shortcut=c.what)


SOURCE_LABELS = {"config": N_("from the configuration"), "stored": N_("approved"),
                 "preferred": N_("the application's choice")}
CONFLICT_LABELS = {"unassigned": N_("not assigned"), "disabled": N_("disabled"), "reserved": N_("reserved by Umbriel"),
                   "in_use": N_("in use by another shortcut")}


def state_text(s: Shortcut) -> str:
    """What Umbriel says about a reported shortcut, in a few words (translated)."""
    parts = []
    if s.pending:
        parts.append(_("waiting for approval"))
    if s.trigger:
        parts.append(_("active: {chord}").format(chord=s.trigger))
    elif s.candidate:
        parts.append(_("wants {chord}").format(chord=s.candidate))
    if s.conflict in CONFLICT_LABELS:
        parts.append(_(CONFLICT_LABELS[s.conflict]))
    if s.source in ("stored", "preferred") and s.trigger:
        parts.append(_(SOURCE_LABELS[s.source]))
    return " · ".join(parts)
