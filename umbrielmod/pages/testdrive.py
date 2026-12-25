"""The "Umbriel Test Drive" page: build an upstream pull request, branch or
commit with Nix or from source, start it from a TTY or the login screen, edit
and validate its config copy.

Hidden by default (Menu → Show Test Drive (Danger Zone)). The backend is
``umbrielmod.testdrive``; this page only shows it.
"""

from __future__ import annotations

import datetime as _dt
import threading
from collections.abc import Callable

from gi.repository import Adw, GLib, Gtk, Pango

from .. import settings, testdrive, umbriel
from .. import testdrive_source as source
from ..i18n import _
from ..testdrive import Build, BuildProcess, Meta, MissingDependencies, Ref, TestDriveError
from ..widgets import esc

# Builds started in this process, by id: they outlive the page (a window
# rebuilt for another language or edit target finds them again).
RUNNING: dict[str, BuildProcess] = {}

POLL_MS = 500
LOG_TAIL = 200_000  # characters of a log shown at most


def status_text(build: Build) -> str:
    return {"building": _("Building…"), "ok": _("Built"), "failed": _("Build failed"),
            "cancelled": _("Build cancelled")}.get(build.status, build.status)


def state_text(state: str) -> str:
    return {"open": _("Open, not merged yet"), "draft": _("Draft"), "merged": _("Merged"),
            "closed": _("Closed")}.get(state, state)


def when_text(iso: str) -> str:
    try:
        return _dt.datetime.fromisoformat(iso).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso


def _in_thread(work: Callable[[], object], done: Callable[[object], None]) -> None:
    """``work()`` in a thread, ``done(result or exception)`` in the main loop."""

    def run():
        try:
            result = work()
        except Exception as exc:  # shown to the user, never lost
            result = exc
        GLib.idle_add(lambda: done(result) or False)

    threading.Thread(target=run, daemon=True).start()


def _label(text: str, **kwargs) -> Gtk.Label:
    return Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, **kwargs)


class TestDrivePage(Adw.PreferencesPage):
    __test__ = False

    def __init__(self, ctx, window):
        super().__init__()
        self.ctx = ctx
        self.window = window
        self._looked_up: tuple[Ref, str, Meta] | None = None
        self._watched: BuildProcess | None = None
        self._log_offset = 0
        self._timer = 0
        self._stop: source.Stopper | None = None  # ends the preparation of a build
        self._preparing = 0  # timer pulsing while the configuration is copied (0: not preparing)
        self._build_rows: list[Gtk.Widget] = []
        self._news: dict[str, object] = {}  # build id -> what upstream says (None: asked, no answer yet)
        self._news_rows: dict[str, Adw.ActionRow] = {}  # the rows for it; each refresh makes new ones
        self._syncing = False
        self._orphans_row: Gtk.Widget | None = None
        self.backends = testdrive.backends()

        # ---- danger zone: what building someone else's code means, before anything else
        danger = Adw.PreferencesGroup()
        self.danger_row = Adw.ActionRow(title=_("Danger zone"), use_markup=False, css_classes=["error"],
                                        subtitle=_(
            "The Test Drive builds code from pull requests, branches and commits that nobody has checked for "
            "you and runs it as your user, with access to your files. Builds, configuration copies and "
            "sessions are kept apart as well as possible, but that cannot rule out damage. Only build what "
            "you trust."))
        self.danger_row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["error"],
                                             accessible_role=Gtk.AccessibleRole.PRESENTATION))
        danger.add(self.danger_row)
        self.add(danger)

        intro = Adw.PreferencesGroup(
            title=_("Test Drive (Danger Zone)"),
            description=esc(_("Build a pull request, branch or commit of Umbriel and start it in a separate "
                              "session, from a TTY or the login screen. The installed Umbriel and your "
                              "configuration stay untouched: each build runs on a copy of the configuration.")))
        self.add(intro)
        if not self.backends:
            intro.add(Adw.ActionRow(title=_("Builds are not possible here"), use_markup=False, subtitle=_(
                "The Test Drive builds with Nix (NixOS, or Nix with flakes on another system) or from source "
                "on {distributions}. Neither was found.").format(distributions=source.SUPPORTED)))
        self.edit_for = Adw.ComboRow(title=_("Edit for"), subtitle=esc(_(
            "Schema, validation and the configuration edited by UmbrielMod")))
        self.edit_for.connect("notify::selected", self._on_edit_for)
        intro.add(self.edit_for)

        # ---- a new build
        new = Adw.PreferencesGroup(title=_("New build"))
        if len(self.backends) > 1:
            new.set_description(esc(_(
                "Nix fetches what it can from its cache. From source compiles Umbriel with Meson in your home "
                "directory; it needs the build dependencies from your distribution.")))
        self.add(new)
        self.backend_row = Adw.ComboRow(title=_("Build"), use_subtitle=False, visible=len(self.backends) > 1,
                                        model=Gtk.StringList.new([self._backend_text(b) for b in self.backends]))
        wanted = settings.get(testdrive.BACKEND_SETTING)
        if wanted in self.backends:
            self.backend_row.set_selected(self.backends.index(wanted))
        self.backend_row.connect("notify::selected", self._on_backend)
        new.add(self.backend_row)
        self.entry = Adw.EntryRow(title=_("Pull request, branch or commit"), show_apply_button=True,
                                  sensitive=bool(self.backends))
        self.entry.set_tooltip_text(_("For example #753, main or 1a2b3c4"))
        self.entry.connect("apply", lambda *_a: self.look_up())
        self.entry.connect("entry-activated", lambda *_a: self.look_up())
        new.add(self.entry)
        self.lookup_spinner = Adw.Spinner(visible=False)
        self.entry.add_suffix(self.lookup_spinner)

        self.preview = Adw.PreferencesGroup(title=_("Before building"), visible=False)
        self.add(self.preview)
        self.p_title = Adw.ActionRow(use_markup=False)
        self.p_title.set_subtitle_selectable(True)
        self.p_state = Adw.ActionRow(title=_("State"), use_markup=False)
        self.p_commit = Adw.ActionRow(title=_("Commit"), use_markup=False, subtitle_selectable=True)
        self.p_commit.add_css_class("property")
        diff = Gtk.Button(label=_("Show changes"), valign=Gtk.Align.CENTER)
        diff.update_property([Gtk.AccessibleProperty.LABEL], [_("Show the changes on GitHub")])
        diff.connect("clicked", lambda *_a: self._looked_up and self.ctx.open_uri(self._looked_up[2].diff_url))
        self.p_commit.add_suffix(diff)
        self.p_warning = Adw.ActionRow(use_markup=False, css_classes=["warning"])
        self.p_warning.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic",
                                            accessible_role=Gtk.AccessibleRole.PRESENTATION))
        self.p_warning.set_subtitle(_("Building and starting it runs that code. Only build what you trust."))
        # the first build of each source needs this tick (remembered per pull request, branch or commit)
        self.risk_check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self.risk_row = Adw.ActionRow(title=_("I understand the risk"), use_markup=False,
                                      activatable_widget=self.risk_check, subtitle=_(
            "Required before the first build of a pull request, branch or commit: it runs as your user and "
            "can damage your files and system."))
        self.risk_row.add_prefix(self.risk_check)
        self.risk_check.connect("notify::active", lambda *_a: self._update_build_btn())
        for row in (self.p_title, self.p_state, self.p_commit, self.p_warning, self.risk_row):
            self.preview.add(row)
        self.build_btn = Gtk.Button(label=_("Build…"), halign=Gtk.Align.END, margin_top=12,
                                    css_classes=["suggested-action", "pill"])
        self.build_btn.connect("clicked", lambda *_a: self.confirm_build())
        self.preview.add(self.build_btn)

        # ---- the running build
        self.progress = Adw.PreferencesGroup(title=_("Build in progress"), visible=False)
        self.add(self.progress)
        self.bar = Gtk.ProgressBar(pulse_step=0.05, margin_bottom=6, show_text=True)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [_("Build progress")])
        self.progress.add(self.bar)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=6, bottom_margin=6,
                                     left_margin=8, right_margin=8)
        self.log_view.update_property([Gtk.AccessibleProperty.LABEL], [_("Build log")])
        self.log_scroll = Gtk.ScrolledWindow(child=self.log_view, min_content_height=220, max_content_height=220,
                                             css_classes=["card"])
        self.progress.add(self.log_scroll)
        self.cancel_btn = Gtk.Button(label=_("Cancel build"), halign=Gtk.Align.END, margin_top=12,
                                     css_classes=["destructive-action", "pill"])
        self.cancel_btn.connect("clicked", lambda *_a: self.cancel_build())
        self.progress.add(self.cancel_btn)

        # ---- builds
        self.builds_group = Adw.PreferencesGroup(title=_("Builds"))
        self.add(self.builds_group)
        self.refresh()
        running = next((p for p in RUNNING.values() if p.poll() is None), None)
        if running is not None:
            self._watch(running)

    @staticmethod
    def _backend_text(backend: str) -> str:
        return {"nix": _("With Nix"), "source": _("From source")}.get(backend, backend)

    def backend(self) -> str:
        """How the next build is made."""
        if not self.backends:
            return "nix"
        idx = self.backend_row.get_selected()
        return self.backends[idx] if 0 <= idx < len(self.backends) else self.backends[0]

    def _on_backend(self, *_a) -> None:
        settings.set(testdrive.BACKEND_SETTING, self.backend())

    # ----------------------------------------------------------------- list

    def refresh(self) -> None:
        for row in self._build_rows:
            self.builds_group.remove(row)
        self._build_rows.clear()
        if self._orphans_row is not None:
            self.builds_group.remove(self._orphans_row)
            self._orphans_row = None
        builds = testdrive.list_builds()
        for build in builds:
            row = self._build_row(build)
            self.builds_group.add(row)
            self._build_rows.append(row)
        if not builds:
            row = Adw.ActionRow(title=_("No builds yet"))
            self.builds_group.add(row)
            self._build_rows.append(row)
        orphans = testdrive.orphaned_entries() if testdrive.session_entries_supported() else []
        if orphans:
            self._orphans_row = self._orphans(orphans)
            self.builds_group.add(self._orphans_row)
        self._sync_edit_for(builds)

    def _orphans(self, entries: list) -> Adw.ActionRow:
        """Login-screen entries whose build is gone, with a button to remove them."""
        row = Adw.ActionRow(title=_("Login screen entries without a build"), use_markup=False,
                            subtitle=", ".join(p.name for p in entries), css_classes=["warning"])
        row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", accessible_role=Gtk.AccessibleRole.PRESENTATION))
        btn = Gtk.Button(label=_("Remove…"), valign=Gtk.Align.CENTER)
        btn.update_property([Gtk.AccessibleProperty.LABEL], [_("Remove the login screen entries without a build")])
        btn.connect("clicked", lambda *_a: self.remove_orphans(entries))
        row.add_suffix(btn)
        return row

    def remove_orphans(self, entries: list) -> None:
        def answered(response: str) -> None:
            if response != "remove":
                return

            def done(result) -> None:
                if isinstance(result, Exception):
                    self.window.error_dialog(_("Could not remove the login screen entries"), str(result))
                else:
                    self.ctx.toast(_("Login screen entries removed"))
                self.refresh()

            _in_thread(lambda: testdrive.remove_orphaned_entries(entries), done)

        self.window._ask(
            _("Remove the login screen entry {name}?").format(name=entries[0].name) if len(entries) == 1 else
            _("Remove {n} login screen entries?").format(n=len(entries)),
            _("Their builds are gone, so they would only start an error. Removing them needs your password."),
            [("cancel", _("Cancel")), ("remove", _("Remove"))], answered,
            details="\n".join(str(p) for p in entries), destructive=("remove",))

    def _sync_edit_for(self, builds: list[Build]) -> None:
        if umbriel.in_test_session() and self.ctx.build is not None:
            # this session runs the build: UmbrielMod edits for it until the session ends
            self._edit_builds = [self.ctx.build]
            self._syncing = True
            self.edit_for.set_model(Gtk.StringList.new([_("System Umbriel"), self.ctx.build.label()]))
            self.edit_for.set_selected(1)
            self._syncing = False
            self.edit_for.set_sensitive(False)
            self.edit_for.set_subtitle(esc(_("This test session runs this build. To edit for the system "
                                             "Umbriel, log out and use UmbrielMod in your normal session.")))
            return
        self._edit_builds = [b for b in builds if b.status == "ok"]
        labels = [_("System Umbriel")] + [b.label() for b in self._edit_builds]
        current = self.ctx.build
        selected = next((i + 1 for i, b in enumerate(self._edit_builds) if current and b.id == current.id), 0)
        self._syncing = True
        self.edit_for.set_model(Gtk.StringList.new(labels))
        self.edit_for.set_selected(selected)
        self._syncing = False

    def _on_edit_for(self, *_a) -> None:
        if self._syncing:
            return
        idx = self.edit_for.get_selected()
        build = self._edit_builds[idx - 1] if 0 < idx <= len(self._edit_builds) else None
        if (build.id if build else None) == (self.ctx.build.id if self.ctx.build else None):
            return
        self._syncing = True  # back to the current one until the switch really happens
        self.edit_for.set_selected(next((i + 1 for i, b in enumerate(self._edit_builds)
                                         if self.ctx.build and b.id == self.ctx.build.id), 0))
        self._syncing = False
        self.window.edit_for(build)

    def _build_row(self, build: Build) -> Gtk.Widget:
        title = f"{build.label()}: {build.title}" if build.title else build.label()
        parts = [status_text(build), when_text(build.created)]
        if build.status == "ok":
            parts.append(testdrive.human_size(build.size()))
        if build.backend == "source" or len(self.backends) > 1:
            parts.append(_("from source") if build.backend == "source" else _("with Nix"))
        if self.ctx.build and self.ctx.build.id == build.id:
            parts.insert(0, _("Editing for this build"))
        row = Adw.ExpanderRow(title=title, subtitle=" · ".join(parts), use_markup=False)
        icon = {"ok": "object-select-symbolic", "building": "content-loading-symbolic",
                "failed": "dialog-error-symbolic", "cancelled": "process-stop-symbolic"}.get(build.status)
        if icon:
            image = Gtk.Image(icon_name=icon)
            image.update_property([Gtk.AccessibleProperty.LABEL], [status_text(build)])
            row.add_prefix(image)
        details = [build.sha]
        if build.author:
            details.append(_("by {author}").format(author=build.author))
        if build.state:
            details.append(state_text(build.state))
        info = Adw.ActionRow(title=_("Commit"), subtitle=" · ".join(details), use_markup=False,
                             subtitle_selectable=True)
        if build.diff_url:
            link = Gtk.Button(label=_("Show changes"), valign=Gtk.Align.CENTER, css_classes=["flat"])
            link.update_property([Gtk.AccessibleProperty.LABEL], [_("Show the changes on GitHub")])
            link.connect("clicked", lambda *_a: self.ctx.open_uri(build.diff_url))
            info.add_suffix(link)
        row.add_row(info)

        news = Adw.ActionRow(visible=False, use_markup=False, css_classes=["warning"])
        news.add_prefix(Gtk.Image(icon_name="software-update-available-symbolic",
                                  accessible_role=Gtk.AccessibleRole.PRESENTATION))
        row.add_row(news)  # its buttons follow from what upstream says (_show_news)

        if build.status == "ok":
            script = build.start_script.is_file() or build.write_start_script()
            start = Adw.ActionRow(title=_("Start from a TTY"), use_markup=False, subtitle=_(
                "Switch to a free text console (for example Ctrl+Alt+F3), log in and run this command. "
                "Log out of it to get back; your normal session stays as it is."))
            row.add_row(start)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=12, margin_end=12,
                          margin_top=6, margin_bottom=6)
            box.append(self.window._command_row(build.tty_path() if script else build.start_command()))
            if script and build.home_link_blocked():  # never replaced: the long path instead
                taken = Gtk.Label(label=_("~/{name} exists and was not made by UmbrielMod, so it is left alone "
                                          "and the full path is shown.").format(name=build.home_link.name),
                                  wrap=True, xalign=0, margin_start=12, css_classes=["dim-label", "caption"])
                box.append(taken)
            if script:  # what the script runs, for transparency
                runs = Gtk.Label(label=_("It runs: {command}").format(command=build.start_command()),
                                 wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0,
                                 margin_start=12, css_classes=["dim-label", "monospace"])
                small = Pango.AttrList()
                small.insert(Pango.attr_scale_new(0.8))  # the caption class does not shrink monospace text
                runs.set_attributes(small)
                box.append(runs)
            row.add_row(Gtk.ListBoxRow(activatable=False, child=box))
            self._autostart_rows(row, build)
            self._button_row(row, _("Check configuration"), "emblem-ok-symbolic", lambda: self.check(build))
            if not umbriel.in_test_session() and not (self.ctx.build and self.ctx.build.id == build.id):
                self._button_row(row, _("Edit for this build"), "document-edit-symbolic",
                                 lambda: self.window.edit_for(build))
            if not testdrive.session_entries_supported():
                self._button_row(row, _("Session entry for NixOS"), "list-add-symbolic",
                                 lambda: self.show_snippet(build))
            elif testdrive.has_session_entry(build):
                self._button_row(row, _("Remove from the login screen"), "list-remove-symbolic",
                                 lambda: self.remove_session_entry(build))
            else:
                self._button_row(row, _("Add to the login screen…"), "list-add-symbolic",
                                 lambda: self.add_session_entry(build))
        elif build.status in ("failed", "cancelled"):
            self._button_row(row, _("Build again"), "view-refresh-symbolic", lambda: self.rebuild(build))
        if build.status == "building" and build.id not in RUNNING:
            if not build.is_preparing():
                self._button_row(row, _("Cancel build"), "process-stop-symbolic", lambda: self.cancel_build(build))
        self._button_row(row, _("Show log"), "text-x-generic-symbolic", lambda: self.show_log(build))
        if build.status != "building":
            remove = self._button_row(row, _("Remove"), "user-trash-symbolic", lambda: self.remove(build))
            remove.add_css_class("destructive-action")
        if build.status == "ok" and build.kind != "commit":
            self._news_rows[build.id] = news
            if build.id in self._news:
                self._show_news(news, build, self._news[build.id])
            else:
                self._news[build.id] = None
                _in_thread(lambda: testdrive.news(build), lambda found: self._got_news(build, found))
        return row

    def _autostart_rows(self, row: Adw.ExpanderRow, build: Build) -> None:
        """A switch per autostart entry of the config copy: started in the test
        session or not (all off at first; UmbrielMod always starts)."""
        testdrive.set_autostart_keys(build, testdrive.autostart_keys(self.ctx.schema))
        commands = list(dict.fromkeys(c for _k, c in testdrive.autostart_entries(build)))
        head = Adw.ActionRow(title=_("Autostart in the test session"), use_markup=False, subtitle=_(
            "Programs your configuration starts with the session. Only those switched on start in the test "
            "session, so the session you left keeps running undisturbed; UmbrielMod always starts. The "
            "configuration copy keeps all of them.") if commands else _(
            "Your configuration starts no programs with the session. UmbrielMod always starts."))
        row.add_row(head)
        switches: list[tuple[str, Adw.SwitchRow]] = []

        def changed(*_a) -> None:
            testdrive.set_autostart(build, [c for c, sw in switches if sw.get_active()])

        for command in commands:
            program, args = testdrive.autostart_label(command)
            sw = Adw.SwitchRow(title=program, subtitle=args, use_markup=False, active=command in build.autostart,
                               tooltip_text=command, subtitle_lines=1)
            sw.update_property([Gtk.AccessibleProperty.DESCRIPTION], [_("Start in the test session")])
            sw.connect("notify::active", changed)
            switches.append((command, sw))
            row.add_row(sw)

    def _button_row(self, row: Adw.ExpanderRow, title: str, icon: str, action: Callable[[], None]) -> Adw.ButtonRow:
        button = Adw.ButtonRow(title=title, start_icon_name=icon)
        button.connect("activated", lambda *_a: action())
        row.add_row(button)
        return button

    def _got_news(self, build: Build, found) -> None:
        self._news[build.id] = found
        self._show_news(self._news_rows[build.id], build, found)

    def _show_news(self, row: Adw.ActionRow, build: Build, found) -> None:
        """What changed upstream, with what can be built of it: the new head of
        the pull request or branch, and the branch a pull request was merged into."""
        if not (isinstance(found, testdrive.News) and found):
            return
        row.set_title(found.message(build))
        if found.new_head:
            ref = f"#{build.ref}" if build.kind == "pr" else build.ref
            btn = Gtk.Button(label=_("Build new state…"), valign=Gtk.Align.CENTER)
            btn.update_property([Gtk.AccessibleProperty.LABEL], [_("Build the new state of {build}").format(
                build=build.label())])
            btn.connect("clicked", lambda *_a: self._look_up_text(ref, then_build=True))
            row.add_suffix(btn)
        if found.state == "merged" and found.base:
            btn = Gtk.Button(label=_("Build {branch}…").format(branch=found.base), valign=Gtk.Align.CENTER)
            btn.connect("clicked", lambda *_a: self._look_up_text(found.base, then_build=True))
            row.add_suffix(btn)
        row.set_visible(True)

    # ----------------------------------------------------------------- look up and build

    def _look_up_text(self, text: str, *, then_build: bool = False) -> None:
        """Look ``text`` up as if typed; ``then_build``: ask to build it right away."""
        self.entry.set_text(text)
        self.look_up(then_build=then_build)
        self.entry.grab_focus()

    def look_up(self, *, then_build: bool = False) -> None:
        text = self.entry.get_text()
        try:
            ref = testdrive.parse_ref(text)
        except TestDriveError as exc:
            self.ctx.toast(str(exc))
            return
        self.lookup_spinner.set_visible(True)
        self.entry.set_sensitive(False)

        def work():
            sha = testdrive.resolve(ref)
            return ref, sha, testdrive.metadata(ref, sha)

        _in_thread(work, lambda result: self._looked_up_done(result, then_build=then_build))

    def _looked_up_done(self, result, *, then_build: bool = False) -> None:
        self.lookup_spinner.set_visible(False)
        self.entry.set_sensitive(True)
        if isinstance(result, Exception):
            self.preview.set_visible(False)
            self._looked_up = None
            self.ctx.toast(str(result))
            return
        ref, sha, meta = result
        self._looked_up = result
        self.p_title.set_title(f"{ref.label()}: {meta.title}" if meta.title else
                               _("{ref} (GitHub could not be asked for details)").format(ref=ref.label()))
        by = [_("by {author}").format(author=meta.author)] if meta.author else []
        if meta.base:
            by.append(_("into {branch}").format(branch=meta.base))
        self.p_title.set_subtitle(" · ".join(by))
        self.p_state.set_subtitle(state_text(meta.state) if meta.state else "—")
        self.p_state.set_visible(ref.kind == "pr")
        self.p_commit.set_subtitle(sha)
        self.p_warning.set_title(self._warning(meta))
        accepted = testdrive.risk_accepted(ref)
        self.risk_check.set_active(False)
        self.risk_row.set_visible(not accepted)
        self._update_build_btn()
        self.preview.set_visible(True)
        (self.build_btn if accepted else self.risk_check).grab_focus()
        if then_build and accepted:  # the preview, filled above, is what the question is about
            self.scroll_to_top()
            self.confirm_build()

    def _risk_ok(self) -> bool:
        """The looked-up source may be built: its risk was accepted before, or now."""
        if self._looked_up is None:
            return False
        return not self.risk_row.get_visible() or self.risk_check.get_active()

    def _update_build_btn(self) -> None:
        self.build_btn.set_sensitive(not self._preparing and self._risk_ok())

    @staticmethod
    def _warning(meta: Meta) -> str:
        return (_("This runs code from {author} with your user rights.").format(author=meta.author) if meta.author
                else _("This runs code of an unknown author with your user rights."))

    def confirm_build(self) -> None:
        if self._looked_up is None:
            return
        if not self._risk_ok():  # the button is locked; this is for every other way in
            self.ctx.toast(_("Tick “I understand the risk” first."))
            return
        self._ask_build(*self._looked_up)

    def _ask_build(self, ref: Ref, sha: str, meta: Meta) -> None:
        """Ask to build a source whose risk was accepted, whatever is looked up meanwhile."""
        if self._preparing or any(p.poll() is None for p in RUNNING.values()):
            self.ctx.toast(_("A build is running already – wait for it or cancel it."))
            return
        backend = self.backend()
        if backend == "source":
            how = _("UmbrielMod fetches commit {sha}, checks the build dependencies and compiles it with Meson "
                    "in your home directory, without root; this may take several minutes and some hundred "
                    "megabytes. Your configuration is copied for it.").format(sha=sha[:12])
        else:
            how = _("Nix builds commit {sha} locally; the first build may take several minutes and some hundred "
                    "megabytes. Your configuration is copied for it.").format(sha=sha[:12])
        self.window._ask(
            _("Build {ref}?").format(ref=ref.label()), self._warning(meta) + "\n\n" + how,
            [("cancel", _("Cancel")), ("build", _("Build"))],
            lambda r: r == "build" and self._confirmed(ref, sha, meta, backend), suggested="build")

    def _confirmed(self, ref: Ref, sha: str, meta: Meta, backend: str) -> None:
        testdrive.accept_risk(ref)  # its first build: not asked again for this source
        if self._looked_up is not None and self._looked_up[0] == ref:
            self.risk_row.set_visible(False)
        self.start_build(ref, sha, meta, backend)

    def rebuild(self, build: Build) -> None:
        meta = Meta(title=build.title, author=build.author, state=build.state, base=build.base, url=build.url,
                    diff_url=build.diff_url)
        self._ask_build(build.ref_obj, build.sha, meta)  # it has a build: its risk was accepted then

    def start_build(self, ref: Ref, sha: str, meta: Meta, backend: str = "nix") -> None:
        """Copy the configuration (a source build: fetch and check its
        dependencies first) and start the build, in a thread: a large config
        directory or a slow network must not freeze the window."""
        if self._preparing:
            return
        config_path = self.ctx.system_config
        self._busy(_("Fetching the source of {ref}").format(ref=ref.label()) if backend == "source" else
                   _("Copying your configuration for {ref}").format(ref=ref.label()))

        stop = self._stop = source.Stopper()
        self.cancel_btn.set_sensitive(True)

        def show(text: str) -> bool:
            if self._preparing:  # still preparing this build
                self.bar.set_text(text)
            return False

        def progress(text: str) -> None:
            GLib.idle_add(show, text)

        def work():
            build = testdrive.prepare_build(ref, sha, meta, config_path, backend, progress, stop=stop)
            proc = BuildProcess(build)
            proc.start()
            if stop.stopped:  # cancelled at the last moment
                proc.cancel()
            return proc

        _in_thread(work, lambda result: self._build_started(result, (ref, sha, meta, backend)))

    def _busy(self, text: str) -> None:
        """The progress group with a pulsing bar and ``text``, before a build runs."""
        self.build_btn.set_sensitive(False)
        self.log_view.get_buffer().set_text("")
        self.bar.set_text(text)
        self.cancel_btn.set_sensitive(False)
        self.progress.set_visible(True)
        self._preparing = GLib.timeout_add(POLL_MS, lambda: self.bar.pulse() or True)

    def _idle(self) -> None:
        if self._preparing:
            GLib.source_remove(self._preparing)
        self._preparing, self._stop = 0, None
        self._update_build_btn()
        self.progress.set_visible(self._watched is not None)

    def _build_started(self, result, request: tuple | None = None) -> None:
        self._idle()
        if isinstance(result, Exception):
            self.refresh()
            if isinstance(result, source.Stopped):
                self.ctx.toast(str(result))
            elif isinstance(result, MissingDependencies) and request is not None and self.get_root() is not None:
                self.missing_dependencies(result, request)
            elif self.get_root() is not None:
                self.window.error_dialog(_("Cannot build"), str(result))
            else:
                self.ctx.toast(str(result))
            return
        proc = result
        build = proc.build
        RUNNING[build.id] = proc
        if request is None or self._looked_up is None or self._looked_up[:2] == request[:2]:
            self.preview.set_visible(False)
            self.entry.set_text("")
        self._watch(proc)
        self.refresh()

    def missing_dependencies(self, missing: MissingDependencies, request: tuple) -> None:
        """What a source build needs and is not installed, before anything is
        compiled; with the packages to install (only when asked: pkexec)."""
        pkgs, unknown = missing.packages()
        lines = [p.text() for p in missing.problems]
        body = (_("A build dependency is missing or too old for this commit. Nothing was built.")
                if len(missing.problems) == 1 else
                _("{n} build dependencies are missing or too old for this commit. Nothing was built.").format(
                    n=len(missing.problems)))
        if missing.distro is None:
            body += "\n\n" + _("Install them with your package manager, then build again.")
        elif missing.unavailable:
            # apt would install older versions and the build would fail after the password
            body += "\n\n" + _("Your package sources do not offer every package in a version this commit "
                               "accepts, so nothing is installed. On Debian 13 and Ubuntu 26.04, wlroots 0.20 "
                               "and the newer libraries come from the APT repository named in Umbriel's "
                               "installation guide: {url}").format(url=source.INSTALL_GUIDE)
            lines += ["", *(u.text() for u in missing.unavailable)]
            pkgs = []  # no install offer: it could not complete the build
        elif pkgs:
            body += "\n\n" + _("UmbrielMod can install them with {manager} (it asks for your password), or "
                               "run the command below in a terminal and build again.").format(
                manager=missing.distro.manager)
            lines += ["", source.install_command(missing.distro, pkgs)]
            if any(p.found for p in missing.problems):
                body += "\n\n" + _("A package that is installed but too old needs a system update.")
        if unknown:
            body += "\n\n" + _("No package is known for: {names}").format(
                names=", ".join(n if source.valid_name(n) else repr(n) for n in unknown))
        responses = [("cancel", _("Cancel"))]
        if missing.distro is not None and pkgs:
            responses.append(("install", _("Install and build")))

        def answered(response: str) -> None:
            if response == "install" and missing.distro is not None:
                self.install_and_build(missing.distro, pkgs, request)

        self.window._ask(_("Missing build dependencies"), body, responses, answered,
                         details="\n".join(lines), suggested="install" if len(responses) > 1 else None)

    def install_and_build(self, distro: source.Distro, pkgs: list[str], request: tuple) -> None:
        """Install ``pkgs`` with pkexec, then start the build that needed them."""
        self._busy(_("Installing packages with {manager}").format(manager=distro.manager))

        def done(result) -> None:
            self._idle()
            if isinstance(result, Exception):
                self.window.error_dialog(_("Could not install the packages"), str(result))
                return
            self.start_build(*request)

        _in_thread(lambda: source.install(distro, pkgs), done)

    def _watch(self, proc: BuildProcess) -> None:
        self._watched = proc
        self._log_offset = 0
        self.log_view.get_buffer().set_text("")
        self.bar.set_text(_("Building {build}").format(build=proc.build.label()))
        self.progress.set_visible(True)
        self.cancel_btn.set_sensitive(True)
        if not self._timer:
            self._timer = GLib.timeout_add(POLL_MS, self._poll)
        self._poll()

    def _poll(self) -> bool:
        proc = self._watched
        if proc is None or self.get_root() is None:  # the page is gone (window rebuilt)
            self._timer = 0
            return False
        self.bar.pulse()
        self._append_log(proc.build)
        status = proc.poll()
        if status is None:
            return True
        self._timer = 0
        self._watched = None
        RUNNING.pop(proc.build.id, None)
        self.progress.set_visible(False)
        older = testdrive.older_builds(proc.build) if status == "ok" else []
        if older:
            self._offer_removing(proc.build, older)
        else:
            self.ctx.toast({"ok": _("{build} is built"), "failed": _("Building {build} failed – see its log"),
                            "cancelled": _("Build of {build} cancelled")}.get(status, "{build}").format(
                build=proc.build.label()))
        self.refresh()
        return False

    def _offer_removing(self, built: Build, older: list[Build]) -> Adw.Toast:
        """After building a new state: offer to remove the older builds of the same
        pull request or branch (a toast with a button; nothing is removed unasked)."""
        title = (_("{build} is built. Remove the older build {old}?").format(
            build=built.label(), old=older[0].label()) if len(older) == 1 else
            _("{build} is built. Remove the {n} older builds of it?").format(build=built.label(), n=len(older)))
        toast = Adw.Toast(title=esc(title), button_label=_("Remove…"), timeout=15)
        toast.connect("button-clicked", lambda *_a: self.remove(*older))
        self.window.show_toast(toast)
        return toast

    def _append_log(self, build: Build) -> None:
        try:
            with build.log_path.open("rb") as fh:
                fh.seek(self._log_offset)
                data = fh.read()
        except OSError:
            return
        if not data:
            return
        self._log_offset += len(data)
        buf = self.log_view.get_buffer()
        buf.insert(buf.get_end_iter(), data.decode("utf-8", "replace"))
        if buf.get_char_count() > LOG_TAIL:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(buf.get_char_count() - LOG_TAIL))
        adj = self.log_scroll.get_vadjustment()
        GLib.idle_add(lambda: adj.set_value(adj.get_upper()) or False)

    def cancel_build(self, build: Build | None = None) -> None:
        if self._stop is not None and (build is None or build.is_preparing()):
            self.cancel_btn.set_sensitive(False)
            self._stop.stop()
            return
        proc = self._watched if build is None else RUNNING.get(build.id) or testdrive.attach(build)
        if proc is None:
            return
        self.cancel_btn.set_sensitive(False)
        _in_thread(lambda: proc.cancel(), lambda _r: self._cancelled(proc))

    def _cancelled(self, proc: BuildProcess) -> None:
        if self._watched is proc:
            self._poll()
        else:
            RUNNING.pop(proc.build.id, None)
            self.refresh()

    # ----------------------------------------------------------------- build actions

    def check(self, build: Build) -> None:
        self.ctx.toast(_("Checking the configuration copy with {build}…").format(build=build.label()))

        def done(result) -> None:
            if isinstance(result, Exception):
                self.window.error_dialog(_("Could not check the configuration"), str(result))
                return
            base = str(build.config_dir)
            if result.ok and not result.warnings:
                heading, body = _("{build} accepts the configuration").format(build=build.label()), ""
            elif result.ok:
                heading = _("{build} accepts the configuration, with warnings").format(build=build.label())
                body = result.message(base)
            else:
                heading = _("{build} rejects the configuration").format(build=build.label())
                body = result.message(base)
            self.window._ask(heading, _("Checked: {path}").format(path=build.config), [("close", _("Close"))],
                             lambda _r: None, details=body)

        _in_thread(lambda: testdrive.check_config(build), done)

    def remove(self, *builds: Build) -> None:
        def work() -> list[Build]:
            removed = []
            for build in builds:
                try:
                    testdrive.remove_build(build)
                except (TestDriveError, OSError) as exc:
                    exc.removed = removed  # type: ignore[attr-defined]
                    exc.build = build  # type: ignore[attr-defined]
                    raise
                removed.append(build)
            return removed

        def done(result) -> None:
            removed = getattr(result, "removed", []) if isinstance(result, Exception) else result
            for build in removed:
                self.ctx.toast(_("{build} removed").format(build=build.label()))
            if isinstance(result, Exception):
                build = getattr(result, "build", builds[0])
                self.window.error_dialog(_("Could not remove {build}").format(build=build.label()), str(result))
            self.refresh()

        def answered(response: str) -> None:
            if response == "remove":  # in a thread: removing a login-screen entry waits for a password
                _in_thread(work, done)

        body = [_("Deletes the build, its configuration copy and its log.")]
        if any(testdrive.has_session_entry(b) for b in builds):
            body.append(_("Its login screen entry is removed too; that needs your password."))
        if any(b.backend == "nix" for b in builds):
            body.append(_("Nix frees the space at its next garbage collection (nix-collect-garbage)."))
        self.window._ask(
            _("Remove {build}?").format(build=", ".join(b.label() for b in builds)), " ".join(body),
            [("cancel", _("Cancel")), ("remove", _("Remove"))], answered, destructive=("remove",))

    def add_session_entry(self, build: Build) -> None:
        name = testdrive.session_entry_name(build)

        def answered(response: str) -> None:
            if response != "add":
                return

            def done(result) -> None:
                if isinstance(result, Exception):
                    self.window.error_dialog(_("Could not add {build} to the login screen").format(
                        build=build.label()), str(result))
                else:
                    self.ctx.toast(_("“{name}” is on the login screen").format(name=name))
                self.refresh()

            _in_thread(lambda: testdrive.add_session_entry(build), done)

        self.window._ask(
            _("Add {build} to the login screen?").format(build=build.label()),
            _("Your login screen then offers “{name}” as a session. It runs the start script of this build, "
              "like a TTY: its configuration copy, the autostart programs chosen for it and UmbrielMod. Your "
              "default session stays as it is. Writing the entry needs your password; removing the build "
              "removes it too.").format(name=name),
            [("cancel", _("Cancel")), ("add", _("Add"))], answered,
            details=str(source.entry_path(build.id)), suggested="add")

    def remove_session_entry(self, build: Build) -> None:
        def done(result) -> None:
            if isinstance(result, Exception):
                self.window.error_dialog(_("Could not remove {build} from the login screen").format(
                    build=build.label()), str(result))
            else:
                self.ctx.toast(_("{build} removed from the login screen").format(build=build.label()))
            self.refresh()

        _in_thread(lambda: testdrive.remove_session_entry(build), done)

    def show_log(self, build: Build) -> None:
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=8, bottom_margin=8, left_margin=10, right_margin=10)
        view.update_property([Gtk.AccessibleProperty.LABEL], [_("Build log of {build}").format(build=build.label())])
        try:
            text = build.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = _("No log yet.")
        view.get_buffer().set_text(text[-LOG_TAIL:])
        scroll = Gtk.ScrolledWindow(child=view, vexpand=True)
        tv = Adw.ToolbarView(content=scroll)
        tv.add_top_bar(Adw.HeaderBar())
        dlg = Adw.Dialog(title=_("Build log of {build}").format(build=build.label()), content_width=900,
                         content_height=600, child=tv)
        dlg.present(self.window)
        GLib.idle_add(lambda: scroll.get_vadjustment().set_value(scroll.get_vadjustment().get_upper()) or False)

    def show_snippet(self, build: Build) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=24, margin_end=24,
                      margin_top=6, margin_bottom=24)
        box.append(_label(_(
            "NixOS builds its session list from the system configuration, so UmbrielMod cannot add an entry. "
            "To pick this build in the login manager, add it to your configuration as below and rebuild. "
            "It stays pinned to this commit; remove it from the configuration when you are done.")))
        box.append(self.window._command_row(build.nixos_snippet()))
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.set_content(Gtk.ScrolledWindow(child=box, propagate_natural_height=True,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        Adw.Dialog(title=_("Session entry for NixOS"), content_width=820, child=tv).present(self.window)

