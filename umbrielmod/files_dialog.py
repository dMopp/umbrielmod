"""The files of the configuration (which included ones to edit in UmbrielMod) and
"Split into files", which moves sections of the main file into files of their own."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from . import split
from .config import TomlFile
from .context import AppContext
from .diff_dialog import DiffDialog
from .diffview import label_for
from .i18n import _
from .widgets import esc


def _label(ctx: AppContext, tf: TomlFile) -> str:
    return label_for(tf.abs_path, ctx.cfg.dir)


def _toolbar(dialog: Adw.Dialog, page: Gtk.Widget, header: Adw.HeaderBar) -> None:
    tv = Adw.ToolbarView()
    tv.add_top_bar(header)
    tv.set_content(page)
    dialog.set_child(tv)


class FilesDialog(Adw.Dialog):
    """Every file of the configuration with a switch "Edit in UmbrielMod" for the included ones."""

    def __init__(self, ctx: AppContext, pages: list[tuple[str, tuple[str, ...]]]):
        """``pages``: (sidebar page, its sections), the names proposed when splitting."""
        super().__init__(title=_("Configuration files"), content_width=620, content_height=560)
        self.ctx, self.pages = ctx, pages
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            description=_("Values of included files are read-only until you turn on editing for the file. "
                          "Files that other programs rewrite are better left off."))
        page.add(group)
        self.switches: dict[str, Adw.SwitchRow] = {}
        for tf in ctx.cfg.files:
            label = _label(ctx, tf)
            if tf is ctx.cfg.main:
                group.add(Adw.ActionRow(title=esc(label), subtitle=esc(_("Main file – always edited here"))))
                continue
            blocker = ctx.cfg.unlock_blocker(tf)
            note = _("Included by {file}").format(file=_label(ctx, tf.included_by)) if tf.included_by else ""
            row = Adw.SwitchRow(title=esc(label), subtitle=esc("\n".join(filter(None, (note, blocker)))),
                                active=blocker is None and ctx.cfg.is_unlocked(tf))
            row.set_sensitive(blocker is None)
            row.set_tooltip_text(_("Edit in UmbrielMod"))
            row.update_property([Gtk.AccessibleProperty.DESCRIPTION], [_("Edit in UmbrielMod")])
            row.connect("notify::active", lambda r, *_a, tf=tf: ctx.set_unlocked(tf, r.get_active()))
            group.add(row)
            self.switches[label] = row
        actions = Adw.PreferencesGroup()
        self.split_row = Adw.ButtonRow(title=_("Split into files…"), start_icon_name="view-dual-symbolic")
        self.split_row.connect("activated", lambda *_a: self._split())
        actions.add(self.split_row)
        page.add(actions)
        _toolbar(self, page, Adw.HeaderBar())

    def _split(self) -> None:
        parent = self.get_root()
        self.close()
        SplitDialog(self.ctx, self.pages).present(parent)


class SplitDialog(Adw.Dialog):
    """Choose the sections of the main file to move and the files they go to."""

    def __init__(self, ctx: AppContext, pages: list[tuple[str, tuple[str, ...]]]):
        super().__init__(title=_("Split into files"), content_width=620, content_height=640)
        self.ctx = ctx
        self.rows: dict[str, tuple[Gtk.CheckButton, Gtk.Entry]] = {}
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            description=_("The chosen sections move from {file} into files of their own, which it then includes. "
                          "Umbriel reads the same configuration as before. Nothing is written until you save.")
            .format(file=ctx.cfg.main.path.name))
        page.add(group)
        sections = split.sections(ctx.cfg)
        for section, reason in sections.items():
            row = Adw.ActionRow(title=esc(section))
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=reason is None)
            check.update_property([Gtk.AccessibleProperty.LABEL], [section])
            row.add_prefix(check)
            if reason is None:
                name = split.default_file(section, pages)
                check.set_active(name in split.PRESELECTED)
                entry = Gtk.Entry(text=name, valign=Gtk.Align.CENTER, width_chars=18)
                entry.update_property([Gtk.AccessibleProperty.LABEL], [_("File for {section}").format(section=section)])
                row.add_suffix(entry)
                row.set_activatable_widget(check)
                self.rows[section] = (check, entry)
            else:
                row.set_subtitle(esc(reason))
            group.add(row)
        if not sections:
            group.add(Adw.ActionRow(title=_("No sections to move"), css_classes=["dim-label"]))
        self.problem = Gtk.Label(xalign=0, wrap=True, visible=False, css_classes=["error"])
        note = Adw.PreferencesGroup()
        note.add(self.problem)
        page.add(note)
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_a: self.close())
        self.next = Gtk.Button(label=_("Show changes"), css_classes=["suggested-action"], sensitive=bool(self.rows))
        self.next.connect("clicked", lambda *_a: self.preview())
        header.pack_start(cancel)
        header.pack_end(self.next)
        _toolbar(self, page, header)

    def assignment(self) -> dict[str, str]:
        return {section: entry.get_text().strip() for section, (check, entry) in self.rows.items()
                if check.get_active()}

    def preview(self) -> DiffDialog | None:
        try:
            plan = split.plan(self.ctx.cfg, self.assignment())
        except split.SplitError as exc:
            self._show_problem(str(exc))
            return None
        self.problem.set_visible(False)
        dlg = DiffDialog(plan.changes, "split", lambda accepted: accepted and self.apply(plan),
                         body=_("Nothing is written until you save; Undo takes the split back."))
        dlg.present(self)
        return dlg

    def apply(self, plan: split.Plan) -> None:
        try:
            split.apply(self.ctx.cfg, plan)
        except split.SplitError as exc:
            self._show_problem(str(exc))
            return
        self.close()
        self.ctx.changed()
        self.ctx.reload_pages()
        self.ctx.toast(_("Split into files – save to write them"))

    def _show_problem(self, text: str) -> None:
        self.problem.set_label(text)
        self.problem.set_visible(True)
