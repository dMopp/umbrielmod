"""Global shortcuts: chords for the shortcuts applications register, one group per application.

``[global_shortcuts."<app>"]`` overrides the chord of each shortcut ID (an empty
string disables it). The page lists what the running Umbriel reports
(``umbriel global-shortcuts --json``) together with what the configuration sets,
so a shortcut can be given a chord before or after its application asks for it.
Approvals are revoked on the Permissions page.
"""

from __future__ import annotations

from gi.repository import Adw, Gtk

from .. import a11y, shortcuts
from ..context import AppContext
from ..docs import section_url
from ..i18n import _
from ..widgets import (
    ProblemsGroup,
    TargetGroup,
    doc_button,
    esc,
    icon_button,
    mark_entry,
    update_diagnostics,
)
from .keybinds import KeyRecorder, keycaps

SECTION = shortcuts.SECTION


def _mod_key(ctx: AppContext) -> str:
    value = ctx.cfg.effective(("general", "mod_key"))
    return value if isinstance(value, str) and value else "Super"


def _keybinds(ctx: AppContext) -> dict:
    binds = ctx.cfg.effective(("keybinds",))
    return binds if isinstance(binds, dict) else {}


class GlobalShortcutsPage(Gtk.Box):
    def __init__(self, ctx: AppContext):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ctx = ctx
        self.reported: list[shortcuts.App] | None = None
        self.answer = shortcuts.Answer()
        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        bar.append(Gtk.Label(label=_("Chords for the shortcuts applications register through Umbriel."),
                             xalign=0, hexpand=True, wrap=True, css_classes=["dim-label"]))
        bar.append(icon_button("view-refresh-symbolic", _("Ask Umbriel again"), lambda: self.refresh(query=True)))
        editor = Gtk.Button(label=_("Application editor…"),
                            tooltip_text=_("Open the portal's editor for approved shortcuts "
                                           "(umbriel global-shortcuts-configure)"))
        editor.connect("clicked", lambda *_a: self._open_editor())
        bar.append(editor)
        add = Gtk.Button(css_classes=["suggested-action"])
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=_("New")))
        add.set_tooltip_text(_("Set the chord of a shortcut by application and shortcut ID"))
        add.connect("clicked", lambda *_a: ShortcutDialog(ctx, None, None, self).present(self))
        bar.append(add)
        bar.append(doc_button(ctx, section_url("configuration", "Global shortcuts"), _("Global shortcuts")))
        self.append(bar)
        self.page = Adw.PreferencesPage(vexpand=True)
        self.append(self.page)
        self.status = Adw.PreferencesGroup(visible=False)
        self.status_row = Adw.ActionRow(title="", title_lines=3)
        self.status_row.add_prefix(a11y.icon("dialog-information-symbolic", valign=Gtk.Align.CENTER))
        self.status.add(self.status_row)
        self.page.add(self.status)
        # findings of keys that have no row here (a broken entry, one in an included file)
        self.problems = ProblemsGroup(ctx, (SECTION,))
        self.page.add(self.problems)
        self._groups: list[Adw.PreferencesGroup] = []
        self.refresh(query=True)

    # ----------------------------------------------------------------- data

    def _query(self) -> None:
        self.answer = shortcuts.global_shortcuts(timeout=1.5)
        self.reported = self.answer.value if self.answer.ok else None

    def configured(self) -> dict[str, dict[str, str]]:
        return shortcuts.overrides(self.ctx.cfg)

    def _status_text(self) -> str:
        a = self.answer
        if a.ok:
            return ""
        if a.unsupported:
            return _("This Umbriel cannot list the shortcuts applications registered; "
                     "the overrides in the configuration are shown.")
        return _("Umbriel did not say which shortcuts applications registered ({error}); "
                 "the overrides in the configuration are shown.").format(error=a.error)

    # ----------------------------------------------------------------- building

    def refresh(self, query: bool = False):
        if query:
            self._query()
        for g in self._groups:
            self.page.remove(g)
        self._groups.clear()
        self._push(TargetGroup(self.ctx, (SECTION,)))
        text = self._status_text()
        self.status_row.set_title(esc(text))
        self.status.set_visible(bool(text))
        groups = shortcuts.groups(self.configured(), self.reported)
        for group in groups:
            self._push(self._group(group))
        if not groups:
            empty = Adw.PreferencesGroup()
            empty.add(Adw.ActionRow(title=esc(_("No global shortcuts yet")),
                                    subtitle=esc(_("Applications register them when they start; approve them "
                                                   "in Umbriel's prompt. With “New” a chord can be set "
                                                   "for a shortcut ID in advance."))))
            self._push(empty)
        self.problems.update(self)

    def update_diagnostics(self):
        update_diagnostics(self.ctx, self)
        self.problems.update(self)

    def _push(self, g: Adw.PreferencesGroup) -> None:
        self.page.add(g)
        self._groups.append(g)

    def _group(self, group: shortcuts.Group) -> Adw.PreferencesGroup:
        state = {True: _("Running"), False: _("Not running – approval remembered"),
                 None: _("Not reported by Umbriel – only in the configuration")}[group.live]
        g = Adw.PreferencesGroup(title=esc(group.application or _("(no application ID)")), description=esc(state))
        g.application = group.application
        for entry in group.entries:
            g.add(self._row(entry))
        return g

    def _row(self, entry: shortcuts.Entry) -> Adw.ActionRow:
        s = entry.reported
        title = s.description if s is not None and s.description else entry.id
        parts = [entry.id] if title != entry.id else []
        if entry.override is not None:
            where = self.ctx.cfg.winner((SECTION, entry.application, entry.id))
            if where is not None and where is not self.ctx.cfg.main:
                parts.append(_("set in {file}").format(file=where.path.name))
        if s is not None and (state := shortcuts.state_text(s)):
            parts.append(state)
        row = Adw.ActionRow(title=esc(title), subtitle=esc(" · ".join(parts)), activatable=True)
        row.set_title_lines(2)
        if entry.override == "":
            chord = Gtk.Label(label=_("Disabled"), css_classes=["dim-label"], valign=Gtk.Align.CENTER)
        else:
            if entry.override is not None:
                shown = entry.override
            else:
                shown = (s.trigger or s.candidate or "") if s is not None else ""
            chord = keycaps(shown)
            if entry.override is None:
                chord.add_css_class("dim-label")  # the application's own chord, not set here
        chord.set_size_request(190, -1)
        row.add_prefix(chord)
        if entry.override is not None:
            row.add_suffix(a11y.icon("document-edit-symbolic", _("Set in the configuration"), valign=Gtk.Align.CENTER))
        clashes = shortcuts.clashes(entry.override or "", entry.application, entry.id, keybinds=_keybinds(self.ctx),
                                    configured=self.configured(), reported=self.reported, mod_key=_mod_key(self.ctx))
        if clashes:
            icon = a11y.icon("dialog-warning-symbolic", "\n".join(shortcuts.clash_text(c) for c in clashes),
                             valign=Gtk.Align.CENTER, css_classes=["error" if any(c.wins for c in clashes) else "warning"])
            row.add_suffix(icon)
            row.clash_icon = icon
        path = (SECTION, entry.application, entry.id)
        mark_entry(self.ctx, row, path, self.ctx.cfg.write_file(path))
        row.add_suffix(a11y.icon("go-next-symbolic"))
        row.entry = entry
        row.connect("activated", lambda *_a: ShortcutDialog(self.ctx, entry, s, self).present(self))
        return row

    def _open_editor(self) -> None:
        ok, err = shortcuts.open_editor()
        if not ok:
            self.ctx.toast(_("The editor did not open: {error}").format(error=err))


class ShortcutDialog(Adw.Dialog):
    """Set, disable or remove the override of one shortcut (``entry`` None: a new one)."""

    def __init__(self, ctx: AppContext, entry: shortcuts.Entry | None, reported: shortcuts.Shortcut | None,
                 page: GlobalShortcutsPage):
        super().__init__(title=_("Global shortcut") if entry else _("New global shortcut"),
                         content_width=560, content_height=560)
        self.ctx, self.entry, self.page = ctx, entry, page
        path = (SECTION, entry.application, entry.id) if entry else None
        here = ctx.cfg.write_file(path).get(path) if entry else None

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_a: self.close())
        self.apply_btn = Gtk.Button(label=_("Apply"), css_classes=["suggested-action"])
        self.apply_btn.connect("clicked", lambda *_a: self._apply())
        header.pack_start(cancel)
        header.pack_end(self.apply_btn)
        tv.add_top_bar(header)
        prefs = Adw.PreferencesPage()
        tv.set_content(prefs)
        self.set_child(tv)

        g = Adw.PreferencesGroup(title=_("Shortcut"))
        self.app_row = Adw.EntryRow(title=_("Application ID"), text=entry.application if entry else "")
        self.id_row = Adw.EntryRow(title=_("Shortcut ID"), text=entry.id if entry else "")
        for row in (self.app_row, self.id_row):
            row.set_editable(entry is None)
            row.connect("changed", lambda *_a: self._check())
            g.add(row)
        if reported is not None:
            info = Adw.ActionRow(title=esc(reported.description or reported.id),
                                 subtitle=esc(shortcuts.state_text(reported) or _("No chord yet")))
            g.add(info)
        prefs.add(g)

        g = Adw.PreferencesGroup(title=_("Chord"),
                                 description=_("Same format as keybinds, e.g. Mod+Shift+M. Mouse buttons, the wheel, "
                                               "modifiers alone and submaps cannot be used."))
        g.set_header_suffix(doc_button(ctx, section_url("configuration", "Global shortcuts"), _("Chord")))
        current = entry.override if entry and entry.override else ""
        if not current and reported is not None:
            current = reported.trigger or reported.candidate or ""
        self.chord = Adw.EntryRow(title=_("Key combination"), text=current)
        self.chord.connect("changed", lambda *_a: self._check())
        self.recorder = KeyRecorder(self, self.chord, modifier_only=False)
        g.add(self.chord)
        self.disable = Adw.SwitchRow(title=_("Disable this shortcut"),
                                     subtitle=_("Umbriel gives it no chord, whatever the application asks for"),
                                     active=entry is not None and entry.override == "")
        self.disable.connect("notify::active", lambda *_a: self._check())
        g.add(self.disable)
        self.problem_rows: list[Adw.ActionRow] = []
        self.chord_group = g
        prefs.add(g)

        if isinstance(here, str):
            g = Adw.PreferencesGroup()
            remove = Adw.ButtonRow(title=_("Remove override"))
            remove.add_css_class("destructive-action")
            remove.set_tooltip_text(_("The application's own chord applies again"))
            remove.connect("activated", lambda *_a: self._remove())
            g.add(remove)
            prefs.add(g)
        self._check()
        # the first field to fill in (not "Cancel", the first button), Enter in the chord applies
        self.set_default_widget(self.apply_btn)
        self.chord.set_activates_default(True)
        self.set_focus(self.app_row if entry is None else self.chord)

    def _target(self) -> tuple[str, str]:
        return self.app_row.get_text().strip(), self.id_row.get_text().strip()

    def _value(self) -> str:
        return "" if self.disable.get_active() else self.chord.get_text().strip()

    def _check(self) -> None:
        for r in self.problem_rows:
            self.chord_group.remove(r)
        self.problem_rows.clear()
        self.chord.set_sensitive(not self.disable.get_active())
        app, sid = self._target()
        value = self._value()
        lines: list[tuple[str, bool]] = []
        if problem := shortcuts.chord_problem(value):
            lines.append((problem, True))
        elif not self.disable.get_active() and not value:
            lines.append((_("Enter a chord, or disable the shortcut"), True))
        else:
            for c in shortcuts.clashes(value, app, sid, keybinds=_keybinds(self.ctx), configured=self.page.configured(),
                                       reported=self.page.reported, mod_key=_mod_key(self.ctx)):
                lines.append((shortcuts.clash_text(c), c.wins))
        for text, bad in lines:
            row = Adw.ActionRow(title=esc(text), css_classes=["error" if bad else "warning"])
            row.add_prefix(a11y.icon("dialog-warning-symbolic", _("Error") if bad else _("Warning")))
            self.chord_group.add(row)
            self.problem_rows.append(row)
        blocked = bool(shortcuts.chord_problem(value)) or (not self.disable.get_active() and not value)
        self.apply_btn.set_sensitive(bool(app and sid) and not blocked)

    def _apply(self) -> None:
        app, sid = self._target()
        value = self._value()
        if not app or not sid or shortcuts.chord_problem(value):
            return
        tf = self.ctx.cfg.write_file((SECTION, app, sid))
        self.ctx.edit(tf, lambda: tf.set((SECTION, app, sid), value))
        self.close()
        self.page.refresh()

    def _remove(self) -> None:
        app, sid = self._target()
        self.ctx.delete(self.ctx.cfg.write_file((SECTION, app, sid)), (SECTION, app, sid))
        self.close()
        self.page.refresh()
