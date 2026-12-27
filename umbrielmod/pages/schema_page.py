"""Generic pages generated from the schema."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from .. import a11y, environment, search
from ..config import TomlFile
from ..context import AppContext
from ..i18n import N_, _
from ..schema import Option, humanize, important_first
from ..widgets import (
    EDIT_ICON,
    LOCKED_ICON,
    ProblemsGroup,
    TargetGroup,
    add_option_button,
    append_suffix,
    descendants,
    doc_button,
    esc,
    icon_button,
    mark_entry,
    option_doc_url,
    option_row,
    unlock_button,
    update_diagnostics,
    zero_value,
)

SECTION_TITLES = {
    "general": N_("General"),
    "environment": N_("Environment variables"),
    "events": N_("Events"),
    "screencast": N_("Screen sharing"),
    "include": N_("Included files"),
    "drm": N_("DRM / graphics cards"),
    "input": N_("Input"),
    "appearance": N_("Appearance"),
    "colors": N_("Colours"),
    "layout": N_("Layout"),
    "workspaces": N_("Workspaces"),
    "workspace": N_("Workspace rules"),
    "overview": N_("Overview"),
    "hot_corners": N_("Hot corners"),
    "scratchpad": N_("Scratchpads"),
    "animation": N_("Animations"),
    "window_rule": N_("Window rules"),
    "layer_rule": N_("Layer rules"),
    "security_context_rule": N_("Security context rules"),
    "effects": N_("Effects"),
    "input.device": N_("Per-device settings"),
    "animation.beziers": N_("Bézier curves"),
    "animation.springs": N_("Spring curves"),
    "effects.pool": N_("Effect pools"),
}


def section_title(schema_path: str) -> str:
    if schema_path in SECTION_TITLES:
        return _(SECTION_TITLES[schema_path])
    return " › ".join(humanize(p.removesuffix("[]")) for p in schema_path.split("."))


def group_title(parent: str, schema_prefix: str | None = None) -> str:
    """The title of the group that shows the options below ``parent`` on a page for
    ``schema_prefix`` (by default the top-level section)."""
    if schema_prefix is None:
        schema_prefix = parent.split(".", 1)[0]
    if parent == schema_prefix or parent in SECTION_TITLES:
        return section_title(parent)
    rel = parent[len(schema_prefix) + 1:] if schema_prefix and parent.startswith(schema_prefix + ".") else parent
    return " › ".join(humanize(p.removesuffix("[]")) for p in rel.split("."))


def config_path(schema_prefix: str, config_prefix: tuple, leaf: Option) -> tuple:
    rest = leaf.path[len(schema_prefix) + 1:] if schema_prefix else leaf.path
    return config_prefix + tuple(rest.split("."))


def clear_page(page: Adw.PreferencesPage, groups: list) -> None:
    for g in groups:
        page.remove(g)
    groups.clear()


# --------------------------------------------------------------------------- leaves


def leaf_groups(ctx: AppContext, schema_prefix: str, config_prefix: tuple, *,
                tf: TomlFile | None = None, title: str | None = None,
                skip: set[str] = frozenset()) -> list[Adw.PreferencesGroup]:
    """One group per (sub)table with all its plain options."""
    by_parent: dict[str, list[Option]] = {}
    for opt in ctx.schema.leaves(schema_prefix):
        if opt.path in skip or any(opt.path.startswith(s + ".") for s in skip):
            continue
        by_parent.setdefault(opt.path.rsplit(".", 1)[0], []).append(opt)
    groups = []
    for parent in sorted(by_parent, key=lambda p: (p != schema_prefix, p)):
        g = Adw.PreferencesGroup()
        g.set_title(esc(title if title and parent == schema_prefix else group_title(parent, schema_prefix)))
        g.schema_path = parent
        table_desc = ctx.docs.table(parent.replace("[]", ""))
        if table_desc:
            g.set_description(esc(table_desc))
        first = by_parent[parent][0]
        g.set_header_suffix(doc_button(ctx, option_doc_url(ctx, first), g.get_title()))
        for opt in important_first(parent, by_parent[parent]):
            g.add(option_row(ctx, opt, config_path(schema_prefix, config_prefix, opt), tf))
        groups.append(g)
    return groups


def from_file_row(ctx: AppContext, title: str, subtitle: str, tf: TomlFile, path: tuple) -> Adw.ActionRow:
    """A read-only entry from an included file, with "Edit" (its line in the raw editor)."""
    row = Adw.ActionRow(title=title, subtitle=esc(subtitle), css_classes=["locked-row"])
    row.add_prefix(a11y.icon(LOCKED_ICON, _("Read-only"), css_classes=["dim-label"]))
    mark_entry(ctx, row, path, tf)  # findings of keys inside the entry: first, as on every row
    btn = Gtk.Button(child=Adw.ButtonContent(icon_name=EDIT_ICON, label=_("Edit")), valign=Gtk.Align.CENTER,
                     css_classes=["flat"], tooltip_text=_("Edit {file} in the raw editor").format(file=tf.path))
    btn.connect("clicked", lambda *_a: ctx.show_location(str(tf.real_path), path))
    row.add_suffix(btn)
    if (unlock := unlock_button(ctx, tf)) is not None:
        row.add_suffix(unlock)
    row.option_path, row.option_file = tuple(path), str(tf.real_path)
    return row


# --------------------------------------------------------------------------- maps


class MapGroup(Adw.PreferencesGroup):
    """Editor for a TOML map such as ``[animation.beziers]``."""

    def __init__(self, ctx: AppContext, schema_path: str, path: tuple):
        super().__init__(title=esc(section_title(schema_path)))
        self.ctx, self.schema_path, self.path = ctx, schema_path, path
        self.value_opt = ctx.schema.options.get(f"{schema_path}.<name>")
        self.fields = ctx.schema.leaves(f"{schema_path}.<name>", stop_at_collections=False)
        desc = ctx.docs.describe(schema_path) or ctx.docs.describe(f"{schema_path}.<name>")
        if environment.is_environment(path):
            desc = " ".join(filter(None, [desc or _("Variables Umbriel sets for itself and every program it starts. "
                                                    "Values are text."),
                                           _("Changes take effect only after restarting Umbriel.")]))
        if desc:
            self.set_description(esc(desc))
        box = Gtk.Box(spacing=6)
        box.append(self._add_button())
        box.append(doc_button(ctx, ctx.docs.url(f"{schema_path}.<name>") or ctx.docs.page_url(schema_path),
                              section_title(schema_path)))
        self.set_header_suffix(box)
        self._rows: list[Gtk.Widget] = []
        self.refresh()

    def _add_button(self) -> Gtk.MenuButton:
        pop = Gtk.Popover()
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        entry = Gtk.Entry(placeholder_text=_("Name"))
        ok = Gtk.Button(label=_("Create"), css_classes=["suggested-action"])
        box.append(entry)
        box.append(ok)
        pop.set_child(box)

        def create(*_args):  # not *_: that would hide the gettext _
            name = entry.get_text().strip()
            if not name:
                return
            if environment.is_environment(self.path) and not environment.valid_name(name):
                entry.add_css_class("error")  # the popover stays open to fix it
                entry.set_tooltip_text(_("Letters, digits and _ only, not starting with a digit"))
                return
            pop.popdown()
            entry.set_text("")
            self._create(name)

        def typed(*_):
            entry.remove_css_class("error")
            entry.set_tooltip_text(None)

        ok.connect("clicked", create)
        entry.connect("activate", create)
        entry.connect("changed", typed)
        a11y.label(entry, _("Name of the new entry"))
        btn = Gtk.MenuButton(popover=pop, valign=Gtk.Align.CENTER, css_classes=["flat"])
        btn.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=_("Add")))
        return btn

    def _create(self, name: str) -> bool:
        """Add an entry; an existing name is refused instead of being replaced."""
        if environment.is_environment(self.path) and not environment.valid_name(name):
            self.ctx.toast(_("{name} is not a valid variable name").format(name=name))
            return False
        path = self.path + (name,)
        owner = self.ctx.cfg.winner(path)
        if owner is not None:  # another file would merge into it key by key; edit it where it is
            self.ctx.toast(_("{name} already exists").format(name=name) if owner is self.ctx.cfg.main else
                           _("{name} is already defined in {file}").format(name=name, file=owner.path.name))
            return False
        tf = self.ctx.cfg.write_file(path)

        def do():
            if self.value_opt is not None and not self.value_opt.is_container:
                tf.set(path, zero_value(self.value_opt))
            else:
                for f in self.fields:
                    if not f.has_default:
                        rel = f.path.split("<name>.", 1)[1].split(".")
                        tf.set(path + tuple(rel), zero_value(f))
                if not tf.has(path):
                    tf.set(path, {})

        self.ctx.edit(tf, do)
        self.refresh()
        return True

    def refresh(self):
        for r in self._rows:
            self.remove(r)
        self._rows.clear()
        main = self.ctx.cfg.main
        names = list(main.get(self.path) or {})
        for f in self.ctx.cfg.apply_order():
            if f is not main:
                names += [k for k in f.get(self.path) or {} if k not in names]
        for name in names:
            path = self.path + (name,)
            tf = self.ctx.cfg.write_file(path)
            if tf.has(path):
                self._add_row(self._entry_row(name, tf))
            elif (f := self.ctx.cfg.winner(path)) is not None:
                self._add_row(from_file_row(self.ctx, esc(name), _("From {file} (read-only)").format(file=f.path.name),
                                            f, path))
        if not names:
            self._add_row(Adw.ActionRow(title=_("No entries"), css_classes=["dim-label"]))

    def _add_row(self, row):
        self.add(row)
        self._rows.append(row)

    def _entry_row(self, name: str, tf: TomlFile) -> Gtk.Widget:
        path = self.path + (name,)

        def delete():
            self.ctx.delete(tf, path, prune=False)
            self.refresh()

        if self.value_opt is not None and not self.value_opt.is_container and self.value_opt.type != "string_or_table":
            return option_row(self.ctx, self.value_opt, path, title=name, delete=delete)
        exp = Adw.ExpanderRow(title=esc(name))
        val = self.ctx.cfg.effective(path)
        if isinstance(val, dict):
            subtitle = ", ".join(f"{k}={v}" for k, v in val.items())[:200]
            if tf is not self.ctx.cfg.main:
                subtitle = f"{tf.path.name} · {subtitle}"
            exp.set_subtitle(esc(subtitle))

        mark_entry(self.ctx, exp, path, tf)
        append_suffix(exp, icon_button("user-trash-symbolic", _("Delete entry"), delete,
                                   label=_("Delete {name}").format(name=name)))
        for f in self.fields:
            rel = f.path.split("<name>.", 1)[1].split(".")
            exp.add_row(option_row(self.ctx, f, path + tuple(rel)))
        return exp


# --------------------------------------------------------------------------- arrays of tables


def _short(value) -> str:
    if isinstance(value, list):
        return " | ".join(_short(v) for v in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def entry_summary(schema_path: str, entry: dict) -> tuple[str, str]:
    """(title, subtitle) describing one [[x]] entry."""
    match = entry.get("match") if isinstance(entry.get("match"), dict) else {}
    if match:
        title = " · ".join(f"{k} = {_short(v)}" for k, v in match.items())
    elif "name" in entry:
        title = str(entry["name"])
    elif schema_path.startswith("window_rule"):
        title = _("All windows")
    elif schema_path.startswith("layer_rule"):
        title = _("All layers")
    else:
        title = _("Entry")
    rest = [f"{k} = {_short(v)}" for k, v in entry.items() if k not in ("match", "name") and not isinstance(v, dict)]
    rest += [f"{k} = {{…}}" for k, v in entry.items() if k != "match" and isinstance(v, dict)]
    return title, ", ".join(rest)


class AoTGroup(Adw.PreferencesGroup):
    """Editor for an array of tables such as ``[[window_rule]]``.

    Each entry only lists the keys it sets; further keys are added from a
    searchable list of every option the schema allows.
    """

    def __init__(self, ctx: AppContext, schema_path: str, path: tuple, *, extra_header: Gtk.Widget | None = None,
                 template: dict | None = None):
        super().__init__(title=esc(section_title(schema_path)))
        self.ctx, self.schema_path, self.path = ctx, schema_path, path
        self.template = template or {}
        self.fields = ctx.schema.leaves(f"{schema_path}[]", stop_at_collections=False)
        self.expanded: set[tuple] = set()  # (real path of the file, index in it)
        desc = ctx.docs.intro(schema_path.replace("_", "-") + "s")
        if desc:
            self.set_description(esc(desc))
        header = Gtk.Box(spacing=6)
        if extra_header is not None:
            header.append(extra_header)
        add = Gtk.Button(css_classes=["flat"], valign=Gtk.Align.CENTER)
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=_("New")))
        add.connect("clicked", lambda *_: self.add_entry(dict(self.template)))
        header.append(add)
        header.append(doc_button(ctx, ctx.docs.page_url(schema_path), section_title(schema_path)))
        self.set_header_suffix(header)
        self._rows: list[Gtk.Widget] = []
        self.refresh()

    def add_entry(self, value: dict, tf: TomlFile | None = None):
        """A new entry at the end of ``tf``, by default the file new entries of this list go to."""
        tf = tf or self.ctx.cfg.new_entry_file(self.path[0])
        idx_box = []

        def do():
            idx_box.append(tf.append_table(self.path, {}))
            for k, v in value.items():
                tf.set(self.path + (idx_box[0], k), v)

        self.ctx.edit(tf, do)
        self.expanded.add((tf.real_path, idx_box[0]))
        self.refresh()

    def refresh(self):
        for r in self._rows:
            self.remove(r)
        self._rows.clear()
        main = self.ctx.cfg.main
        entries = main.get(self.path) or []
        # in the order Umbriel applies them: entries of included files first, the main file's
        # last (so they win); an empty list drops what files before it added
        collected = self.ctx.cfg.collected(self.path)
        if entries and not any(f is main for f, _i in collected):  # not a list of tables: still editable
            collected = [(main, i) for i in range(len(entries))]
        for f, i in collected:
            if self.ctx.cfg.editable(f):
                own = f.get(self.path) or []
                self._add(self._entry_row(f, i, own[i], len(own)))
                continue
            title, sub = entry_summary(self.schema_path, f.get(self.path + (i,)) or {})
            self._add(from_file_row(self.ctx, esc(title),
                                    sub + "\n" + _("(from {file}, read-only)").format(file=f.path.name),
                                    f, self.path + (i,)))
        dropped = sum(len(f.get(self.path) or []) for f in self.ctx.cfg.includes()
                      if isinstance(f.get(self.path), list)) - sum(f is not main for f, _i in collected)
        if dropped > 0:
            self._add(Adw.ActionRow(title=esc(_("Entries from included files that a later empty list drops: {n}")
                                              .format(n=dropped)), css_classes=["dim-label"]))
        if not collected:
            self._add(Adw.ActionRow(title=_("No entries yet"), css_classes=["dim-label"]))

    def _add(self, row):
        self.add(row)
        self._rows.append(row)

    def _entry_row(self, tf: TomlFile, i: int, entry: dict, count: int) -> Gtk.Widget:
        title, sub = entry_summary(self.schema_path, entry)
        if tf is not self.ctx.cfg.main:
            sub = f"{tf.path.name} · {sub}"
        real = tf.real_path
        exp = Adw.ExpanderRow(title=f"{i + 1}. {esc(title)}", subtitle=esc(sub[:240]))
        exp.set_subtitle_lines(2)
        exp.set_expanded((real, i) in self.expanded)
        exp.connect("notify::expanded", lambda r, *_: (self.expanded.add((real, i)) if r.get_expanded()
                                                       else self.expanded.discard((real, i))))

        def move(delta: int):
            j = i + delta
            self.ctx.edit(tf, lambda: tf.move_table(self.path, i, j))
            if (real, i) in self.expanded:
                self.expanded.discard((real, i))
                self.expanded.add((real, j))
            self.refresh()

        def delete():
            self.ctx.edit(tf, lambda: tf.delete(self.path + (i,)))
            self.expanded = {(f, j - (f == real and j > i)) for f, j in self.expanded if (f, j) != (real, i)}
            self.refresh()

        def duplicate():
            self.add_entry(dict(entry), tf)

        mark_entry(self.ctx, exp, self.path + (i,), tf)
        n = i + 1
        up = icon_button("go-up-symbolic", _("Move up (later entries override earlier ones)"), lambda: move(-1),
                         label=_("Move entry {n} up").format(n=n))
        up.set_sensitive(i > 0)
        down = icon_button("go-down-symbolic", _("Move down"), lambda: move(1), label=_("Move entry {n} down").format(n=n))
        down.set_sensitive(i < count - 1)
        for w in (up, down,
                  icon_button("edit-copy-symbolic", _("Duplicate"), duplicate, label=_("Duplicate entry {n}").format(n=n)),
                  icon_button("user-trash-symbolic", _("Delete"), delete, label=_("Delete entry {n}").format(n=n))):
            append_suffix(exp, w)

        set_fields, unset = [], []
        for f in self.fields:
            rel = tuple(f.path.split("[].", 1)[1].split("."))
            (set_fields if tf.has(self.path + (i,) + rel) else unset).append((f, rel))
        for f, rel in set_fields:
            title = " › ".join(humanize(p) for p in rel)
            exp.add_row(option_row(self.ctx, f, self.path + (i,) + rel, tf, title=title))

        def pick(opt: Option):
            rel = tuple(opt.path.split("[].", 1)[1].split("."))
            self.ctx.set(tf, self.path + (i,) + rel, zero_value(opt))
            self.expanded.add((real, i))
            GLib.idle_add(lambda: self.refresh() and False)

        add_row = Adw.ActionRow(title=_("More options…"))
        add_row.add_suffix(add_option_button(self.ctx, [f for f, _rel in unset], pick, label=_("Add")))
        exp.add_row(add_row)
        return exp


# --------------------------------------------------------------------------- page


def _option_rows(group: Gtk.Widget) -> list[Gtk.Widget]:
    """The option rows of a group of plain options (not the rows inside their entries)."""
    out = []
    for w in descendants(group):
        if getattr(w, "option_path", None) is not None and getattr(w, "update_hints", None) is not None:
            out.append(w)
    return out


class SchemaPage(Adw.PreferencesPage):
    """All options of one or more top-level sections, generated from the schema."""

    def __init__(self, ctx: AppContext, sections: list[str], *, skip_collections: set[str] = frozenset(),
                 description: str = ""):
        super().__init__()
        self.ctx = ctx
        self.sections = sections
        self.skip = set(skip_collections)
        self.description = description
        self._groups: list = []
        self.refresh()

    def refresh(self):
        clear_page(self, self._groups)
        if self.description:
            intro = Adw.PreferencesGroup(description=esc(self.description))
            self._push(intro)
        self._push(TargetGroup(self.ctx, [s for s in self.sections if s != "include"]))
        # findings of keys without a field here (unknown keys, say); filled by update_diagnostics
        self._problems = ProblemsGroup(self.ctx, self.sections)
        self._push(self._problems)
        for section in self.sections:
            opt = self.ctx.schema.options.get(section)
            if opt is not None and opt.type == "array_of_tables":
                self._push(AoTGroup(self.ctx, section, (section,)))
                continue
            if opt is not None and opt.type == "map":
                self._push(MapGroup(self.ctx, section, (section,)))
                continue
            for g in leaf_groups(self.ctx, section, (section,)):
                self._push(g)
            for coll in self.ctx.schema.collections(section):
                if coll.path in self.skip:
                    continue
                cpath = tuple(coll.path.split("."))
                if coll.type == "map":
                    self._push(MapGroup(self.ctx, coll.path, cpath))
                else:
                    self._push(AoTGroup(self.ctx, coll.path, cpath))
        self._empty = Adw.PreferencesGroup(visible=False)
        status = Adw.StatusPage(icon_name="document-edit-symbolic", title=_("No changed options here"),
                                description=_("Every option on this page has Umbriel's default. "
                                              "Turn off “Changed only” to see them all."),
                                css_classes=["compact"])
        show_all = Gtk.Button(label=_("Show all options"), halign=Gtk.Align.CENTER, css_classes=["pill"],
                              action_name="win.changed-only")
        status.set_child(show_all)
        self._empty.add(status)
        self._push(self._empty)
        self._problems.update(self)
        self.apply_filter()

    def apply_filter(self) -> int:
        """Show only the options that differ from the default while ``ctx.changed_only`` is on.

        Returns how many options and lists are shown that way (all of them when it is off)."""
        only = self.ctx.changed_only
        changes = search.Changes(self.ctx.cfg, self.ctx.overrides) if only else None
        shown = 0
        for g in self._groups:
            if g is self._empty or g is self._problems or getattr(g, "schema_path", None) is None:
                continue
            if isinstance(g, (AoTGroup, MapGroup)):
                visible = not only or changes.changed(g.path)
                shown += visible
            else:
                visible = False
                for row in _option_rows(g):
                    on = not only or changes.changed(row.option_path)
                    row.set_visible(on)
                    visible |= on
                    shown += on
            g.set_visible(visible)
        self._empty.set_visible(only and not shown)
        return shown

    def update_diagnostics(self):
        """New findings: update the rows in place (keeps the focus) and the problem list."""
        update_diagnostics(self.ctx, self)
        self._problems.update(self)

    def _push(self, group):
        self.add(group)
        self._groups.append(group)
