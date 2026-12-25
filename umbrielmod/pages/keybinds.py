"""Keybind table with search, conflict detection and an edit dialog."""

from __future__ import annotations

import re
from collections import defaultdict

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import a11y
from ..context import AppContext
from ..docs import DOCS_SITE, action_url, section_url
from ..i18n import N_, _
from ..umbriel import split_action
from ..widgets import (
    ProblemsGroup,
    TargetGroup,
    doc_button,
    esc,
    mark_entry,
    unlock_button,
    update_diagnostics,
)

MOD_ORDER = ("mod", "super", "ctrl", "alt", "shift")
MOD_ALIASES = {"control": "ctrl", "ctl": "ctrl", "logo": "super", "win": "super", "meta": "super"}
MOD_DISPLAY = {"mod": "Mod", "super": "Super", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift"}
OPTION_DEFAULTS = {"repeat": True, "allow_when_locked": False, "allow_when_inhibited": False, "cooldown_ms": 0, "submap": ""}
OTHER = N_("Other")
# action groups as `umbriel msg --help` names them (listed for translation)
ACTION_GROUPS = (N_("Apps"), N_("Screencasting"), N_("Focus"), N_("Move & size"), N_("Windows"), N_("Scratchpad"), N_("Workspaces"), N_("Overview"), N_("System"))
MODIFIER_KEYVALS = {"Super_L", "Super_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R",
                    "Meta_L", "Meta_R", "ISO_Level3_Shift", "Hyper_L", "Hyper_R"}


def split_combo(combo: str) -> tuple[list[str], str]:
    """("Mod+Shift+Q") -> (["mod", "shift"], "Q"); the last part is always the key."""
    parts = [p for p in combo.split("+") if p]
    if not parts:
        return [], ""
    mods = [MOD_ALIASES.get(p.lower(), p.lower()) for p in parts[:-1]]
    return mods, parts[-1]


def split_submap(combo: str) -> tuple[str, str]:
    """("submap[resize],Mod+H") -> ("resize", "Mod+H"): the submap the bind applies in, "" for none.
    The comma is optional (Umbriel's keybind_parse.cpp)."""
    m = re.match(r"\s*submap\[([^\]]+)\],?\s*", combo)
    return (m[1], combo[m.end():]) if m else ("", combo)


def normalize_combo(combo: str, mod_key: str = "mod") -> str:
    """Canonical form for conflict detection (modifier order/case-insensitive).
    ``mod_key``: the modifier ``Mod`` stands for (``general.mod_key``)."""
    submap, chord = split_submap(combo)
    mods, key = split_combo(chord)
    mod = MOD_ALIASES.get(mod_key.lower(), mod_key.lower())
    mods = sorted({mod if m == "mod" else m for m in mods},
                  key=lambda m: (MOD_ORDER.index(m) if m in MOD_ORDER else 99, m))
    return (f"submap[{submap}]," if submap else "") + "+".join(mods + [key.lower()])


def mod_key(ctx: AppContext) -> str:
    """The modifier ``Mod`` stands for."""
    value = ctx.cfg.effective(("general", "mod_key"))
    return value if isinstance(value, str) and value else "super"


def parse_bind(value) -> tuple[str, dict]:
    if isinstance(value, dict):
        opts = {k: v for k, v in value.items() if k != "action"}
        return str(value.get("action", "")), opts
    return str(value or ""), {}


def compose_bind(action: str, opts: dict):
    extra = {k: v for k, v in opts.items() if OPTION_DEFAULTS.get(k, object()) != v}
    if extra and not action:  # only on release, say
        return extra
    if not extra:
        return action
    return {"action": action, **extra}


def edited_bind(old_value, action: str, edited: dict):
    """Value of a bind after the dialog changed *action* and the options in *edited*.

    Options the dialog does not show (``release`` and anything newer Umbriel
    knows) are kept as they were instead of being dropped."""
    _old_action, opts = parse_bind(old_value)
    return compose_bind(action, {**opts, **edited})


BindRef = tuple[str, str]  # (file label, key combination as written)


def find_conflicts_in(sources: list[tuple[str, dict]],
                      overridden: dict[BindRef, str] | None = None, mod: str = "mod") -> dict[BindRef, list[BindRef]]:
    """Conflicting binds across several files (``[(label, binds), ...]``, main file first).

    Binds in ``overridden`` (see ``overridden_binds``) do not apply, so they conflict with nothing."""
    overridden = overridden or {}
    seen: dict[str, list[BindRef]] = defaultdict(list)
    for label, binds in sources:
        for key in binds:
            if (label, key) not in overridden:
                seen[normalize_combo(key, mod)].append((label, key))
    out = {}
    for refs in seen.values():
        if len(refs) > 1:
            for ref in refs:
                out[ref] = [o for o in refs if o != ref]
    return out


def find_conflicts(binds: dict) -> dict[str, list[str]]:
    """Conflicting binds within one file."""
    return {key: [k for _label, k in others] for (_label, key), others in find_conflicts_in([("", binds)]).items()}


def describe_ref(ref: BindRef, here: str) -> str:
    """``Mod+Q``, or ``Mod+Q (binds.toml)`` when it is in another file than ``here``."""
    label, key = ref
    return key if label == here else f"{key} ({label})"


def _label(cfg, f) -> str:
    try:
        return str(f.abs_path.relative_to(cfg.dir))
    except ValueError:
        return str(f.path)


def bind_sources(cfg) -> list[tuple[str, dict]]:
    """(label, binds) of every config file that has keybinds, the main file first."""
    out = []
    for f in cfg.files:
        binds = f.get(("keybinds",)) or {}
        if f is cfg.main or (isinstance(binds, dict) and binds):
            out.append((_label(cfg, f), binds if isinstance(binds, dict) else {}))
    return out


def overridden_binds(cfg) -> dict[BindRef, str]:
    """Binds a file applied later sets again with the same key (``[keybinds]`` merges
    by key, so only the last one applies), mapped to the label of that file."""
    out: dict[BindRef, str] = {}
    for f in cfg.files:
        binds = f.get(("keybinds",))
        for key in binds if isinstance(binds, dict) else {}:
            winner = cfg.winner(("keybinds", key))
            if winner is not None and winner is not f:
                out[(_label(cfg, f), key)] = _label(cfg, winner)
    return out


def keycaps(combo: str) -> Gtk.Widget:
    box = Gtk.Box(spacing=3, valign=Gtk.Align.CENTER)
    submap, combo = split_submap(combo)
    mods, key = split_combo(combo)
    for part in ([submap] if submap else []) + [MOD_DISPLAY.get(m, m) for m in mods] + ([key] if key else []):
        lbl = Gtk.Label(label=part)
        lbl.add_css_class("keycap")
        box.append(lbl)
    return box


class KeybindsPage(Gtk.Box):
    def __init__(self, ctx: AppContext):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ctx = ctx
        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        self.search = Gtk.SearchEntry(placeholder_text=_("Search keys or actions…"), hexpand=True)
        self.search.connect("search-changed", lambda *_: self.refresh())
        bar.append(self.search)
        self.conflicts_only = a11y.icon_button(Gtk.ToggleButton(icon_name="dialog-warning-symbolic"),
                                               _("Show conflicts only"))
        self.conflicts_only.connect("toggled", lambda *_: self.refresh())
        bar.append(self.conflicts_only)
        add = Gtk.Button(css_classes=["suggested-action"])
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=_("New")))
        add.connect("clicked", lambda *_: KeybindDialog(ctx, None, self.refresh).present(self))
        bar.append(add)
        bar.append(doc_button(ctx, f"{DOCS_SITE}/keybinds/", _("Keybinds")))
        self.append(bar)
        self.page = Adw.PreferencesPage(vexpand=True)
        self.append(self.page)
        # findings of binds that have no row here (filtered out, from an included file)
        self.problems = ProblemsGroup(ctx, ("keybinds",))
        self.page.add(self.problems)
        self._groups: list = []
        self.refresh()

    def refresh(self):
        for g in self._groups:
            self.page.remove(g)
        self._groups.clear()
        cfg = self.ctx.cfg
        files = {_label(cfg, f): f for f in cfg.files}
        sources = bind_sources(cfg)
        overridden = overridden_binds(cfg)
        all_conflicts = find_conflicts_in(sources, overridden, mod_key(self.ctx))
        groups_of = {a.name: a.group for a in self.ctx.actions}
        desc_of = {a.name: a.description for a in self.ctx.actions}
        q = self.search.get_text().lower().strip()
        grouped: dict[str, list] = defaultdict(list)
        # the binds that can be edited here: the main file's and those of unlocked includes
        for label, binds in sources:
            tf = files[label]
            if not cfg.editable(tf):
                continue
            for key, value in binds.items():
                action, opts = parse_bind(value)
                name = split_action(action)[0]
                if q and q not in f"{key} {action} {desc_of.get(name, '')}".lower():
                    continue
                if self.conflicts_only.get_active() and (label, key) not in all_conflicts:
                    continue
                conflict = [describe_ref(o, label) for o in all_conflicts.get((label, key), [])]
                grouped[groups_of.get(name, OTHER)].append((tf, key, action, opts, conflict, overridden.get((label, key))))

        self._push(TargetGroup(self.ctx, ("keybinds",)))
        if all_conflicts:
            warn = Adw.PreferencesGroup()
            n = len(all_conflicts)
            row = Adw.ActionRow(title=esc(_("{n} key combinations conflict").format(n=n)),
                                subtitle=esc(_("Same key with the same modifiers (order and spelling do not matter), "
                                               "also across included files.")))
            row.add_prefix(a11y.icon("dialog-warning-symbolic", _("Warning"), css_classes=["warning"]))
            warn.add(row)
            self._push(warn)

        order = list(dict.fromkeys(a.group for a in self.ctx.actions)) + [OTHER]
        for group in order:
            items = grouped.get(group)
            if not items:
                continue
            g = Adw.PreferencesGroup(title=esc(_(group)))
            if group != OTHER:
                g.set_header_suffix(doc_button(self.ctx, action_url(group), group))
            for tf, key, action, opts, conflict, winner in items:
                g.add(self._row(tf, key, action, opts, conflict, desc_of, winner))
            self._push(g)

        listed = False  # read-only binds are on the page
        for label, extra in sources:
            tf = files[label]
            if cfg.editable(tf):
                continue
            rows = []
            for key, value in extra.items():
                conflict = all_conflicts.get((label, key))
                if self.conflicts_only.get_active() and not conflict:
                    continue
                action, _opts = parse_bind(value)
                r = Adw.ActionRow(title=esc(action))
                r.add_prefix(keycaps(key))
                if (label, key) in overridden:
                    r.set_subtitle(esc(_("Overridden by {file}").format(file=overridden[(label, key)])))
                elif conflict:  # as subtitle: a read-only row shows no tooltips
                    r.set_subtitle(esc(_("Conflicts with: {keys}").format(
                        keys=", ".join(describe_ref(o, label) for o in conflict))))
                    r.add_suffix(a11y.icon("dialog-warning-symbolic", _("Conflict"), css_classes=["error"]))
                r.set_sensitive(False)
                rows.append(r)
            if rows:
                blocker = cfg.unlock_blocker(tf)
                g = Adw.PreferencesGroup(title=esc(_("From {file}").format(file=label)),
                                         description=esc(_("Read-only") if blocker is None else
                                                         f"{_('Read-only')} – {blocker}"))
                if (unlock := unlock_button(self.ctx, tf)) is not None:
                    g.set_header_suffix(unlock)
                for r in rows:
                    g.add(r)
                self._push(g)
                listed = True
        if not grouped and not listed:
            empty = Adw.PreferencesGroup()
            empty.add(Adw.ActionRow(title=_("No keybinds found")))
            self._push(empty)
        self.problems.update(self)

    def update_diagnostics(self):
        update_diagnostics(self.ctx, self)
        self.problems.update(self)

    def _push(self, g):
        self.page.add(g)
        self._groups.append(g)

    def _row(self, tf, key, action, opts, conflict, desc_of, winner: str | None = None) -> Adw.ActionRow:
        name, arg = split_action(action)
        desc = desc_of.get(name, "")
        if name == "spawn":
            title = _("Run: {command}").format(command=arg)
        else:
            title = f"{desc} — {arg}" if desc and arg else desc or action
        flags = []
        if opts.get("repeat") is False:
            flags.append(_("no repeat"))
        if opts.get("allow_when_locked"):
            flags.append(_("also when locked"))
        if opts.get("allow_when_inhibited"):
            flags.append(_("despite inhibit"))
        if opts.get("cooldown_ms"):
            flags.append(_("cooldown {ms} ms").format(ms=opts["cooldown_ms"]))
        if opts.get("submap"):
            flags.append(_("submap {name}").format(name=opts["submap"]))
        if opts.get("release"):
            flags.append(_("on release: {action}").format(action=opts["release"]))
        sub = action + (f"  ·  {', '.join(flags)}" if flags else "")
        if tf is not self.ctx.cfg.main:
            sub += f"  ·  {tf.path.name}"
        if winner is not None:  # a file applied later sets the same key
            sub += "  ·  " + _("Overridden by {file}").format(file=winner)
        row = Adw.ActionRow(title=esc(title), subtitle=esc(sub), activatable=True)
        row.set_title_lines(1)
        caps = keycaps(key)
        caps.set_size_request(190, -1)
        row.add_prefix(caps)
        if conflict:
            icon = a11y.icon("dialog-warning-symbolic", _("Conflicts with: {keys}").format(keys=", ".join(conflict)))
            icon.add_css_class("error")
            row.add_suffix(icon)
        mark_entry(self.ctx, row, ("keybinds", key), tf)  # Umbriel's findings for this bind
        row.add_suffix(a11y.icon("go-next-symbolic"))
        row.connect("activated", lambda *_: KeybindDialog(self.ctx, key, self.refresh, tf).present(self))
        return row


class KeyRecorder:
    """The record button of a key combination field: the next key combination pressed
    in ``dialog`` is written into ``entry``, after the submap it is for. The modifier ``mod``
    (``general.mod_key``) is recorded as ``Mod``. With ``modifier_only`` pressing it alone
    counts, too (a modifier-only keybind); global shortcuts cannot use that."""

    def __init__(self, dialog: Adw.Dialog, entry: Adw.EntryRow, mod: str = "super", *, modifier_only: bool = True):
        self.dialog, self.entry, self.modifier_only = dialog, entry, modifier_only
        self.mod = MOD_ALIASES.get(mod.lower(), mod.lower())
        self._prefix = ""
        self.title = entry.get_title()
        self.capturing = False
        self._lone_mod: str | None = None
        self.button = a11y.icon_button(Gtk.ToggleButton(icon_name="media-record-symbolic", valign=Gtk.Align.CENTER),
                                       _("Record the next key combination"))
        self.button.add_css_class("flat")
        self.button.connect("toggled", self._toggle)
        entry.add_suffix(self.button)
        keyctl = Gtk.EventControllerKey()
        keyctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keyctl.connect("key-pressed", self.on_key)
        keyctl.connect("key-released", self.on_key_released)
        dialog.add_controller(keyctl)
        dialog.connect("closed", lambda *_: self.stop())

    def _surface(self):
        native = self.dialog.get_native()
        surface = native.get_surface() if native else None
        return surface if isinstance(surface, Gdk.Toplevel) else None

    def _toggle(self, btn):
        if not btn.get_active():
            self.stop()
            return
        self.capturing = True
        submap, _chord = split_submap(self.entry.get_text())
        self._prefix = f"submap[{submap}]," if submap else ""
        self.entry.set_text(self._prefix)
        self.entry.set_title(_("Press the key combination…"))
        if (surface := self._surface()) is not None:
            surface.inhibit_system_shortcuts(None)

    def stop(self):
        if not self.capturing:
            return
        self.capturing = False
        self.entry.set_title(self.title)
        self.button.set_active(False)
        if (surface := self._surface()) is not None:
            surface.restore_system_shortcuts()

    def mods(self, state) -> list[str]:
        held = [name for name, mask in (("super", Gdk.ModifierType.SUPER_MASK), ("ctrl", Gdk.ModifierType.CONTROL_MASK),
                                        ("alt", Gdk.ModifierType.ALT_MASK), ("shift", Gdk.ModifierType.SHIFT_MASK))
                if state & mask]
        return [MOD_DISPLAY[m] for m in sorted(("mod" if m == self.mod else m for m in held), key=MOD_ORDER.index)]

    def on_key(self, _ctl, keyval, _code, state):
        if not self.capturing:
            return False
        name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval)) or ""
        if name in MODIFIER_KEYVALS:
            self._lone_mod = name
            return True
        self._lone_mod = None
        if len(name) == 1:
            name = name.upper()
        else:
            name = name[:1].upper() + name[1:]
        self.entry.set_text(self._prefix + "+".join(self.mods(state) + [name]))
        GLib.idle_add(lambda: self.stop() and False)
        return True

    def on_key_released(self, _ctl, keyval, _code, _state):
        if self.capturing and self._lone_mod and Gdk.keyval_name(keyval) == self._lone_mod:
            name = self._lone_mod.rpartition("_")[0].lower()
            if self.modifier_only and MOD_ALIASES.get(name, name) == self.mod:
                self.entry.set_text(self._prefix + "Mod")
                GLib.idle_add(lambda: self.stop() and False)
            self._lone_mod = None
        return False


class KeybindDialog(Adw.Dialog):
    def __init__(self, ctx: AppContext, key: str | None, on_done, tf=None):
        """``tf``: the file of the bind ``key`` (by default the one Umbriel takes it from)."""
        super().__init__(title=_("Edit keybind") if key else _("New keybind"),
                         content_width=560, content_height=640)
        self.ctx, self.key, self.on_done = ctx, key, on_done
        self.tf = tf or (ctx.cfg.write_file(("keybinds", key)) if key else None)
        value = self.tf.get(("keybinds", key)) if key else None
        action, opts = parse_bind(value)
        self.opts = {**OPTION_DEFAULTS, **opts}
        self.actions = list(ctx.actions)

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_: self.close())
        save = Gtk.Button(label=_("Apply"), css_classes=["suggested-action"])
        save.connect("clicked", lambda *_: self._save())
        header.pack_start(cancel)
        header.pack_end(save)
        tv.add_top_bar(header)
        page = Adw.PreferencesPage()
        tv.set_content(page)
        self.set_child(tv)

        # --- key
        g = Adw.PreferencesGroup(title=_("Key"),
                                 description=_("Same format as the config, e.g. Mod+Shift+Q, XF86AudioMute, Mod+WheelDown."))
        g.set_header_suffix(doc_button(ctx, section_url("keybinds", "Special keys"), _("Key")))
        self.combo = Adw.EntryRow(title=_("Key combination"), text=key or "")
        self.combo.connect("changed", lambda *_: self._check_conflict())
        self.recorder = KeyRecorder(self, self.combo, mod_key(ctx))
        self.record = self.recorder.button
        g.add(self.combo)
        if len(ctx.cfg.editable_files()) > 1:
            where = self.tf or ctx.cfg.new_entry_file("keybinds")
            g.add(Adw.ActionRow(title=_("Saved in"), subtitle=esc(where.path.name), css_classes=["property"]))
        self.conflict_row = Adw.ActionRow(title="", css_classes=["error"])
        self.conflict_row.set_visible(False)
        g.add(self.conflict_row)
        page.add(g)

        # --- action
        g = Adw.PreferencesGroup(title=_("Action"))
        g.set_header_suffix(doc_button(ctx, f"{DOCS_SITE}/actions/", _("Action")))
        name, arg = split_action(action)
        if name and not any(a.name == name for a in self.actions):
            from ..umbriel import Action

            self.actions.append(Action(name, "<arg>" if arg else "", OTHER, _("unknown action")))
        self.no_action = key is not None and not name  # only a release action or a submap: may stay so
        if self.no_action:
            self.actions.insert(0, None)
        labels = [f"{a.name}  —  {a.description}" if a is not None else _("No action") for a in self.actions]
        self.action_row = Adw.ComboRow(title=_("Action"), model=Gtk.StringList.new(labels), enable_search=True)
        self.action_row.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        idx = next((i for i, a in enumerate(self.actions) if a is not None and a.name == name), 0)
        self.action_row.set_selected(idx)
        self.action_row.connect("notify::selected", lambda *_: self._sync_arg())
        g.add(self.action_row)
        self.arg_row = Adw.EntryRow(title=_("Argument"), text=arg, use_markup=True)
        g.add(self.arg_row)
        page.add(g)

        # --- options
        g = Adw.PreferencesGroup(title=_("Options"))
        self.repeat = Adw.SwitchRow(title=_("Repeat while held"), active=bool(self.opts["repeat"]))
        self.locked = Adw.SwitchRow(title=_("Also on the lock screen"), active=bool(self.opts["allow_when_locked"]))
        self.inhibited = Adw.SwitchRow(title=_("Also while shortcuts are inhibited"),
                                       active=bool(self.opts["allow_when_inhibited"]))
        self.cooldown = Adw.SpinRow.new_with_range(0, 3_600_000, 50)
        self.cooldown.set_title(_("Cooldown (ms)"))
        self.cooldown.set_value(float(self.opts["cooldown_ms"]))
        self.submap = Adw.EntryRow(title=_("Submap"), text=str(self.opts["submap"]))
        for w, heading in ((self.repeat, "Repeat"), (self.locked, "Allow when locked"),
                           (self.inhibited, "Keyboard shortcuts inhibition"), (self.cooldown, "Cooldown"),
                           (self.submap, "Submaps")):
            w.add_suffix(doc_button(ctx, section_url("keybinds", heading), heading))
            g.add(w)
        page.add(g)

        if key:
            g = Adw.PreferencesGroup()
            delete = Adw.ButtonRow(title=_("Delete keybind"))
            delete.add_css_class("destructive-action")
            delete.connect("activated", lambda *_: self._delete())
            g.add(delete)
            page.add(g)

        self._sync_arg()
        self._check_conflict()
        # the key first (not "Cancel", the first button), Enter in it applies
        self.set_default_widget(save)
        self.combo.set_activates_default(True)
        self.set_focus(self.combo)

    # ----------------------------------------------------------------- logic

    def _current_action(self):
        idx = self.action_row.get_selected()
        return self.actions[idx] if 0 <= idx < len(self.actions) else None

    def _sync_arg(self):
        a = self._current_action()
        takes = bool(a and a.takes_arg)
        self.arg_row.set_visible(takes)
        if a and takes:
            self.arg_row.set_title(esc(_("Argument {spec}").format(spec=a.arg)
                                       + (" " + _("(optional)") if not a.arg_required else "")))

    def _check_conflict(self):
        combo = self.combo.get_text().strip()
        mod = mod_key(self.ctx)
        norm = normalize_combo(combo, mod) if combo else ""
        cfg = self.ctx.cfg
        sources = bind_sources(cfg)
        target = self.tf or cfg.write_file(("keybinds", combo))
        here = _label(cfg, target)
        overridden = overridden_binds(cfg)
        others = [((label, k), v) for label, binds in sources for k, v in binds.items()
                  if norm and normalize_combo(k, mod) == norm and not (label == here and k == self.key)
                  and (label, k) not in overridden]
        if others:
            ref, value = others[0]
            action, _opts = parse_bind(value)
            # the same key in a file applied earlier: this one replaces it
            order = [_label(cfg, f) for f in cfg.apply_order()]
            replaces = ref[1] == combo and ref[0] != here and order.index(ref[0]) < order.index(here)
            text = _("Replaces {key} → {action}") if replaces else _("Already used: {key} → {action}")
            self.conflict_row.set_title(esc(text.format(key=describe_ref(ref, here), action=action)))
        self.conflict_row.set_visible(bool(others))

    def _save(self):
        combo = self.combo.get_text().strip()
        a = self._current_action()
        if not split_submap(combo)[1] or (a is None and not self.no_action):
            self.ctx.toast(_("Enter a key and an action"))
            return
        arg = self.arg_row.get_text().strip() if a is not None and a.takes_arg else ""
        if a is not None and a.arg_required and not arg:
            self.ctx.toast(_("The action {action} needs an argument {spec}").format(action=a.name, spec=a.arg))
            return
        action = "" if a is None else f"{a.name} {arg}" if arg else a.name
        opts = {
            "repeat": self.repeat.get_active(),
            "allow_when_locked": self.locked.get_active(),
            "allow_when_inhibited": self.inhibited.get_active(),
            "cooldown_ms": int(self.cooldown.get_value()),
            "submap": self.submap.get_text().strip(),
        }
        tf = self.tf or self.ctx.cfg.write_file(("keybinds", combo))
        binds = tf.get(("keybinds",)) or {}
        value = edited_bind(binds.get(self.key) if self.key else None, action, opts)
        if combo != self.key and combo in binds:
            self.ctx.toast(_("{key} already exists – edit it there or delete it first").format(key=combo))
            return
        later = self.ctx.cfg.shadowing(tf, ("keybinds", combo))
        if combo != self.key and later is not None:
            self.ctx.toast(_("{key} is already set in {file}, which Umbriel applies later").format(
                key=combo, file=later.path.name))
            return

        def do():
            if self.key and self.key in binds:
                tf.rename(("keybinds", self.key), combo, value)
            else:
                tf.set(("keybinds", combo), value)

        try:
            self.ctx.edit(tf, do)
        except KeyError as exc:
            self.ctx.toast(str(exc))
            return
        self.close()
        self.on_done()

    def _delete(self):
        self.ctx.delete(self.tf, ("keybinds", self.key), prune=False)
        self.close()
        self.on_done()
