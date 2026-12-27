"""Schema-driven preference rows.

``option_row()`` returns a libadwaita row for any schema option. Rows show the
default when a key is unset, write on change, and offer a reset button that
removes the key again so Umbriel's default applies.
"""

from __future__ import annotations

import locale
import os
from collections.abc import Callable
from typing import NamedTuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk, Pango  # noqa: E402

from . import a11y, migrate, restart, runtime_overrides, search, shaders  # noqa: E402
from .config import TomlFile, parse_literal, text_or_list_shown, text_or_list_value, toml_literal  # noqa: E402
from .context import AppContext  # noqa: E402
from .diagnostics import Located, RowKey, count_label, render_path, short_location, split_by_row  # noqa: E402
from .i18n import _  # noqa: E402
from .schema import MAX_DIGITS, Option, format_number, humanize  # noqa: E402

_MISSING = object()
BUILTIN_CURVES = ("linear", "ease", "easeout", "snappy", "bounce", "elastic")
INT_LIMIT = 2_147_483_647


def esc(text: str) -> str:
    return GLib.markup_escape_text(str(text))


# --------------------------------------------------------------------------- small widgets


def precise_digits(row: Adw.SpinRow, min_digits: int) -> None:
    """Let a float spin row keep up to MAX_DIGITS decimals.

    GtkSpinButton rounds the value to its ``digits`` whenever it re-reads its
    text and refuses typed decimals beyond them, so a fixed 2 would turn 0.125
    into 0.13. The row keeps MAX_DIGITS and only the display drops trailing
    zeros (never below *min_digits*). The text uses the locale's decimal
    separator, as GTK only accepts that one when parsing.
    """
    row.set_digits(MAX_DIGITS)

    def output(r):
        point = locale.localeconv()["decimal_point"] or "."
        r.set_text(format_number(r.get_value(), min_digits).replace(".", point))
        return True

    row.connect("output", output)


def doc_button(ctx: AppContext, url: str | None, what: str = "") -> Gtk.Button:
    """The round (?) button that opens the Umbriel documentation."""
    btn = Gtk.Button(label="?", valign=Gtk.Align.CENTER, css_classes=["doc-link"])
    # the "?" is a glyph: a screen reader would say "question mark"
    a11y.label(btn, _("Open the Umbriel documentation") + (f" – {what}" if what else ""))
    if url:
        btn.set_tooltip_text(_("Open the Umbriel documentation") + (f" – {what}" if what else "") + f"\n{url}")
        btn.connect("clicked", lambda *_: ctx.open_uri(url))
    else:
        btn.add_css_class("missing")
        btn.set_sensitive(False)
    return btn


def option_doc_url(ctx: AppContext, opt: Option) -> str:
    return ctx.docs.url(opt.path) or ctx.docs.page_url(opt.path)


def icon_button(icon: str, tooltip: str, callback: Callable, *, flat: bool = True, label: str | None = None) -> Gtk.Button:
    """A button showing only ``icon``; ``label`` (by default the tooltip) is what a screen reader says."""
    btn = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    a11y.label(btn, label or tooltip)
    if flat:
        btn.add_css_class("flat")
    btn.connect("clicked", lambda *_: callback())
    return btn


def append_suffix(row: Adw.ActionRow | Adw.ExpanderRow, widget: Gtk.Widget) -> None:
    """Add ``widget`` after the row's other suffixes.

    ``Adw.ExpanderRow.add_suffix`` puts each new suffix in front of the earlier
    ones, ``Adw.ActionRow.add_suffix`` after them; with this both rows show
    their suffixes in the order they were added."""
    row.add_suffix(widget)
    box = widget.get_parent()
    if isinstance(row, Adw.ExpanderRow) and isinstance(box, Gtk.Box) and box.get_last_child() is not widget:
        box.reorder_child_after(widget, box.get_last_child())


WIDE_DIALOG = 560  # px: lists, details and findings stay readable
DIALOG_MARGIN = 48  # px left free around a dialog in a narrow window


def wide_dialog_width(window_width: int, width: int = WIDE_DIALOG) -> int | None:
    """The width to ask for a dialog with lists or details in a window ``window_width`` wide;
    None when the window is too narrow for more than the dialog's own width."""
    fits = min(width, window_width - DIALOG_MARGIN) if window_width > 0 else width
    return fits if fits > 344 else None


def present_wide(dlg: Adw.AlertDialog, parent: Gtk.Widget, width: int = WIDE_DIALOG) -> None:
    """Present ``dlg`` wide enough for its details. ``prefer_wide_layout`` alone keeps an
    Adw.AlertDialog at 344 px (and it ignores ``content_width``); only a size request makes it
    wider, never wider than the window leaves room for."""
    dlg.set_prefer_wide_layout(True)
    root = parent.get_root() if parent is not None else None
    w = wide_dialog_width(root.get_width() if root is not None else 0, width)
    if w is not None:
        dlg.set_size_request(w, -1)
    dlg.present(parent)


def full_labels(row: Adw.ComboRow) -> Adw.ComboRow:
    """Show the entries of ``row`` in full: its default factory cuts long ones off
    ("2560×1440 @ 143.973 Hz (aktuell, bev…"); these wrap instead when space is short,
    between words only (never "Autom-atisch": the longest word sets the narrowest width).

    The factory is used for the chosen entry in the row as well as for the list."""
    factory = Gtk.SignalListItemFactory()

    def setup(_f, item):
        item.set_child(Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD))

    def bind(_f, item):
        item.get_child().set_label(item.get_item().get_string())

    factory.connect("setup", setup)
    factory.connect("bind", bind)
    row.set_factory(factory)
    return row


class SuggestButton(Gtk.MenuButton):
    """A drop-down button offering values (with optional descriptions)."""

    def __init__(self, items: Callable[[], list[tuple[str, str]]], on_pick: Callable[[str], None]):
        super().__init__(icon_name="pan-down-symbolic", valign=Gtk.Align.CENTER, tooltip_text=_("Suggestions"))
        a11y.label(self, _("Suggestions"))
        self.add_css_class("flat")
        self._items = items
        self._on_pick = on_pick
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._search = Gtk.SearchEntry(placeholder_text=_("Search…"))
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class("navigation-sidebar")
        self._list.connect("row-activated", self._activated)
        scroller = Gtk.ScrolledWindow(min_content_height=60, max_content_height=360, propagate_natural_height=True,
                                      min_content_width=320, propagate_natural_width=True)
        scroller.set_child(self._list)
        box.append(self._search)
        box.append(scroller)
        pop.set_child(box)
        self.set_popover(pop)
        self._search.connect("search-changed", lambda *_: self._list.invalidate_filter())
        self._list.set_filter_func(self._filter)
        pop.connect("show", lambda *_: self._populate())

    def _populate(self):
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        for value, desc in self._items():
            row = Gtk.ListBoxRow()
            row.value = value
            row.haystack = f"{value} {desc}"
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=2, margin_bottom=2)
            lbl = Gtk.Label(label=value, xalign=0, ellipsize=Pango.EllipsizeMode.END)
            vb.append(lbl)
            if desc:
                d = Gtk.Label(label=desc, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=50)
                d.add_css_class("dim-label")
                d.add_css_class("caption")
                vb.append(d)
            row.set_child(vb)
            self._list.append(row)
        self._search.set_text("")
        self._search.grab_focus()

    def _filter(self, row) -> bool:
        return search.matches(self._search.get_text(), row.haystack)

    def _activated(self, _lb, row):
        self.get_popover().popdown()
        self._on_pick(row.value)


def rgba_from_string(text: str) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    if not rgba.parse(text or "#00000000"):
        rgba.parse("#000000")
    return rgba


def rgba_to_string(rgba: Gdk.RGBA) -> str:
    def c(v: float) -> str:
        return f"{max(0, min(255, round(v * 255))):02X}"

    return f"#{c(rgba.red)}{c(rgba.green)}{c(rgba.blue)}{c(rgba.alpha)}"


# --------------------------------------------------------------------------- suggestions


def suggestions(ctx: AppContext, opt: Option) -> list[tuple[str, str]] | None:
    fmt = opt.format
    if fmt == "effect":
        kind, pools, off = shaders.kind_for_option(opt.path)
        names = shaders.suggestions_for(ctx.cfg, kind, pools=pools, off=off)
        kinds = {**shaders.preset_names(ctx.cfg), **shaders.pool_names(ctx.cfg)}
        return [(n, _("suppress") if n == "off" else kinds.get(n, "")) for n in names]
    if fmt == "curve":
        out = [(c, _("built-in")) for c in BUILTIN_CURVES]
        for f in ctx.cfg.files:
            out += [(n, _("Bézier")) for n in (f.get(("animation", "beziers")) or {})]
            out += [(n, _("Spring")) for n in (f.get(("animation", "springs")) or {})]
        out.append(("spring:1.0,800", _("Spring: damping, stiffness")))
        out.append(("0.05,0.9,0.1,1.0", _("Bézier curve")))
        return out
    if fmt == "action":
        return [(a.name + (" " if a.takes_arg else ""), a.description) for a in ctx.actions]
    if opt.values:
        return [(v, "") for v in opt.values]
    if fmt == "output_mode":
        from . import umbriel

        out = []
        for o in umbriel.outputs():
            out += [(m.config_string(), f"{o.name}: {m.label()}") for m in o.modes]
        return out
    return None


# --------------------------------------------------------------------------- option rows


class OptionBinding:
    """Where an option row reads and writes its value."""

    def __init__(self, ctx: AppContext, opt: Option, path: tuple, tf: TomlFile | None = None):
        self.ctx, self.opt, self.path = ctx, opt, path
        # without a given file: the one Umbriel takes the value from when it can be
        # edited (the main file or an unlocked include), else the main file
        self.tf = tf or ctx.cfg.write_file(path)
        # Umbriel applies the main file last, so its value wins. Only a key the
        # main file leaves out comes from an include: unless that file is unlocked,
        # the row is locked (``foreign``). A row of an included file whose key a
        # later file sets again is ``shadowed`` by it.
        self.foreign: TomlFile | None = None
        self.shadowed: TomlFile | None = None
        self.on_change: Callable[[], None] | None = None  # the row's hints follow each edit
        if any(isinstance(seg, int) for seg in path):
            return  # an entry of a rule list belongs to its file; another file's entry 0 is another entry
        winner = ctx.cfg.winner(path)
        if self.tf is ctx.cfg.main and not self.tf.has(path):
            self.foreign = winner
        elif winner is not None and winner is not self.tf and self.tf.has(path):
            self.shadowed = winner

    @property
    def is_set(self) -> bool:
        return self.tf.has(self.path)

    def value(self, default=_MISSING):
        if self.tf.has(self.path):
            return self.tf.get(self.path)
        if self.foreign is not None:
            return self.ctx.cfg.effective(self.path)
        if default is not _MISSING:
            return default
        return self.opt.default if self.opt.has_default else None

    def set(self, value) -> None:
        self.ctx.set(self.tf, self.path, value)
        self._changed()

    def reset(self) -> None:
        self.ctx.delete(self.tf, self.path)
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()


class RowHint(NamedTuple):
    """A note on an option row: a line in the subtitle and an icon next to the controls,
    optionally with a button (``action``: label, tooltip, callback) and further
    buttons (``more``: the same, each shown as its own button).

    Without ``action_icon`` the action button carries the hint's icon; with it
    the hint's icon stands on its own and the button shows ``action_icon``
    (a lock is a state, not what "Edit" does)."""

    icon: str
    text: str
    css: str = "dim-label"
    action: tuple[str, str, Callable[[], None]] | None = None
    more: tuple[tuple[str, str, str, Callable[[], None]], ...] = ()  # (icon, label, tooltip, callback)
    action_icon: str | None = None


DIAGNOSTIC_ICONS = {"error": "dialog-error-symbolic", "warning": "dialog-warning-symbolic"}


def diagnostic_text(item: Located, row_file: str | None = None) -> str:
    """Umbriel's message; the file and line when it is not the file the row edits."""
    d = item.diag
    if d.file and (row_file is None or os.path.realpath(d.file) != os.path.realpath(row_file)):
        where = os.path.basename(d.file)
        if d.line:
            return _("{message} (in {file}, line {line})").format(message=d.message, file=where, line=d.line)
        return _("{message} (in {file})").format(message=d.message, file=where)
    return d.message


def diagnostic_hint(item: Located, row_file: str | None = None) -> RowHint:
    kind = "error" if item.is_error else "warning"
    text = diagnostic_text(item, row_file)
    if note := migrate.note_for(item):
        text = f"{text}\n{note}"
    return RowHint(DIAGNOSTIC_ICONS[kind], text, kind)


MIGRATE_ICON = "emblem-synchronizing-symbolic"


MIGRATE_LABEL_MAX = 16  # a longer target goes into the tooltip: the button would squeeze the row's title


def migration_action(ctx: AppContext, fix: migrate.Fix) -> tuple[str, str, Callable[[], None]]:
    """The "Switch to …" button of a finding about an old spelling: label, tooltip, callback.
    With a long target the label is just "Switch" and the tooltip starts with the whole of it."""
    if len(fix.target) <= MIGRATE_LABEL_MAX:
        return fix.label, fix.explanation, lambda: ctx.migrate(fix)
    return _("Switch"), f"{fix.label}\n{fix.explanation}", lambda: ctx.migrate(fix)


def finding_hint(ctx: AppContext, item: Located, row_file: str | None = None) -> RowHint:
    """A finding on its row; for a setting older Umbriel versions spelled differently,
    with "Switch to …" (see :mod:`umbrielmod.migrate`)."""
    hint = diagnostic_hint(item, row_file)
    fix = ctx.migration_for(item)
    if fix is None:
        return hint
    return hint._replace(action=migration_action(ctx, fix), action_icon=MIGRATE_ICON)


def default_hint(b: OptionBinding) -> RowHint | None:
    """An unset option whose default Umbriel changed: what it was before."""
    if b.is_set or b.foreign is not None:
        return None
    found = migrate.default_change(b.opt)
    if found is None:
        return None
    old, change = found
    text = _("Umbriel changed the default: now {new}, before {old}").format(
        new=_fmt(b.opt.default), old=_fmt(old))
    return RowHint("dialog-information-symbolic", text)


OVERRIDE_ICON = "appointment-soon-symbolic"


def override_hint(ctx: AppContext, path: tuple, key: tuple, value) -> RowHint:
    """A runtime override (`umbriel config set`) that wins over the row's value, with "Unset"."""
    if tuple(str(s) for s in path) == key:
        text = _("Temporary: {value}").format(value=runtime_overrides.display_value(value))
    else:  # an overridden rule list covers the options of its entries
        text = _("Temporary ({key})").format(key=runtime_overrides.dotted(key))
    return RowHint(OVERRIDE_ICON, text, "accent",
                   (_("Unset"), _("Set with “umbriel config set”, applies until Umbriel exits. Click to unset."),
                    lambda: ctx.unset_overrides([key])))


TRY_ICON = "media-playback-start-symbolic"


def try_hint(ctx: AppContext, b: OptionBinding) -> RowHint | None:
    """An edited value that is not saved yet, with "Try": it goes to the running
    compositor at once (`umbriel config set`), the file stays as it is."""
    if b.foreign is not None or not b.is_set or not ctx.live or not runtime_overrides.can_try(b.path):
        return None
    value = b.value()
    if not runtime_overrides.untried(ctx.overrides, b.path, value, b.tf.saved(b.path, _MISSING)):
        return None
    return RowHint(TRY_ICON, _("Not saved yet"), "accent",
                   (_("Try"), _("Apply this value to the running Umbriel now, without saving it. "
                                "It stays until you unset it or Umbriel exits."),
                    lambda: ctx.try_value(b.path, b.value())))


LOCKED_ICON = "changes-prevent-symbolic"
EDIT_ICON = "document-edit-symbolic"
SET_HERE_ICON = "edit-copy-symbolic"  # it copies the value into the main file


def origin_hint(ctx: AppContext, b: OptionBinding, on_override: Callable[[], None] | None = None) -> RowHint | None:
    """Where a value the row cannot change comes from: "Set in noctalia.toml" with "Edit"
    (its line in the raw editor) and, for a locked row, "Set here" (copy the value
    into the main file, which Umbriel applies last)."""
    if b.foreign is not None:
        tf, text = b.foreign, _("Set in {file}").format(file=b.foreign.path.name)
        why = _("Included files are applied first and the main file last: "
                "a value set in the main file overrides this one.")
    elif b.shadowed is not None:
        tf, text = b.shadowed, _("Overridden by {file}").format(file=b.shadowed.path.name)
        why = _("Umbriel uses the value from that file, which is applied later.")
    elif b.tf is not ctx.cfg.main and ctx.cfg.is_unlocked(b.tf) and b.is_set:
        tf, text = b.tf, _("In {file}").format(file=b.tf.path.name)
        why = _("Changes are written to that file.")
    else:
        return None
    tooltip = _("Edit {file} in the raw editor").format(file=tf.path) + f"\n{why}"
    more = ()
    if b.foreign is not None and on_override is not None:
        more = ((SET_HERE_ICON, _("Set here"),
                 _("Copy the value into {file} and edit it there; the include stays as it is.").format(
                     file=ctx.cfg.main.path.name), on_override),)
    if b.foreign is not None:
        blocker = ctx.cfg.unlock_blocker(b.foreign)
        if blocker is None:
            more += ((UNLOCK_ICON, _("Unlock"), unlock_tooltip(b.foreign), lambda: unlock_later(ctx, tf)),)
        else:
            tooltip += "\n" + _("{file} cannot be edited in UmbrielMod. {reason}").format(
                file=tf.path.name, reason=blocker)
    return RowHint(LOCKED_ICON if b.foreign is not None else "dialog-information-symbolic", text, "origin-hint",
                   (_("Edit"), tooltip, lambda: ctx.show_location(str(tf.real_path), b.path)), more,
                   action_icon=EDIT_ICON)


UNLOCK_ICON = "changes-allow-symbolic"


def unlock_tooltip(tf: TomlFile) -> str:
    return _("Edit {file} in UmbrielMod: its values are then changed in that file.").format(file=tf.path.name)


def unlock_later(ctx: AppContext, tf: TomlFile) -> None:
    """Unlock ``tf`` once the click is over (the pages are rebuilt, this button with them)."""
    GLib.idle_add(lambda: ctx.set_unlocked(tf, True) and False)


def unlock_button(ctx: AppContext, tf: TomlFile) -> Gtk.Button | None:
    """"Unlock" for a read-only entry of an included file; None when it can never be edited."""
    if ctx.cfg.unlock_blocker(tf) is not None:
        return None
    btn = Gtk.Button(child=Adw.ButtonContent(icon_name=UNLOCK_ICON, label=_("Unlock")), valign=Gtk.Align.CENTER,
                     css_classes=["flat"], tooltip_text=unlock_tooltip(tf))
    btn.connect("clicked", lambda *_a: unlock_later(ctx, tf))
    return btn


class TargetGroup(Adw.PreferencesGroup):
    """"New entries in": the file new entries of a page's sections are written to.
    Shown only when an included file is unlocked (otherwise it is the main file)."""

    def __init__(self, ctx: AppContext, sections):
        super().__init__()
        self.ctx, self.sections = ctx, tuple(sections)
        self.row = Adw.ComboRow(title=_("New entries in"), use_markup=False)
        self.add(self.row)
        self._files: list = []
        self._loading = False
        self.row.connect("notify::selected", self._picked)
        self.update()

    def update(self) -> None:
        cfg = self.ctx.cfg
        self._files = cfg.editable_files()
        self._files.sort(key=lambda f: f is not cfg.main)  # the main file first
        self.set_visible(len(self._files) > 1)
        chosen = {cfg.chosen_entry_file(s) for s in self.sections}
        names = [cfg.new_entry_file(s, picked=False).path.name for s in self.sections]
        auto = _("Automatic ({file})").format(file=", ".join(dict.fromkeys(names)))
        self._loading = True
        self.row.set_model(Gtk.StringList.new([auto] + [f.path.name for f in self._files]))
        only = chosen.pop() if len(chosen) == 1 else None
        self.row.set_selected(self._files.index(only) + 1 if only in self._files else 0)
        self._loading = False
        note = ""
        if set(self.sections) & {"window_rule", "layer_rule"} and any(
                cfg.new_entry_file(s) is not cfg.main for s in self.sections):
            note = _("Rules of an included file apply before those of {file}.").format(file=cfg.main.path.name)
        self.row.set_subtitle(esc(note))

    def _picked(self, *_args) -> None:
        if self._loading:
            return
        idx = self.row.get_selected()
        tf = self._files[idx - 1] if 0 < idx <= len(self._files) else None
        for section in self.sections:
            self.ctx.cfg.set_entry_target(section, tf)
        GLib.idle_add(lambda: self.ctx.reload_pages() and False)


def override_in_main(ctx: AppContext, b: OptionBinding) -> None:
    """Write the value a locked row shows into the main file; from then on it wins there."""
    if b.foreign is None:
        return
    ctx.set(ctx.cfg.main, b.path, ctx.cfg.effective(b.path))


def row_hints(ctx: AppContext, b: OptionBinding, on_override: Callable[[], None] | None = None) -> list[RowHint]:
    """Notes shown on an option row: where a locked value comes from, Umbriel's
    findings for its key, a runtime override, an unsaved value to try, then the
    restart note."""
    row_file = str(b.tf.real_path)
    hints = [h for h in (origin_hint(ctx, b, on_override),) if h is not None]
    hints += [finding_hint(ctx, it, row_file) for it in ctx.diagnostics.for_option(b.path, row_file)]
    if (changed := default_hint(b)) is not None:
        hints.append(changed)
    if (found := ctx.override_for(b.path)) is not None:
        hints.append(override_hint(ctx, b.path, *found))
    if (trying := try_hint(ctx, b)) is not None:
        hints.append(trying)
    if restart.needs_restart(b.opt.path):
        hints.append(RowHint("view-refresh-symbolic", _("Takes effect after restarting Umbriel")))
    return hints


def _hint_lines(hints: list[RowHint]) -> list[str]:
    return ["<small>" + esc(h.text) + "</small>" for h in hints]


def _hint_icon(h: RowHint) -> Gtk.Image:
    icon = Gtk.Image(icon_name=h.icon, valign=Gtk.Align.CENTER, tooltip_text=h.text, css_classes=[h.css, "row-hint"])
    icon.update_property([Gtk.AccessibleProperty.LABEL], [h.text])
    return icon


def _hint_button(h: RowHint) -> Gtk.Button:
    """A hint with an action is one button: its icon and a short label (the hint text in the tooltip)."""
    label, tooltip, callback = h.action
    btn = Gtk.Button(child=Adw.ButtonContent(icon_name=h.action_icon or h.icon, label=label), valign=Gtk.Align.CENTER,
                     tooltip_text=f"{h.text}\n{tooltip}", css_classes=["flat", h.css, "row-hint-action"])
    btn.update_property([Gtk.AccessibleProperty.LABEL], [f"{label}: {h.text}"])
    btn.connect("clicked", lambda *_a: callback())
    return btn


def _more_button(h: RowHint, icon: str, label: str, tooltip: str, callback: Callable[[], None]) -> Gtk.Button:
    btn = Gtk.Button(child=Adw.ButtonContent(icon_name=icon, label=label), valign=Gtk.Align.CENTER,
                     tooltip_text=tooltip, css_classes=["flat", "row-hint-action"])
    btn.update_property([Gtk.AccessibleProperty.LABEL], [f"{label}: {h.text}"])
    btn.connect("clicked", lambda *_a: callback())
    return btn


def _add_hint_icons(row: Adw.ActionRow | Adw.ExpanderRow, hints: list[RowHint]) -> Gtk.Box:
    """The hint icons (and buttons), in a box of their own so they can be replaced later."""
    box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
    _set_hint_icons(box, hints)
    append_suffix(row, box)
    return box


def _set_hint_icons(box: Gtk.Box, hints: list[RowHint]) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)
    for h in hints:
        if h.action is None or h.action_icon is not None:
            box.append(_hint_icon(h))
        if h.action is not None:
            box.append(_hint_button(h))
        for more in h.more:
            box.append(_more_button(h, *more))
    box.set_visible(bool(hints))


def add_try_menu(ctx: AppContext, row: Gtk.Widget, b: OptionBinding) -> None:
    """Context menu (right click, long press, Shift+F10 or the Menu key) with
    "Try temporarily": the row's value goes to the running compositor only
    (`umbriel config set`), the file stays as it is."""
    if b.foreign is not None or not ctx.live or not runtime_overrides.can_try(b.path):
        return
    group = Gio.SimpleActionGroup()
    act = Gio.SimpleAction.new("try", None)
    act.connect("activate", lambda *_a: ctx.try_value(b.path, b.value()))
    group.add_action(act)
    row.insert_action_group("option", group)
    menu = Gio.Menu()
    menu.append(_("Try temporarily"), "option.try")

    def popup(x: float | None = None, y: float | None = None) -> Gtk.PopoverMenu:
        act.set_enabled(b.is_set)  # an unset key holds what the running compositor has anyway
        pop = Gtk.PopoverMenu.new_from_model(menu)
        pop.set_parent(row)
        if x is not None and y is not None:
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            pop.set_pointing_to(rect)
        # a popover is no child a row expects; it leaves the row once it is closed
        pop.connect("closed", lambda p: GLib.idle_add(lambda: p.unparent() or False))
        pop.popup()
        return pop

    def clicked(gesture, _n, x, y) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        popup(x, y)

    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
    click.connect("pressed", clicked)
    row.add_controller(click)
    press = Gtk.GestureLongPress(touch_only=True)
    press.connect("pressed", lambda _g, x, y: popup(x, y))
    row.add_controller(press)
    keys = Gtk.ShortcutController()
    keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Shift>F10|Menu"),
                                       Gtk.CallbackAction.new(lambda *_a: popup() is not None)))
    row.add_controller(keys)
    row.try_menu, row.try_action = popup, act  # (also for tests)


def _bind_row(row: Gtk.Widget, b: OptionBinding, update: Callable[[], None]) -> None:
    """Remember what a row edits, so diagnostics can find and update it."""
    row.option_path = tuple(b.path)
    row.option_file = str(b.tf.real_path)
    row.option_binding = b
    row.update_hints = update


# --------------------------------------------------------------------------- diagnostics in a page


def descendants(widget: Gtk.Widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()


def update_diagnostics(ctx: AppContext, root: Gtk.Widget) -> None:
    """Show the current ``ctx.diagnostics`` on the option rows and entry markers below ``root``."""
    for w in list(descendants(root)):
        update = getattr(w, "update_hints", None)
        if update is not None:
            update()
        elif getattr(w, "diag_prefix", None) is not None:
            _update_marker(ctx, w)


def mark_entry(ctx: AppContext, row: Adw.ExpanderRow | Adw.ActionRow, prefix: tuple, tf: TomlFile) -> None:
    """A collapsed entry (a window rule, a map entry) shows when keys inside it have findings.

    Call it before adding the row's buttons. Every row orders its suffixes the same
    way: what it reports (hints, findings) first, then what it does (edit, move,
    duplicate), then delete, then where it leads (documentation, the arrow)."""
    row.diag_prefix = tuple(prefix)
    row.diag_file = str(tf.real_path)
    row.diag_marker = Gtk.Box(valign=Gtk.Align.CENTER, visible=False)
    append_suffix(row, row.diag_marker)  # an empty box now, so it keeps its place among the suffixes
    _update_marker(ctx, row)


def _update_marker(ctx: AppContext, row) -> None:
    items = ctx.diagnostics.under(row.diag_prefix, row.diag_file)
    box = row.diag_marker
    hints = []
    if items:
        n, kind = count_label(items)
        text = "\n".join(diagnostic_hint(it, row.diag_file).text for it in items)
        hints = [RowHint(DIAGNOSTIC_ICONS[kind], text, kind)]
        fixes = migrate.unique(f for it in items if (f := ctx.migration_for(it)) is not None)
        if len(fixes) == 1:  # the entry's only old spelling: switch it right here
            hints = [hints[0]._replace(action=migration_action(ctx, fixes[0]), action_icon=MIGRATE_ICON)]
    _set_hint_icons(box, hints)


def find_option_row(root: Gtk.Widget, path: tuple, file: str | None = None) -> Gtk.Widget | None:
    """The row below ``root`` that edits ``path`` (in ``file`` when keys are counted per file)."""
    path = tuple(path)
    fallback = None
    for w in descendants(root):
        if getattr(w, "option_path", None) != path:
            continue
        if file is None or os.path.realpath(w.option_file) == os.path.realpath(file):
            return w
        fallback = fallback or w
    if any(isinstance(seg, int) for seg in path):
        return None  # an entry of another file
    return fallback


def reveal_row(row: Gtk.Widget) -> None:
    """Open the entries around a row, scroll to it and focus it."""
    parent = row.get_parent()
    while parent is not None:
        if isinstance(parent, Adw.ExpanderRow):
            parent.set_expanded(True)
        parent = parent.get_parent()
    row.add_css_class("diag-target")
    GLib.timeout_add(1500, lambda: row.remove_css_class("diag-target") or False)

    tries = [0]

    def scroll() -> bool:  # once the page and the opened entries have their size
        viewport = row.get_ancestor(Gtk.Viewport)
        if viewport is None or viewport.get_child() is None:
            row.grab_focus()
            return False
        if not row.get_mapped() or row.get_height() == 0 or viewport.get_height() == 0:
            tries[0] += 1
            return tries[0] < 30
        row.grab_focus()
        ok, point = row.compute_point(viewport.get_child(), Graphene.Point())
        adj = viewport.get_vadjustment()
        if ok and adj is not None:  # the row near the top, a little of what comes before above it
            top = point.y - 48
            adj.set_value(max(adj.get_lower(), min(top, adj.get_upper() - adj.get_page_size())))
        return False

    GLib.timeout_add(50, scroll)


def diagnostic_row(item: Located, on_show: Callable[[Located], None] | None, base: str | None = None) -> Adw.ActionRow:
    """One finding: icon, message, ``file:line`` and a "Show" button."""
    kind = "error" if item.is_error else "warning"
    row = Adw.ActionRow(title=esc(item.diag.message), subtitle=esc(short_location(item.diag, base)),
                        title_lines=4, use_markup=True, css_classes=["diagnostic"])
    row.add_prefix(_hint_icon(RowHint(DIAGNOSTIC_ICONS[kind], _("Error") if item.is_error else _("Warning"), kind)))
    if on_show is not None and (item.diag.line or item.schema_path):
        btn = Gtk.Button(label=_("Show"), valign=Gtk.Align.CENTER,
                         tooltip_text=_("Go to the option or the line in the raw editor"))
        btn.connect("clicked", lambda *_a: on_show(item))
        row.add_suffix(btn)
    return row


def diagnostics_list(items: list[Located], on_show: Callable[[Located], None] | None,
                     base: str | None = None) -> Gtk.Widget:
    """A scrollable list of findings (for dialogs)."""
    box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
    for it in items:
        box.append(diagnostic_row(it, on_show, base))
    return Gtk.ScrolledWindow(child=box, min_content_height=80, max_content_height=360,
                              propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


def find_shown_row(root: Gtk.Widget, item: Located) -> Gtk.Widget | None:
    """The row below ``root`` that shows a finding: its option row or the marked entry around it."""
    if item.path is None:
        return None
    row = find_option_row(root, item.path, item.file)
    if row is not None:
        return row
    for w in descendants(root):
        prefix = getattr(w, "diag_prefix", None)
        if prefix is not None and item.path[:len(prefix)] == prefix and \
                (item.file is None or not any(isinstance(seg, int) for seg in prefix)
                 or os.path.realpath(item.file) == os.path.realpath(w.diag_file)):
            return w
    return None


def row_keys(root: Gtk.Widget) -> list[RowKey]:
    """The keys the option rows and entries below ``root`` stand for."""
    out = []
    for w in descendants(root):
        path = getattr(w, "option_path", None)
        file = getattr(w, "option_file", None)
        if path is None:
            path, file = getattr(w, "diag_prefix", None), getattr(w, "diag_file", None)
        if path is not None:
            out.append(RowKey(tuple(path), file))
    return out


REMOVE_ICON = "user-trash-symbolic"


def problem_row(ctx: AppContext, item: Located) -> Adw.ActionRow:
    """A finding without a row of its own: its message, severity, key and place, with
    "Edit" (its line in the raw editor) and, where that is safe, "Remove key"."""
    kind = "error" if item.is_error else "warning"
    severity = _("Error") if item.is_error else _("Warning")
    parts = [esc(severity)]
    if item.path is not None:
        parts.append(f"<tt>{esc(render_path(item.path))}</tt>")
    if where := short_location(item.diag, str(ctx.cfg.dir)):
        parts.append(esc(where))
    subtitle = " · ".join(parts)
    if note := migrate.note_for(item):
        subtitle += "\n" + esc(note)
    fix = ctx.migration_for(item)
    if fix is not None and len(fix.target) > MIGRATE_LABEL_MAX:  # the button says only "Switch"
        subtitle += "\n" + esc(fix.label)
    row = Adw.ActionRow(title=esc(item.diag.message), subtitle=subtitle, title_lines=4,
                        css_classes=["diagnostic"])
    row.add_prefix(_hint_icon(RowHint(DIAGNOSTIC_ICONS[kind], severity, kind)))
    row.item = item
    row.edit_button = row.remove_button = None
    if item.diag.file or item.path is not None:
        file = item.diag.file or str(ctx.cfg.main.path)
        btn = Gtk.Button(child=Adw.ButtonContent(icon_name=EDIT_ICON, label=_("Edit")), valign=Gtk.Align.CENTER,
                         css_classes=["flat"], tooltip_text=_("Edit {file} in the raw editor").format(file=file))
        btn.connect("clicked", lambda *_a: ctx.show_in_raw(item))
        row.add_suffix(btn)
        row.edit_button = btn
    row.migrate_button = None
    if fix is not None:
        label, tooltip, callback = migration_action(ctx, fix)
        btn = Gtk.Button(child=Adw.ButtonContent(icon_name=MIGRATE_ICON, label=label), valign=Gtk.Align.CENTER,
                         css_classes=["flat"], tooltip_text=tooltip)
        btn.connect("clicked", lambda *_a: callback())
        row.add_suffix(btn)
        row.migrate_button = btn
    tf = ctx.removable_key(item) if fix is None else None  # a fix that removes the key says why
    if tf is not None:
        btn = Gtk.Button(child=Adw.ButtonContent(icon_name=REMOVE_ICON, label=_("Remove key")),
                         valign=Gtk.Align.CENTER, css_classes=["flat"],
                         tooltip_text=_("Umbriel does not know this key and ignores it. Remove it from {file}; "
                                        "Undo brings it back.").format(file=tf.path.name))
        btn.connect("clicked", lambda *_a: ctx.remove_key(item))
        row.add_suffix(btn)
        row.remove_button = btn
    return row


class ProblemsGroup(Adw.PreferencesGroup):
    """The findings of a page's sections that no row on the page shows, so that every
    finding the page's badge counts can be found on the page. Hidden when there are none."""

    def __init__(self, ctx: AppContext, sections):
        super().__init__(title=_("Problems Umbriel reports"),
                         description=_("These entries have no field on this page. "
                                       "“Edit” opens them in the raw editor."),
                         visible=False)
        self.ctx = ctx
        self.sections = tuple(sections)
        self.rows: list[Adw.ActionRow] = []

    @property
    def items(self) -> list[Located]:
        return [r.item for r in self.rows]

    def update(self, root: Gtk.Widget) -> None:
        """List the findings of the sections that have no row below ``root``."""
        for r in self.rows:
            self.remove(r)
        self.rows.clear()
        _shown, unrowed = split_by_row(self.ctx.diagnostics.for_sections(self.sections), row_keys(root))
        for it in unrowed:
            row = problem_row(self.ctx, it)
            self.add(row)
            self.rows.append(row)
        self.set_visible(bool(unrowed))


def find_group(root: Gtk.Widget, schema_path: str) -> Gtk.Widget | None:
    """The group below ``root`` that edits a list, map or table (``schema_path`` attribute)."""
    return next((w for w in descendants(root) if getattr(w, "schema_path", None) == schema_path), None)


def find_entry_row(root: Gtk.Widget, path: tuple, file: str | None = None) -> Gtk.Widget | None:
    """The row below ``root`` for an entry of a list (``path`` ends with its index) or an option."""
    path = tuple(path)
    for w in descendants(root):
        found = getattr(w, "diag_prefix", None) or getattr(w, "option_path", None)
        where = getattr(w, "diag_file", None) or getattr(w, "option_file", None)
        if found == path and (not file or where is None or os.path.realpath(where) == os.path.realpath(file)):
            return w
    return None


def is_shown(widget: Gtk.Widget, root: Gtk.Widget | None = None) -> bool:
    """Whether ``widget`` and every parent up to ``root`` are visible (a filter may hide them)."""
    while widget is not None and widget is not root:
        if not widget.get_visible():
            return False
        widget = widget.get_parent()
    return True


def _subtitle(ctx: AppContext, b: OptionBinding, hints: list[RowHint]) -> str:
    desc = ctx.docs.describe(b.opt.path)
    parts = []
    if desc:
        parts.append(esc(desc))
    parts += _hint_lines(hints)
    if b.foreign is None and not b.is_set:
        if b.opt.has_default and b.opt.default not in ("", [], None):
            parts.append("<small>" + esc(_("Default: {value}").format(value=_fmt(b.opt.default))) + "</small>")
        elif not b.opt.has_default and b.opt.type in ("int", "float", "bool"):
            parts.append("<small>" + esc(_("Not set – Umbriel decides")) + "</small>")
    return "\n".join(parts)


def _fmt(value) -> str:
    if isinstance(value, str):
        return value
    return toml_literal(value)


def _tooltip(ctx: AppContext, b: OptionBinding) -> str:
    lines = [f"<tt>{esc('.'.join(str(p) for p in b.path))}</tt>  ({esc(b.opt.type)})"]
    if b.opt.min is not None or b.opt.max is not None:
        lines.append(_("Range: {min} – {max}").format(min=b.opt.min, max=b.opt.max))
    if b.opt.has_default:
        lines.append(esc(_("Default: {value}").format(value=_fmt(b.opt.default))))
    info = ctx.docs.options.get(b.opt.path, {})
    if info.get("inherited"):
        lines.append("<i>" + esc(_("Description taken from {path}").format(path=info["inherited"])) + "</i>")
    if b.foreign is None and runtime_overrides.can_try(b.path):
        lines.append("<small>" + esc(_("Right-click: try temporarily")) + "</small>")
    return "\n".join(lines)


def lock_row(row: Gtk.Widget, keep: list[Gtk.Widget]) -> None:
    """Make a row read-only but keep ``keep`` (hint buttons, the docs button) usable:
    an insensitive row would disable them as well."""
    kept = set()
    for w in keep:
        kept.add(w)
        kept.update(descendants(w))
    for w in descendants(row):
        if w not in kept and isinstance(w, (Gtk.Switch, Gtk.SpinButton, Gtk.Editable, Gtk.Button,
                                            Gtk.MenuButton, Gtk.ColorDialogButton, Gtk.DropDown)):
            w.set_sensitive(False)
    if isinstance(row, Adw.ActionRow):
        row.set_activatable(False)  # a switch or combo row would change its value on activation
    row.add_css_class("locked-row")
    row.locked = True


def _decorate(ctx: AppContext, row: Adw.PreferencesRow, b: OptionBinding, refresh: Callable[[], None],
              delete: Callable[[], None] | None = None, title: str = ""):
    """Add reset + docs buttons and common texts to a row.

    With ``delete`` (an entry of a map, which has no default to go back to) the
    row gets a delete button instead of the reset button; the reset button is
    still returned, but never shown."""
    row.set_tooltip_markup(_tooltip(ctx, b))
    on_override = (lambda: (override_in_main(ctx, b), refresh())) if b.foreign is not None else None
    hints = row_hints(ctx, b, on_override)

    def show_subtitle(hints: list[RowHint]) -> None:
        if isinstance(row, Adw.ActionRow):
            row.set_subtitle(_subtitle(ctx, b, hints))
            row.set_subtitle_lines(3 + len(hints))
            row.set_use_markup(True)

    show_subtitle(hints)
    reset = icon_button("edit-undo-symbolic", _("Reset to default (removes the key)"), lambda: (b.reset(), refresh()),
                        label=_("Reset to default"))
    reset.set_visible(b.is_set)
    docs = doc_button(ctx, option_doc_url(ctx, b.opt), b.opt.key)
    if isinstance(row, (Adw.ActionRow, Adw.ExpanderRow)):
        icons = _add_hint_icons(row, hints)

        def update() -> None:
            new = row_hints(ctx, b, on_override)
            show_subtitle(new)
            _set_hint_icons(icons, new)

        _bind_row(row, b, update)
        b.on_change = lambda: GLib.idle_add(lambda: update() or False)  # after the edit settles
        if delete is None:
            append_suffix(row, reset)
        elif b.foreign is None:
            append_suffix(row, icon_button("user-trash-symbolic", _("Delete entry"), delete,
                                           label=_("Delete {name}").format(name=title)))
        append_suffix(row, docs)
        if b.foreign is not None:  # every control is in place by now
            lock_row(row, [icons, docs])
    elif b.foreign is not None:
        row.set_sensitive(False)
    add_try_menu(ctx, row, b)
    return reset


def option_row(ctx: AppContext, opt: Option, path: tuple, tf: TomlFile | None = None,
               title: str | None = None, delete: Callable[[], None] | None = None) -> Gtk.Widget:
    """Build an editable row for ``opt`` stored at ``path``.

    ``delete``: the row is an entry of a map (an environment variable, say); it
    gets a delete button, and an emptied text is kept as an empty string."""
    return _Rebuildable(ctx, opt, path, tf, title, delete).row


class _Rebuildable:
    """Builds a row and swaps it for a fresh one after a reset."""

    def __init__(self, ctx, opt, path, tf, title, delete=None):
        self.ctx, self.opt, self.path, self.tf, self.title, self.delete = ctx, opt, path, tf, title, delete
        self.row = self._build()

    def _build(self):
        b = OptionBinding(self.ctx, self.opt, self.path, self.tf)
        return _make_row(self.ctx, b, self.title or humanize(self.opt.key), self.rebuild, self.delete)

    def rebuild(self):
        parent = self.row.get_parent()
        if not isinstance(parent, Gtk.ListBox):
            return
        idx = self.row.get_index()
        new = self._build()
        parent.remove(self.row)
        parent.insert(new, idx)
        self.row = new


def _make_row(ctx: AppContext, b: OptionBinding, title: str, rebuild: Callable[[], None],
              delete: Callable[[], None] | None = None) -> Adw.PreferencesRow:
    opt = b.opt
    t = opt.type
    if b.is_set or b.foreign is not None:
        val = b.value()
        if (t == "color" and not isinstance(val, str)
                or t == "string_array" and not (isinstance(val, list) and all(isinstance(v, str) for v in val))):
            t = "any"  # a wrong type in the file: shown as the TOML it is, to be corrected

    def refresh():
        GLib.idle_add(lambda: rebuild() and False)

    if t == "bool":
        row = Adw.SwitchRow(title=esc(title))
        row.set_active(bool(b.value()))
        reset = _decorate(ctx, row, b, refresh, delete, title)

        def on_bool(*_):
            b.set(row.get_active())
            reset.set_visible(True)

        row.connect("notify::active", on_bool)
        return row

    if t in ("int", "float") and not opt.has_default and not b.is_set and b.foreign is None:
        return _unset_number_row(ctx, b, title, refresh, delete)

    if t in ("int", "float"):
        lo = opt.min if opt.min is not None else -1e6
        hi = opt.max if opt.max is not None else 1e6
        lo, hi = max(lo, -INT_LIMIT), min(hi, INT_LIMIT)
        if t == "int":
            step, digits = 1, 0
        else:
            span = hi - lo
            step, digits = (0.01, 3) if span <= 2 else (0.05, 2) if span <= 20 else (1, 1)
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(esc(title))
        if t == "int":
            row.set_digits(0)
        else:
            precise_digits(row, digits)
        val = b.value()
        row.set_value(float(val) if isinstance(val, (int, float)) else max(lo, min(hi, 0)))
        reset = _decorate(ctx, row, b, refresh, delete, title)

        def on_num(*_):
            v = row.get_value()
            b.set(int(round(v)) if t == "int" else round(v, MAX_DIGITS))
            reset.set_visible(True)

        row.connect("notify::value", on_num)
        return row

    if t == "enum":
        default = opt.default if opt.has_default else None
        first = _("Default ({value})").format(value=default) if default is not None else _("Not set")
        items = [first, *opt.values]
        row = full_labels(Adw.ComboRow(title=esc(title), model=Gtk.StringList.new(items), use_markup=True))
        cur = b.tf.get(b.path) if b.is_set else (b.value() if b.foreign else None)
        row.set_selected(items.index(cur) if cur in items[1:] else 0)
        reset = _decorate(ctx, row, b, refresh, delete, title)
        reset.set_visible(False)  # the "Default" entry replaces the reset button

        def on_enum(*_):
            idx = row.get_selected()
            if idx == 0:
                if b.is_set:
                    b.reset()
            else:
                b.set(items[idx])

        row.connect("notify::selected", on_enum)
        return row

    if t == "color":
        row = Adw.ActionRow(title=esc(title))
        btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=True), valign=Gtk.Align.CENTER)
        if isinstance(inner := btn.get_first_child(), Gtk.Button):  # the part that takes the focus; it shows only a swatch
            a11y.label(inner, _("Choose colour for {option}").format(option=title))
        val = b.value()
        btn.set_rgba(rgba_from_string(val if isinstance(val, str) else "#00000000"))
        hexlbl = Gtk.Label(label=val or "—", ellipsize=Pango.EllipsizeMode.END, css_classes=["dim-label", "monospace"])
        row.add_suffix(hexlbl)
        row.add_suffix(btn)
        reset = _decorate(ctx, row, b, refresh, delete, title)

        def on_color(*_):
            s = rgba_to_string(btn.get_rgba())
            hexlbl.set_label(s)
            b.set(s)
            reset.set_visible(True)

        btn.connect("notify::rgba", on_color)
        return row

    if t == "string_array":
        return _string_list_row(ctx, b, title, refresh)

    # strings and everything else go through an entry; a regex (string or list of
    # strings) is shown and typed as it is, not as a TOML string with doubled backslashes
    text_or_list = t == "string_or_string_array"
    literal = t != "string" and not text_or_list
    row = Adw.ActionRow(title=esc(title))
    entry = Gtk.Entry(valign=Gtk.Align.CENTER, hexpand=True, width_chars=18)
    val = b.value()

    def shown(value) -> str:
        return text_or_list_shown(value) if text_or_list else toml_literal(value) if literal else _fmt(value)

    if b.is_set or b.foreign is not None:
        entry.set_text(shown(val))
    elif opt.has_default and opt.default not in ("", None):
        entry.set_placeholder_text(shown(opt.default))
    else:
        entry.set_placeholder_text(_("Not set"))
    if literal:
        entry.add_css_class("monospace")
        entry.set_tooltip_text(_("TOML value, e.g. \"text\", 1.5, [1, 2] or { a = 1 }"))
    elif text_or_list:
        entry.add_css_class("monospace")
        entry.set_tooltip_text(_("A regular expression as it is, without quotes, e.g. ^org\\.gnome\\.Nautilus$; "
                                 "several as a TOML list, e.g. [\"firefox\", \"chromium\"]"))
    row.add_suffix(entry)
    sugg = suggestions(ctx, opt)
    if sugg is not None:
        def pick(value: str):
            if literal:
                entry.set_text(toml_literal(value))
            else:
                entry.set_text(value)
            entry.grab_focus()
            entry.set_position(-1)

        row.add_suffix(SuggestButton(lambda: suggestions(ctx, opt) or [], pick))
    reset = _decorate(ctx, row, b, refresh, delete, title)

    def on_text(*_):
        text = entry.get_text()
        if text == "" and not (delete is not None and not literal):  # a map entry keeps an empty string
            if b.is_set:
                b.reset()
                reset.set_visible(False)
            entry.remove_css_class("error")
            return
        if literal:
            try:
                value = parse_literal(text)
            except ValueError:
                entry.add_css_class("error")
                return
        elif text_or_list:
            value = text_or_list_value(text)
        else:
            value = text
        entry.remove_css_class("error")
        b.set(value)
        reset.set_visible(True)

    entry.connect("changed", on_text)
    return row


def _unset_number_row(ctx: AppContext, b: OptionBinding, title: str, refresh: Callable[[], None],
                      delete: Callable[[], None] | None) -> Adw.ActionRow:
    """A number that is not set and has no known default. A spin row would have to show some
    number as if it applied, and could not set that very number; "Set" turns this row into one."""
    row = Adw.ActionRow(title=esc(title))
    btn = Gtk.Button(label=_("Set"), valign=Gtk.Align.CENTER, css_classes=["text-button", "flat"])
    a11y.label(btn, _("Set {option}").format(option=title))
    btn.connect("clicked", lambda *_a: (b.set(zero_value(b.opt)), refresh()))
    row.add_suffix(btn)
    _decorate(ctx, row, b, refresh, delete, title)
    return row


def _string_list_row(ctx: AppContext, b: OptionBinding, title: str, refresh) -> Adw.PreferencesRow:
    row = Adw.ExpanderRow(title=esc(title))
    values = list(b.value() or [])  # the default while not set: the first edit starts from it
    on_override = (lambda: (override_in_main(ctx, b), refresh())) if b.foreign is not None else None
    hints = row_hints(ctx, b, on_override)
    first_line = [esc(", ".join(values)) if values else (esc(ctx.docs.describe(b.opt.path)) or _("empty"))]

    def subtitle(first: str) -> None:
        first_line[0] = first
        row.set_subtitle("\n".join([first, *_hint_lines(hints)]))
        row.set_subtitle_lines(2 + len(hints))

    subtitle(first_line[0])
    row.set_tooltip_markup(_tooltip(ctx, b))
    reset = icon_button("edit-undo-symbolic", _("Reset to default (removes the key)"), lambda: (b.reset(), refresh()),
                        label=_("Reset to default"))
    reset.set_visible(b.is_set)
    icons = _add_hint_icons(row, hints)

    def update() -> None:
        hints[:] = row_hints(ctx, b, on_override)
        subtitle(first_line[0])
        _set_hint_icons(icons, hints)

    _bind_row(row, b, update)
    append_suffix(row, reset)
    docs = doc_button(ctx, option_doc_url(ctx, b.opt), b.opt.key)
    append_suffix(row, docs)
    add_try_menu(ctx, row, b)
    sugg = suggestions(ctx, b.opt)

    def commit():
        b.set([v for v in values])
        subtitle(esc(", ".join(values)) or _("empty"))
        reset.set_visible(True)

    def add_item_row(i: int):
        er = Adw.EntryRow(title=_("Entry {n}").format(n=i + 1))
        er.set_text(values[i])

        def changed(*_):
            values[i] = er.get_text()
            commit()

        er.connect("changed", changed)

        def remove():
            values.pop(i)
            commit()
            refresh()

        er.add_suffix(icon_button("list-remove-symbolic", _("Remove"), remove,
                                  label=_("Remove entry {n}").format(n=i + 1)))
        row.add_row(er)

    for i in range(len(values)):
        add_item_row(i)

    add = Adw.ActionRow(title=_("Add entry"), activatable=True)
    add.add_prefix(a11y.icon("list-add-symbolic"))

    def add_item(value: str = ""):
        values.append(value)
        commit()
        refresh()

    add.connect("activated", lambda *_: add_item())
    if sugg is not None:
        add.add_suffix(SuggestButton(lambda: suggestions(ctx, b.opt) or [], add_item))
    row.add_row(add)
    if b.foreign is not None:
        lock_row(row, [icons, docs])
        add.set_activatable(False)
    return row


# --------------------------------------------------------------------------- helpers for groups


def zero_value(opt: Option):
    """A reasonable initial value when the user adds an unset option."""
    if opt.has_default:
        return opt.default
    return {
        "bool": True,
        "int": int(opt.min) if opt.min is not None and opt.min > 0 else 0,
        "float": float(opt.min) if opt.min is not None and opt.min > 0 else 1.0,
        "enum": opt.values[0] if opt.values else "",
        "color": "#FFFFFFFF",
        "string_array": [],
        "float_array": [],
        "int_array": [],
    }.get(opt.type, opt.values[0] if opt.values else "")


def add_option_button(ctx: AppContext, options: list[Option], on_pick: Callable[[Option], None],
                      label: str | None = None) -> Gtk.MenuButton:
    by_name = {o.path.split("[].", 1)[-1].split("<name>.", 1)[-1]: o for o in options}

    def items():
        return [(name, ctx.docs.describe(o.path)) for name, o in by_name.items()]

    def pick(display: str):
        if display in by_name:
            on_pick(by_name[display])

    btn = SuggestButton(items, pick)
    btn.set_icon_name("")
    btn.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=label or _("Add option")))
    a11y.label(btn, _("Add option"))  # not "Suggestions", which it says as a SuggestButton
    return btn


class AnimatedPicture(Gtk.Picture):
    """Gtk.Picture that also plays animated GIFs (GTK only shows their first frame)."""

    def __init__(self, path, **kwargs):
        super().__init__(**kwargs)
        self._anim_iter = None
        self._timer = 0
        try:
            from gi.repository import GdkPixbuf

            anim = GdkPixbuf.PixbufAnimation.new_from_file(str(path))
        except (GLib.Error, ImportError):
            self.set_filename(str(path))
            return
        if anim.is_static_image():
            self.set_paintable(Gdk.Texture.new_for_pixbuf(anim.get_static_image()))
            return
        self._anim_iter = anim.get_iter(None)
        self._show_frame()
        self.connect("unrealize", lambda *_: self._stop())

    def _show_frame(self):
        if self._anim_iter is None:
            return False
        self.set_paintable(Gdk.Texture.new_for_pixbuf(self._anim_iter.get_pixbuf()))
        delay = self._anim_iter.get_delay_time()
        self._timer = GLib.timeout_add(delay if delay > 0 else 100, self._next)
        return False

    def _next(self):
        self._timer = 0
        if self._anim_iter is not None:
            self._anim_iter.advance(None)
            self._show_frame()
        return False

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._anim_iter = None


def color_swatches(colors: list[tuple[str, str]], size: int = 22) -> Gtk.Widget:
    """A row of small rounded colour squares with the key as tooltip."""
    box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
    for key, value in colors:
        rgba = rgba_from_string(value)
        area = Gtk.DrawingArea(content_width=size, content_height=size, tooltip_text=f"{key}: {value}")

        def draw(_a, cr, w, h, rgba=rgba):
            r = 5
            cr.new_sub_path()
            cr.arc(w - r, r, r, -1.5708, 0)
            cr.arc(w - r, h - r, r, 0, 1.5708)
            cr.arc(r, h - r, r, 1.5708, 3.1416)
            cr.arc(r, r, r, 3.1416, 4.7124)
            cr.close_path()
            cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, max(rgba.alpha, 0.15))
            cr.fill_preserve()
            cr.set_source_rgba(0.5, 0.5, 0.5, 0.45)
            cr.set_line_width(1)
            cr.stroke()

        area.set_draw_func(draw)
        box.append(area)
    return box
