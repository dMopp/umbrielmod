"""Menu "Profiles…": save the configuration as a named profile, load one, rename,
export, import and delete them. The logic is in ``profiles`` (no GTK)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from . import profiles
from .diff_dialog import DiffDialog
from .diffview import Changes, diff_file
from .i18n import _
from .profiles import Profile, ProfileError, ProfileExists
from .widgets import esc, present_wide


def changes_of(plan: profiles.Plan) -> Changes:
    out = Changes()
    for w in plan.writes:
        if (d := diff_file(w.label, w.old, w.new)) is not None:
            out.files.append(d)
    return out


def describe(p: Profile) -> str:
    when = p.created_at()
    parts = [when.strftime("%Y-%m-%d %H:%M") if when else ""]
    n = len(p.files)
    parts.append(_("1 file") if n == 1 else _("{n} files").format(n=n))
    if p.automatic:
        parts.append(_("automatic"))
    if p.imported:
        parts.append(_("imported"))
    text = " · ".join(filter(None, parts))
    return f"{text}\n{p.description}" if p.description else text


class ProfilesDialog(Adw.Dialog):
    """The profiles, newest first, each with Load, Rename, Export and Delete."""

    def __init__(self, win):
        """``win``: the main window (its save, reload, questions and toasts)."""
        super().__init__(title=_("Profiles"), content_width=640, content_height=620)
        self.win, self.ctx = win, win.ctx
        self.page = Adw.PreferencesPage()
        actions = Adw.PreferencesGroup(
            description=_("A profile keeps the main file and the included files you edit in UmbrielMod, as saved. "
                          "Loading one shows the changes first and keeps the current state as a profile."))
        self.save_row = Adw.ButtonRow(title=_("Save current configuration as profile…"),
                                      start_icon_name="document-save-symbolic")
        self.save_row.connect("activated", lambda *_a: self.save_current())
        self.import_row = Adw.ButtonRow(title=_("Import file…"), start_icon_name="document-open-symbolic")
        self.import_row.connect("activated", lambda *_a: self.choose_import(folder=False))
        self.import_dir_row = Adw.ButtonRow(title=_("Import folder…"), start_icon_name="folder-open-symbolic")
        self.import_dir_row.connect("activated", lambda *_a: self.choose_import(folder=True))
        for row in (self.save_row, self.import_row, self.import_dir_row):
            actions.add(row)
        self.page.add(actions)
        self.blocker = profiles.blocker(self.ctx.cfg)
        self.list_group: Adw.PreferencesGroup | None = None
        self.load_buttons: dict[str, Gtk.Button] = {}
        self.refresh()
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.set_content(self.page)
        self.set_child(tv)

    # ----------------------------------------------------------------- the list

    def refresh(self) -> None:
        if self.list_group is not None:
            self.page.remove(self.list_group)
        found, broken = profiles.list_profiles()
        self.profiles = found
        self.list_group = Adw.PreferencesGroup(title=_("Profiles"), description=self.blocker or "")
        self.load_buttons = {}
        for p in found:
            self.list_group.add(self._row(p))
        for slug, error in broken:
            self.list_group.add(Adw.ActionRow(title=esc(slug), subtitle=esc(error), css_classes=["error"]))
        if not found and not broken:
            self.list_group.add(Adw.ActionRow(title=_("No profiles yet"), css_classes=["dim-label"]))
        self.page.add(self.list_group)

    def _row(self, p: Profile) -> Adw.ActionRow:
        row = Adw.ActionRow(title=esc(p.name), subtitle=esc(describe(p)))
        load = Gtk.Button(label=_("Load"), valign=Gtk.Align.CENTER, sensitive=self.blocker is None)
        load.set_tooltip_text(self.blocker or _("Load this profile into the configuration"))
        load.connect("clicked", lambda *_a: self.load(p))
        row.add_suffix(load)
        self.load_buttons[p.slug] = load
        for icon, label, cb in (("document-edit-symbolic", _("Rename"), self.rename),
                                ("document-save-as-symbolic", _("Export"), self.choose_export),
                                ("user-trash-symbolic", _("Delete"), self.delete)):
            btn = Gtk.Button(icon_name=icon, valign=Gtk.Align.CENTER, css_classes=["flat"], tooltip_text=label)
            btn.update_property([Gtk.AccessibleProperty.LABEL], [f"{label}: {p.name}"])
            btn.connect("clicked", lambda *_a, cb=cb: cb(p))
            row.add_suffix(btn)
        return row

    # ----------------------------------------------------------------- questions

    def _ask(self, heading: str, body: str, responses: list[tuple[str, str]], on_response: Callable[[str], None],
             *, suggested: str | None = None, destructive: tuple[str, ...] = (), details: str = "") -> Adw.AlertDialog:
        dlg = Adw.AlertDialog(heading=heading, body=body)
        for rid, label in responses:
            dlg.add_response(rid, label)
            if rid == suggested:
                dlg.set_response_appearance(rid, Adw.ResponseAppearance.SUGGESTED)
            elif rid in destructive:
                dlg.set_response_appearance(rid, Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_close_response(responses[0][0])
        dlg.set_default_response(suggested or responses[0][0])
        dlg.connect("response", lambda _d, rid: on_response(rid))
        if details:
            dlg.set_extra_child(Gtk.Label(label=details, xalign=0, wrap=True, selectable=True))
            present_wide(dlg, self)
        else:
            dlg.present(self)
        return dlg

    def _ask_name(self, heading: str, name: str, on_name: Callable[[str], None]) -> Adw.AlertDialog:
        entry = Gtk.Entry(text=name, activates_default=True)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [_("Name")])
        dlg = Adw.AlertDialog(heading=heading, extra_child=entry)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("ok", _("OK"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")
        dlg.entry = entry

        def changed(*_a) -> None:
            dlg.set_response_enabled("ok", bool(entry.get_text().strip()))

        entry.connect("changed", changed)
        changed()
        dlg.connect("response", lambda _d, rid: rid == "ok" and on_name(entry.get_text()))
        dlg.present(self)
        dlg.set_focus(entry)  # type the name right away (Enter answers OK)
        return dlg

    def _error(self, heading: str, message: str) -> None:
        self._ask(heading, message, [("ok", _("OK"))], lambda _r: None)

    # ----------------------------------------------------------------- save

    def save_current(self) -> None:
        if self.win._dirty():
            self._ask(_("Unsaved changes"),
                      _("A profile holds the configuration as saved. Save your changes first so they are part of it?"),
                      [("cancel", _("Cancel")), ("without", _("Without them")), ("save", _("Save first"))],
                      lambda r: (self.win.save(lambda ok: ok and self._ask_profile_name()) if r == "save"
                                 else self._ask_profile_name() if r == "without" else None),
                      suggested="save")
            return
        self._ask_profile_name()

    def _ask_profile_name(self) -> None:
        self._ask_name(_("Save as profile"), "", self.store_current)

    def store_current(self, name: str, *, overwrite: bool = False) -> Profile | None:
        try:
            p = profiles.save_current(self.ctx.cfg, name, overwrite=overwrite)
        except ProfileExists as exc:
            self._ask(_("Replace profile?"), str(exc), [("cancel", _("Cancel")), ("replace", _("Replace"))],
                      lambda r: r == "replace" and self.store_current(name, overwrite=True), destructive=("replace",))
            return None
        except ProfileError as exc:
            self._error(_("Profile not saved"), str(exc))
            return None
        skipped = profiles.snapshot(self.ctx.cfg)[1]
        self.refresh()
        if skipped:
            self._ask(_("Profile saved"),
                      _("These files are outside the configuration directory and not part of the profile:"),
                      [("ok", _("OK"))], lambda _r: None, details="\n".join(map(str, skipped)))
        else:
            self.win.toast(_("Profile “{name}” saved").format(name=p.name))
        return p

    # ----------------------------------------------------------------- load

    def load(self, p: Profile) -> None:
        """Unsaved changes first (save, discard or cancel), then the changes of the profile, then writing."""
        if self.win._dirty():
            def answered(r: str) -> None:
                if r == "save":
                    self.win.save(lambda ok: ok and self.review(p))
                elif r == "discard":
                    self.win.reload(force=True)
                    self.review(p)

            self._ask(_("Unsaved changes"),
                      _("Loading a profile replaces the configuration on disk. Save your changes first, or "
                        "discard them?"),
                      [("cancel", _("Cancel")), ("discard", _("Discard and load")), ("save", _("Save and load"))],
                      answered, suggested="save", destructive=("discard",))
            return
        self.review(p)

    def review(self, p: Profile) -> DiffDialog | None:
        """The changes loading ``p`` makes, always (also when the review before saving is off)."""
        try:
            plan = profiles.plan(self.ctx.cfg, p)
        except ProfileError as exc:
            self._error(_("Profile not loaded"), str(exc))
            return None
        if plan.empty:
            self.win.toast(_("The profile matches the configuration"))
            return None
        body = _("Loading writes these changes. A backup of each file is made first, and the current state is "
                 "kept as a profile.")
        if p.imported:
            body = _("This profile was imported. A configuration can start programs (autostart, key bindings): "
                     "check the changes before loading it.") + "\n" + body
        dlg = DiffDialog(changes_of(plan), "profile", lambda ok: ok and self.apply(plan), body=body)
        dlg.present(self)
        return dlg

    def apply(self, plan: profiles.Plan, *, accept_warnings: bool = False) -> bool:
        cfg = self.ctx.cfg
        self.win._ignore_monitor_until = GLib.get_monotonic_time() + 2_000_000
        before = cfg.merged()
        result = profiles.apply(cfg, plan, accept_warnings=accept_warnings)
        if result.ok:
            self.win.profile_loaded(plan, before)
            self.refresh()
            self.win.toast(_("Profile “{name}” loaded").format(name=plan.profile.name))
            return True
        if result.reason == "warnings":
            self._ask(_("Umbriel reports warnings"),
                      _("The profile is valid, but Umbriel reports problems it will ignore. Load anyway?"),
                      [("cancel", _("Cancel")), ("load", _("Load anyway"))],
                      lambda r: r == "load" and self.apply(plan, accept_warnings=True),
                      suggested="load", details=result.message)
        elif result.reason == "blocked" and result.own_copy:
            def own_copy(r: str) -> None:
                if r != "copy":
                    return
                try:
                    cfg.make_own_copy(cfg.main)
                    again = profiles.plan(cfg, plan.profile)
                except (OSError, ProfileError) as exc:
                    self._error(_("Profile not loaded"), str(exc))
                    return
                self.blocker = profiles.blocker(cfg)
                self.apply(again, accept_warnings=accept_warnings)

            self._ask(_("Create your own copy?"),
                      _("The configuration is a link to a file you cannot change. UmbrielMod can replace the link "
                        "with a copy of its own that you can edit; the linked file stays as it is, and a backup is "
                        "made first. A tool that manages the link (e.g. Home Manager) may complain or put it back."),
                      [("cancel", _("Cancel")), ("copy", _("Create copy and load"))], own_copy, suggested="copy",
                      details=f"{cfg.main.abs_path} → {cfg.main.real_path}")
        else:
            heading = _("Profile not loaded")
            if result.reason == "invalid":
                heading = _("Umbriel reports errors – profile not loaded")
            self._error(heading, result.message)
        return False

    # ----------------------------------------------------------------- rename, delete

    def rename(self, p: Profile) -> None:
        def renamed(name: str) -> None:
            try:
                profiles.rename(p, name)
            except ProfileError as exc:
                self._error(_("Profile not renamed"), str(exc))
                return
            self.refresh()

        self._ask_name(_("Rename profile"), p.name, renamed)

    def delete(self, p: Profile) -> None:
        def answered(r: str) -> None:
            if r == "delete":
                try:
                    profiles.delete(p)
                except OSError as exc:
                    self._error(_("Profile not deleted"), str(exc))
                self.refresh()

        self._ask(_("Delete profile?"), _("“{name}” is deleted for good; the configuration stays as it is.")
                  .format(name=p.name), [("cancel", _("Cancel")), ("delete", _("Delete"))], answered,
                  destructive=("delete",))

    # ----------------------------------------------------------------- export, import

    def choose_export(self, p: Profile) -> None:
        dlg = Gtk.FileDialog(title=_("Export profile"), initial_name=profiles.slugify(p.name) + profiles.EXTENSION)

        def done(d, res) -> None:
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return  # cancelled
            if f is not None and f.get_path():
                self.export(p, Path(f.get_path()))

        dlg.save(self.win, None, done)

    def export(self, p: Profile, dest: Path) -> None:
        try:
            profiles.export(p, dest)
        except OSError as exc:
            self._error(_("Profile not exported"), str(exc))
            return
        self.win.toast(_("Profile exported to {path}").format(path=dest))

    def choose_import(self, *, folder: bool) -> None:
        dlg = Gtk.FileDialog(title=_("Import profile"))
        if not folder:
            flt = Gtk.FileFilter(name=_("UmbrielMod profiles"))
            flt.add_pattern("*.tar.gz")
            flt.add_pattern("*.tgz")
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(flt)
            dlg.set_filters(filters)

        def done(d, res) -> None:
            try:
                f = d.select_folder_finish(res) if folder else d.open_finish(res)
            except GLib.Error:
                return
            if f is not None and f.get_path():
                self.import_from(Path(f.get_path()))

        if folder:
            dlg.select_folder(self.win, None, done)
        else:
            dlg.open(self.win, None, done)

    def import_from(self, path: Path, *, name: str | None = None, overwrite: bool = False) -> Profile | None:
        try:
            p = profiles.import_source(path, name=name, overwrite=overwrite)
        except ProfileExists as exc:
            taken = exc.existing.name

            def answered(r: str) -> None:
                if r == "replace":
                    self.import_from(path, name=name, overwrite=True)
                elif r == "rename":
                    self._ask_name(_("Import as"), taken, lambda n: self.import_from(path, name=n))

            self._ask(_("Replace profile?"), str(exc),
                      [("cancel", _("Cancel")), ("rename", _("Other name…")), ("replace", _("Replace"))],
                      answered, destructive=("replace",))
            return None
        except ProfileError as exc:
            self._error(_("Profile not imported"), str(exc))
            return None
        self.refresh()
        self.win.toast(_("Profile “{name}” imported – check its changes before loading it").format(name=p.name))
        return p
