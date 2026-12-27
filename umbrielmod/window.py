"""Main window: sidebar navigation, save/undo header, external-change banner."""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import (
    __version__,
    a11y,
    diff_dialog,
    diffview,
    i18n,
    migrate,
    outputs_confirm,
    preview,
    profiles,
    restart,
    runtime_overrides,
    search,
    settings,
    testdrive,
    theme,
    toasts,
    umbriel,
    updater,
)
from . import docs as docsmod
from .context import AppContext
from .diagnostics import Located, count_label, line_of, render_path
from .files_dialog import FilesDialog
from .i18n import N_, _
from .live_check import LiveCheck

# Import every page up front: a self-update may replace the sources while the
# app runs, and lazily imported modules would then mix versions.
from .pages import global_shortcuts as _global_shortcuts  # noqa: F401
from .pages import keybinds as _keybinds  # noqa: F401
from .pages import outputs as _outputs  # noqa: F401
from .pages import permissions as _permissions  # noqa: F401
from .pages import preview_window as _preview_window  # used for PreviewWindow.close_open()
from .pages import raw as _raw  # noqa: F401
from .pages import rules as _rules  # noqa: F401
from .pages import shaders as _shaders_page  # noqa: F401
from .pages import testdrive as _testdrive_page  # noqa: F401
from .pages.schema_page import SchemaPage, entry_summary, group_title
from .profiles_dialog import ProfilesDialog
from .schema import Schema, humanize
from .umbriel import split_action
from .widgets import (
    diagnostics_list,
    doc_button,
    esc,
    find_entry_row,
    find_group,
    find_option_row,
    find_shown_row,
    is_shown,
    present_wide,
    reveal_row,
    update_diagnostics,
)

# (id, title, Tabler icon, sections or factory name, docs page)
PAGES: list[tuple[str, str, str, object, str]] = [
    ("outputs", N_("Outputs"), "device-desktop", "outputs", "outputs"),
    ("input", N_("Input"), "keyboard", ["input"], "input"),
    ("keybinds", N_("Keybinds"), "command", "keybinds", "keybinds"),
    # only with an Umbriel whose schema has [global_shortcuts] (see MainWindow._page_visible)
    ("global_shortcuts", N_("Global shortcuts"), "world", "global_shortcuts", "configuration"),
    ("appearance", N_("Appearance"), "palette", ["appearance", "colors"], "appearance"),
    ("layout", N_("Layout"), "layout-columns", ["layout"], "layout"),
    ("workspaces", N_("Workspaces"), "stack-2",
     ["workspaces", "workspace", "overview", "hot_corners", "scratchpad"], "workspaces"),
    ("animation", N_("Animations"), "player-play", ["animation"], "animation"),
    ("window_rule", N_("Window rules"), "app-window", "rules", "window-rules"),
    ("layer_rule", N_("Layer rules"), "layers-subtract", "layer_rules", "layer-rules"),
    ("shaders", N_("Effects & shaders"), "sparkles", "shaders", "effects"),
    ("permissions", N_("Permissions"), "shield-lock", "permissions", "security"),
    ("general", N_("General"), "settings",
     ["general", "environment", "events", "screencast", "include", "drm", "security_context_rule"], "configuration"),
    ("raw", N_("Raw editor"), "code", "raw", "configuration"),
    ("backups", N_("Backups"), "history", "backups", ""),
    # hidden unless turned on in the menu (testdrive.SETTING) or a build is edited for
    ("testdrive", N_("Test Drive (Danger Zone)"), "flask", "testdrive", ""),
]
_GENERAL = next(spec for pid, _t, _i, spec, _d in PAGES if pid == "general")  # before sections are added

UPDATE_INTERVAL = 6 * 60 * 60  # seconds between background update checks (they only offer, never install)

CUSTOM_SECTIONS = {"output", "keybinds", "effects", "window_rule", "layer_rule", "global_shortcuts"}

# top-level sections shown by the pages with their own editor (by factory name in PAGES)
FACTORY_SECTIONS = {"outputs": ("output",), "keybinds": ("keybinds",), "rules": ("window_rule",),
                    "layer_rules": ("layer_rule",), "shaders": ("effects",), "global_shortcuts": ("global_shortcuts",)}


def unassigned_sections(sections: list[str]) -> list[str]:
    """Sections no page shows yet (the General page takes them)."""
    assigned = {s for _pid, _title, _icon, spec, _doc in PAGES if isinstance(spec, list) for s in spec}
    return [s for s in sections if s not in assigned | CUSTOM_SECTIONS]


def page_for_section(section: str | None) -> str:
    """The page that shows a top-level section; the raw editor for anything else."""
    if section:
        for pid, _title, _icon, spec, _doc in PAGES:
            if isinstance(spec, list) and section in spec:
                return pid
        for pid, _title, _icon, spec, _doc in PAGES:
            if isinstance(spec, str) and section in FACTORY_SECTIONS.get(spec, ()):
                return pid
    return "raw"


def _unselect_on_first_focus(label: Gtk.Label) -> Gtk.Label:
    """A dialog focuses its first selectable label, and GTK then selects all of
    it (gtk-label-select-on-focus): drop that once. Selecting with the mouse and
    copying keep working."""

    def unselect(lbl, _pspec):
        if lbl.has_focus():
            lbl.disconnect(handler)
            GLib.idle_add(lambda: lbl.select_region(0, 0) or False)

    handler = label.connect("notify::has-focus", unselect)
    return label


SHORT_LIST = 5  # up to this many "key = value" lines go into a dialog's text instead of a details box


def _with_list(body: str, listed: str) -> str:
    """A dialog text with a short list below it (longer lists go to the details box)."""
    return f"{body}\n\n{listed}" if listed and listed.count("\n") < SHORT_LIST else body


def _list_details(listed: str) -> str:
    return listed if listed.count("\n") >= SHORT_LIST else ""


def _details(text: str) -> Gtk.Widget:
    """Monospace, selectable text that breaks long paths and keys, scrollable when long."""
    label = _unselect_on_first_focus(Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                               selectable=True, xalign=0, valign=Gtk.Align.START,
                                               css_classes=["monospace"]))
    return Gtk.ScrolledWindow(child=label, min_content_height=120, max_content_height=400,
                              propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


class MainWindow(Adw.ApplicationWindow):
    _update_checked = False  # once per process, not again after a language switch
    _update_installed = ""
    _update_offer: updater.UpdateInfo | None = None  # found by a check, installed only on request
    _update_running = False
    _current: MainWindow | None = None  # timers outlive a window rebuilt for another language

    def __init__(self, app: Adw.Application, ctx: AppContext):
        super().__init__(application=app, title="UmbrielMod", default_width=1180, default_height=820)
        self.ctx = ctx
        MainWindow._current = self
        ctx.toast = self.toast
        ctx.open_uri = self.open_uri
        ctx.on_changed(self._on_ctx_changed)
        # Umbriel's findings, kept current in the background (after loading, saving and edits)
        self._live = LiveCheck(ctx, self._raw_overrides)
        ctx.request_check = self._live.schedule
        ctx.show_diagnostic = self.show_diagnostic
        ctx.show_location = self.show_location
        ctx.show_in_raw = self.show_in_raw
        ctx.remove_key = self.remove_key
        ctx.reload_pages = self.refresh_all
        ctx.migrate = self.apply_migration
        ctx.on_diagnostics(self._on_diagnostics)
        # runtime overrides (`umbriel config set`): asked on start, after saving, when the window
        # becomes active and from the menu – never polled
        ctx.on_overrides(self._on_overrides)
        ctx.on_saved(self._refresh_overrides_after_save)
        self.connect("notify::is-active", lambda *_a: self.is_active() and self.ctx.refresh_overrides())
        self.connect("destroy", lambda *_a: self._stop_live())
        self._pages: dict[str, Gtk.Widget] = {}
        self._stale: set[str] = set()
        self._ignore_monitor_until = 0.0
        self._check_deferred = False
        self._monitors: list[Gio.FileMonitor] = []
        self._index: list[search.Entry] | None = None  # options and pages, built on the first search
        self._index_entries: list[search.Entry] | None = None  # keybinds and rules, rebuilt after edits

        # every schema section must be reachable, even ones added after this was written
        # (from the start for every window: a test build may have other sections)
        for i, page in enumerate(PAGES):
            if page[0] == "general":
                PAGES[i] = (page[0], page[1], page[2], list(_GENERAL), page[4])
        missing = unassigned_sections(ctx.schema.sections())
        if missing:
            for i, page in enumerate(PAGES):
                if page[0] == "general":
                    PAGES[i] = (page[0], page[1], page[2], list(page[3]) + missing, page[4])

        self.toasts = Adw.ToastOverlay()
        # toasts go through show_toast, so the same notice is not queued again and again (toasts.py)
        self._toast_queue = toasts.Toasts(lambda t: self.toasts.add_toast(t))
        split = Adw.NavigationSplitView(min_sidebar_width=210, max_sidebar_width=260)
        split.set_sidebar(self._sidebar())
        split.set_content(self._content())
        self.split = split

        # sidebar and page next to each other only while both fit: the header bar with its
        # buttons and long translations takes most of the width
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 880sp"))
        bp.add_setter(split, "collapsed", True)
        self.add_breakpoint(bp)

        self.toasts.set_child(split)
        self.set_content(self.toasts)
        self._install_actions(app)
        # a preview survived a crash: back to the config the compositor runs (the system Umbriel's,
        # or the session file in a test session)
        recovered = preview.recover(ctx.cfg) if ctx.live else None
        if recovered is not None:
            ok, msg = recovered
            text = (_("A leftover preview configuration was reset") if ok else
                    _("A leftover preview configuration could not be reset: {message}").format(message=msg))
            GLib.idle_add(lambda: self.toast(text) and False)
        self._watch_files()
        self.connect("close-request", self._on_close)
        self.sidebar.select_row(self.sidebar.get_row_at_index(0))
        self._update_build_banner()
        self._update_state()
        self._on_diagnostics()  # findings kept in ctx (a window rebuilt for another language)
        if not ctx.refresh_overrides():
            self._on_overrides()  # none, or the ones kept in ctx (a window rebuilt for another language)
        self._live.schedule(0)  # validate what was loaded right away
        if MainWindow._update_installed:
            self._show_update_banner(MainWindow._update_installed)
        elif MainWindow._update_offer is not None:
            self._offer_update(MainWindow._update_offer)
        if not MainWindow._update_checked and self._update_checks_enabled():
            MainWindow._update_checked = True
            GLib.timeout_add_seconds(2, lambda: MainWindow._current.check_updates(quiet=True) and False)
            # long-running sessions: look again every few hours
            GLib.timeout_add_seconds(UPDATE_INTERVAL, MainWindow._periodic_update_check)
        self._announce_new_version()

    # ----------------------------------------------------------------- layout

    def _sidebar(self) -> Adw.NavigationPage:
        self.sidebar = Gtk.ListBox(css_classes=["navigation-sidebar"])
        for pid, title, icon, *_rest in PAGES:
            row = Gtk.ListBoxRow()
            row.page_id = pid
            box = Gtk.Box(spacing=12, margin_top=4, margin_bottom=4, margin_start=4)
            box.append(theme.icon(icon))
            box.append(Gtk.Label(label=_(title), xalign=0, hexpand=True))
            row.changed_count = Gtk.Label(valign=Gtk.Align.CENTER, visible=False, margin_end=4,
                                          css_classes=["dim-label", "changed-count"])
            box.append(row.changed_count)
            row.badge = Gtk.Label(valign=Gtk.Align.CENTER, visible=False, margin_end=4, css_classes=["diag-badge"])
            box.append(row.badge)
            row.set_child(box)
            row.set_visible(self._page_visible(pid))
            self.sidebar.append(row)
        self.sidebar.connect("row-selected", self._on_row)
        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        menu = Gio.Menu()
        menu.append(_("Reload"), "win.reload")
        menu.append(_("Show changes"), "win.show-changes")
        menu.append(_("Configuration files…"), "win.config-files")
        menu.append(_("Profiles…"), "win.profiles")
        menu.append(_("Refresh temporary changes"), "win.refresh-overrides")
        menu.append(_("Update schema and descriptions"), "win.refresh-docs")
        prefs = Gio.Menu()
        prefs.append(_("Changed options only"), "win.changed-only")
        prefs.append(_("Show changes before saving"), "win.review-changes")
        prefs.append(_("Show Test Drive (Danger Zone)"), "win.show-test-drive")
        menu.append_section(None, prefs)
        langs = Gio.Menu()
        langs.append(_("System default"), "win.language('')")
        for code, name in i18n.available_languages().items():
            langs.append(name, f"win.language('{code}')")
        menu.append_submenu(_("Language"), langs)
        if self._update_source() is not None:
            upd = Gio.Menu()
            upd.append(_("Check for updates"), "win.check-updates")
            upd.append(_("Check for updates automatically"), "win.auto-update")
            menu.append_section(None, upd)
        menu.append(_("About UmbrielMod"), "win.about")
        header.pack_end(a11y.icon_button(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu), _("Menu")))
        tv.add_top_bar(header)
        tv.add_top_bar(self._search_bar())
        self.side_stack = Gtk.Stack()
        self.side_stack.add_named(Gtk.ScrolledWindow(child=self.sidebar, hscrollbar_policy=Gtk.PolicyType.NEVER),
                                  "pages")
        self.side_stack.add_named(Gtk.ScrolledWindow(child=self.results, hscrollbar_policy=Gtk.PolicyType.NEVER),
                                  "results")
        self.side_stack.add_named(Adw.StatusPage(icon_name="edit-find-symbolic", title=_("No matches"),
                                                 description=_("Try a key such as layout.gap, or another word."),
                                                 css_classes=["compact"]), "empty")
        tv.set_content(self.side_stack)
        return Adw.NavigationPage(title="UmbrielMod", child=tv)

    def _page_visible(self, pid: str) -> bool:
        """Test Drive only when turned on; Global shortcuts only for an Umbriel that has them."""
        if pid == "testdrive":
            return self._show_test_drive()
        if pid == "global_shortcuts":
            return "global_shortcuts" in self.ctx.schema.sections()
        return True

    # ----------------------------------------------------------------- search

    def _search_bar(self) -> Gtk.Widget:
        """Search over every option (Ctrl+F) and the "Changed only" filter."""
        self.search_entry = Gtk.SearchEntry(placeholder_text=_("Search options…"), hexpand=True)
        self.search_entry.update_property([Gtk.AccessibleProperty.LABEL], [_("Search all options")])
        self.search_entry.connect("search-changed", lambda *_a: self._on_search())
        self.search_entry.connect("activate", lambda *_a: self._activate_result())
        self.search_entry.connect("stop-search", lambda *_a: self.clear_search())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_search_key)
        self.search_entry.add_controller(keys)
        self.results = Gtk.ListBox(css_classes=["navigation-sidebar", "search-results"],
                                   selection_mode=Gtk.SelectionMode.SINGLE)
        self.results.update_property([Gtk.AccessibleProperty.LABEL], [_("Search results")])
        self.results.connect("row-activated", lambda _lb, row: self.go_to(row.entry))
        results_keys = Gtk.EventControllerKey()
        results_keys.connect("key-pressed", self._on_results_key)
        self.results.add_controller(results_keys)
        self.filter_btn = Gtk.ToggleButton(child=theme.icon("filter"), css_classes=["image-button"],
                                           action_name="win.changed-only",
                                           valign=Gtk.Align.CENTER,
                                           tooltip_text=_("Changed only: show the options that differ from the "
                                                          "default (set in a file, unsaved or temporary)"))
        a11y.label(self.filter_btn, _("Changed only"))
        bar = Gtk.Box(spacing=6, margin_start=8, margin_end=8, margin_top=6, margin_bottom=2)
        bar.append(self.search_entry)
        bar.append(self.filter_btn)
        return bar

    def _search_index(self) -> list[search.Entry]:
        if self._index is None:
            titles = {pid: _(title) for pid, title, *_rest in PAGES}
            info = search.PageInfo(page_for_section, lambda pid: titles.get(pid, pid), group_title,
                                   [pid for pid, *_rest in PAGES])
            self._index = (search.option_entries(self.ctx.schema, self.ctx.docs, info, humanize)
                           + [e for e in search.page_entries(info)
                              if e.page != "testdrive" or self._show_test_drive()])
        if self._index_entries is None:
            titles = {pid: _(title) for pid, title, *_rest in PAGES}
            desc = {a.name: a.description for a in self.ctx.actions}

            def describe(action: str) -> str:
                name, arg = split_action(action)
                return f"{desc[name]} — {arg}" if desc.get(name) and arg else desc.get(name, "")

            self._index_entries = (
                search.keybind_entries(self.ctx.cfg, titles["keybinds"], describe)
                + search.rule_entries(self.ctx.cfg, "window_rule", "window_rule", titles["window_rule"], entry_summary)
                + search.rule_entries(self.ctx.cfg, "layer_rule", "layer_rule", titles["layer_rule"], entry_summary))
        return self._index + self._index_entries

    def focus_search(self) -> None:
        self.split.set_show_content(False)  # a narrow window shows the sidebar
        self.search_entry.grab_focus()
        self.search_entry.select_region(0, -1)

    def clear_search(self) -> None:
        self.search_entry.set_text("")
        self.side_stack.set_visible_child_name("pages")

    def _on_search(self) -> None:
        query = self.search_entry.get_text()
        while (row := self.results.get_row_at_index(0)) is not None:
            self.results.remove(row)
        if not query.strip():
            self.side_stack.set_visible_child_name("pages")
            return
        found = search.search(self._search_index(), query)
        for entry in found:
            self.results.append(self._result_row(entry))
        self.results.select_row(self.results.get_row_at_index(0))
        self.side_stack.set_visible_child_name("results" if found else "empty")

    @staticmethod
    def _result_row(entry: search.Entry) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.entry = entry
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=3, margin_bottom=3)
        box.append(Gtk.Label(label=entry.title, xalign=0, ellipsize=Pango.EllipsizeMode.END))
        where = Gtk.Label(label=entry.where, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                          css_classes=["dim-label", "caption"])
        box.append(where)
        if entry.kind != "page":
            box.append(Gtk.Label(label=entry.key, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                 css_classes=["dim-label", "search-key"]))
        row.set_child(box)
        row.set_tooltip_text("\n".join(t for t in (entry.key, entry.description) if t))
        row.update_property([Gtk.AccessibleProperty.LABEL], [f"{entry.title}, {entry.where}"])
        return row

    def _on_search_key(self, _ctrl, keyval, _code, _state) -> bool:
        """Up and Down choose a result while typing goes on in the entry."""
        if keyval not in (Gdk.KEY_Down, Gdk.KEY_Up, Gdk.KEY_KP_Down, Gdk.KEY_KP_Up):
            return False
        if self.side_stack.get_visible_child_name() != "results":
            return False
        row = self.results.get_selected_row()
        index = row.get_index() if row is not None else -1
        index += 1 if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down) else -1
        target = self.results.get_row_at_index(max(index, 0))
        if target is not None:
            self.results.select_row(target)
            adj = self.results.get_ancestor(Gtk.ScrolledWindow).get_vadjustment()
            ok, rect = target.compute_bounds(self.results)
            if ok:
                adj.clamp_page(rect.get_y(), rect.get_y() + rect.get_height())
        return True

    def _on_results_key(self, _ctrl, keyval, _code, _state) -> bool:
        """Escape in the result list ends the search, like in the entry."""
        if keyval != Gdk.KEY_Escape:
            return False
        self.clear_search()
        self.search_entry.grab_focus()
        return True

    def _activate_result(self) -> None:
        row = self.results.get_selected_row() or self.results.get_row_at_index(0)
        if row is not None and self.side_stack.get_visible_child_name() == "results":
            self.go_to(row.entry)

    def go_to(self, entry: search.Entry) -> None:
        """Open the page of a search result and highlight its option, list or entry."""
        row = self._row_of(entry.page)
        if row is None:
            return
        self.sidebar.select_row(row)
        page = self._pages.get(entry.page)
        if self.current_page_id() != entry.page or page is None:
            return  # the raw editor asks first what happens to the typed text
        if entry.kind == "keybind" and hasattr(page, "search"):
            page.search.set_text(entry.key)
            return
        target = self._target(page, entry)
        if target is not None and not is_shown(target, page) and self.ctx.changed_only:
            self.activate_action("win.changed-only", None)  # it is hidden by the filter
            target = self._target(page, entry)
        if target is not None:
            reveal_row(target)

    @staticmethod
    def _target(page: Gtk.Widget, entry: search.Entry) -> Gtk.Widget | None:
        if entry.kind == "rule":
            return find_entry_row(page, entry.path, entry.file)
        if entry.path:
            found = find_option_row(page, entry.path)
            if found is not None:
                return found
        if entry.group:
            return find_group(page, entry.group)
        return None

    # ----------------------------------------------------------------- "changed only"

    def _toggle_changed_only(self, action: Gio.SimpleAction, _param) -> None:
        value = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", value))
        self.ctx.changed_only = value
        page = self._pages.get(self.current_page_id() or "")
        if isinstance(page, SchemaPage):
            page.apply_filter()
        self._stale.update(pid for pid, p in self._pages.items() if isinstance(p, SchemaPage) and p is not page)
        self._update_changed_counts()

    def _update_changed_counts(self) -> None:
        """While "Changed only" is on, each option page shows how many of its options differ."""
        only = self.ctx.changed_only
        changes = search.Changes(self.ctx.cfg, self.ctx.overrides) if only else None
        specs = {pid: spec for pid, _t, _i, spec, _d in PAGES}
        i = 0
        while (row := self.sidebar.get_row_at_index(i)) is not None:
            i += 1
            spec = specs.get(row.page_id)
            label = row.changed_count
            if not only or not isinstance(spec, list):
                label.set_visible(False)
                continue
            n = changes.count(search.page_paths(self.ctx.schema, spec))
            label.set_label(str(n))
            label.set_visible(n > 0)  # a page without changes shows no number
            text = _("Changed options: {n}").format(n=n)
            label.set_tooltip_text(text)
            label.update_property([Gtk.AccessibleProperty.LABEL], [text])

    def _content(self) -> Adw.NavigationPage:
        # not homogeneous: the widest page would set the minimum width of all the others
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hhomogeneous=False)
        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="", subtitle=str(self.ctx.cfg.main.path))
        header.set_title_widget(self.title)
        self.undo_btn = a11y.icon_button(Gtk.Button(icon_name="edit-undo-symbolic", action_name="win.undo"),
                                         _("Undo"), _("Undo (Ctrl+Z)"))
        self.redo_btn = a11y.icon_button(Gtk.Button(icon_name="edit-redo-symbolic", action_name="win.redo"),
                                         _("Redo"), _("Redo (Ctrl+Shift+Z)"))
        header.pack_start(self.undo_btn)
        header.pack_start(self.redo_btn)
        self.save_btn = Gtk.Button(label=_("Save"), css_classes=["text-button", "suggested-action"],
                                   action_name="win.save",
                                   tooltip_text=_("Validate and save (Ctrl+S) – Umbriel reloads automatically"))
        self.discard_btn = Gtk.Button(label=_("Discard"), action_name="win.discard")
        header.pack_end(self.save_btn)
        header.pack_end(self.discard_btn)
        self.page_doc = Gtk.Box()
        header.pack_end(self.page_doc)
        tv.add_top_bar(header)
        self.banner = Adw.Banner(title=_("The configuration was changed outside UmbrielMod."),
                                 button_label=_("Reload (discards changes)"))
        self.banner.connect("button-clicked", lambda *_: self.reload(force=True))
        tv.add_top_bar(self.banner)
        self.update_banner = Adw.Banner()
        self.update_banner.connect("button-clicked", lambda *_: self._on_update_banner())
        tv.add_top_bar(self.update_banner)
        self.overrides_banner = Adw.Banner(button_label=_("Unset all"))
        self.overrides_banner.connect("button-clicked", lambda *_: self.unset_all_overrides())
        tv.add_top_bar(self.overrides_banner)
        # settings written for an older Umbriel (see migrate.py)
        self.migrate_banner = Adw.Banner(button_label=_("Switch all"))
        self.migrate_banner.connect("button-clicked", lambda *_: self.migrate_all())
        tv.add_top_bar(self.migrate_banner)
        self.build_banner = Adw.Banner(button_label=_("Back to System Umbriel"))
        self.build_banner.connect("button-clicked", lambda *_: self.edit_for(None))
        tv.add_top_bar(self.build_banner)
        tv.set_content(self.stack)
        self.content_page = Adw.NavigationPage(title="", child=tv)
        return self.content_page

    def _make_page(self, pid: str, spec) -> Gtk.Widget:
        ctx = self.ctx
        if isinstance(spec, list):
            return SchemaPage(ctx, spec)
        if spec == "outputs":
            from .pages.outputs import OutputsPage
            return OutputsPage(ctx)
        if spec == "keybinds":
            from .pages.keybinds import KeybindsPage
            return KeybindsPage(ctx)
        if spec == "rules":
            from .pages.rules import WindowRulesPage
            return WindowRulesPage(ctx)
        if spec == "layer_rules":
            from .pages.rules import LayerRulesPage
            return LayerRulesPage(ctx)
        if spec == "shaders":
            from .pages.shaders import ShadersPage
            return ShadersPage(ctx, self)
        if spec == "global_shortcuts":
            from .pages.global_shortcuts import GlobalShortcutsPage
            return GlobalShortcutsPage(ctx)
        if spec == "permissions":
            from .pages.permissions import PermissionsPage
            return PermissionsPage(ctx, self)
        if spec == "raw":
            from .pages.raw import RawPage
            return RawPage(ctx, self._update_state)
        if spec == "backups":
            from .pages.raw import BackupsPage
            return BackupsPage(ctx, self.refresh_all)
        if spec == "testdrive":
            return _testdrive_page.TestDrivePage(ctx, self)
        raise ValueError(spec)

    def _on_row(self, _lb, row):
        if row is None:
            return
        pid = row.page_id
        raw = self._raw_pending()
        if raw is not None and pid != "raw" and self.current_page_id() == "raw":
            # stay on the raw editor until the user decided what happens to the typed text
            self.sidebar.select_row(self._row_of("raw"))
            raw.confirm_pending(lambda: self.sidebar.select_row(row))
            return
        title, spec, docpage = next((_(t), s, d) for p, t, _i, s, d in PAGES if p == pid)
        child = self.page_doc.get_first_child()
        if child is not None:
            self.page_doc.remove(child)
        if docpage:
            self.page_doc.append(doc_button(self.ctx, f"{docsmod.DOCS_SITE}/{docpage}/", title))
        if pid not in self._pages:
            self._add_page(pid, spec)
        elif pid in self._stale and hasattr(self._pages[pid], "refresh"):
            self._pages[pid].refresh()
        self._stale.discard(pid)
        self.stack.set_visible_child_name(pid)
        self.title.set_title(title)
        self.content_page.set_title(title)
        self.split.set_show_content(True)

    def _add_page(self, pid: str, spec) -> Gtk.Widget:
        page = self._pages[pid] = self._make_page(pid, spec)
        self.stack.add_named(page, pid)
        return page

    def _outputs_page(self):
        """The page that asks whether to keep saved display settings (made when it was not shown yet)."""
        page = self._pages.get("outputs") or self._add_page(
            "outputs", next(s for p, _t, _i, s, _d in PAGES if p == "outputs"))
        page.realize()  # so closing the window ends its timer, also when it was never shown
        return page

    def profile_loaded(self, plan: profiles.Plan, before: dict) -> None:
        """After loading a profile: show it, and ask about display settings it changed.
        ``before``: the merged configuration until then."""
        self.reload(force=True)
        if self.ctx.build is not None:
            testdrive.write_session_config(testdrive.load_build(self.ctx.build.path) or self.ctx.build)
        changes = outputs_confirm.profile_changes(before, self.ctx.cfg.merged(),
                                                  [(w.dest, w.old, w.new) for w in plan.writes])
        if changes and self.ctx.live:
            self._outputs_page().ask_keep(changes)

    def _row_of(self, pid: str) -> Gtk.ListBoxRow | None:
        i = 0
        while (row := self.sidebar.get_row_at_index(i)) is not None:
            if row.page_id == pid:
                return row
            i += 1
        return None

    def current_page_id(self) -> str | None:
        return self.stack.get_visible_child_name()

    def _mark_others_stale(self):
        """Every page except the visible one rebuilds from the config when it is shown next."""
        cur = self.current_page_id()
        self._stale.update(pid for pid in self._pages if pid != cur)

    def _on_ctx_changed(self):
        # The visible page made the change and already shows it (rebuilding it
        # would take the focus out of the field being edited); all others may
        # show old values, indices or text and must not act on them.
        self._mark_others_stale()
        self._index_entries = None  # keybinds and rules may have changed
        self._update_state()

    def refresh_all(self):
        self._index_entries = None
        cur = self.current_page_id()
        page = self._pages.get(cur)
        if page is not None and hasattr(page, "refresh"):
            page.refresh()
        self._mark_others_stale()
        self._update_state()

    def _raw_pending(self):
        """The raw editor page if it holds typed text that was not applied yet."""
        raw = self._pages.get("raw")
        return raw if raw is not None and getattr(raw, "pending", False) else None

    def _dirty(self) -> bool:
        return self.ctx.cfg.dirty or self._raw_pending() is not None

    # ----------------------------------------------------------------- actions

    def _install_actions(self, app: Adw.Application):
        def add(name: str, cb: Callable, accels: list[str] | None = None):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda *_: cb())
            self.add_action(act)
            if accels:
                app.set_accels_for_action(f"win.{name}", accels)
            return act

        self.act_save = add("save", self.save, ["<Control>s"])
        self.act_discard = add("discard", lambda: self.reload(force=True))
        self.act_undo = add("undo", self.undo, ["<Control>z"])
        self.act_redo = add("redo", self.redo, ["<Control><Shift>z", "<Control>y"])
        add("reload", lambda: self.reload(force=False), ["<Control>r"])
        add("refresh-docs", self.refresh_docs)
        add("refresh-overrides", self.refresh_overrides)
        self.act_show_changes = add("show-changes", self.show_changes, ["<Control><Shift>d"])
        add("search", self.focus_search, ["<Control>f"])
        add("config-files", self.show_config_files)
        add("profiles", self.show_profiles)
        changed_only = Gio.SimpleAction.new_stateful("changed-only", None, GLib.Variant("b", self.ctx.changed_only))
        changed_only.connect("activate", self._toggle_changed_only)
        self.add_action(changed_only)
        add("about", self.about)
        add("check-updates", lambda: self.check_updates(quiet=False))
        # the setting keeps its old name; it now only controls the checks
        auto = Gio.SimpleAction.new_stateful("auto-update", None, GLib.Variant("b", self._update_checks_enabled()))

        def toggle_auto(action, _param):
            value = not action.get_state().get_boolean()
            action.set_state(GLib.Variant("b", value))
            settings.set("auto_update", value)

        auto.connect("activate", toggle_auto)
        self.add_action(auto)
        self.act_review = Gio.SimpleAction.new_stateful("review-changes", None,
                                                        GLib.Variant("b", diff_dialog.review_enabled()))

        def toggle_review(action, _param):
            value = not action.get_state().get_boolean()
            action.set_state(GLib.Variant("b", value))
            settings.set(diff_dialog.SETTING, None if value else False)  # on is the default

        self.act_review.connect("activate", toggle_review)
        self.add_action(self.act_review)
        show_td = Gio.SimpleAction.new_stateful("show-test-drive", None, GLib.Variant("b", self._show_test_drive()))
        show_td.connect("activate", self._toggle_test_drive)
        self.add_action(show_td)
        lang = Gio.SimpleAction.new_stateful("language", GLib.VariantType.new("s"),
                                             GLib.Variant("s", settings.get("language", "") or ""))
        lang.connect("activate", lambda a, v: self.set_language(a, v.get_string()))
        self.add_action(lang)

    def show_config_files(self) -> FilesDialog | None:
        """Menu "Configuration files": which included files to edit, and splitting."""
        if self._raw_pending() is not None:  # the file list and the split work on applied text
            self.toast(_("Apply or discard the text in the raw editor first"))
            return None
        pages = [(pid, tuple(spec) if isinstance(spec, list) else FACTORY_SECTIONS.get(spec, ()))
                 for pid, _title, _icon, spec, _doc in PAGES]
        dlg = FilesDialog(self.ctx, pages)
        dlg.present(self)
        return dlg

    def show_profiles(self) -> ProfilesDialog:
        """Menu "Profiles": save, load, import and export named states of the configuration."""
        dlg = ProfilesDialog(self)
        dlg.present(self)
        return dlg

    def _update_state(self):
        dirty = self._dirty()
        self.act_save.set_enabled(dirty)
        self.act_discard.set_enabled(dirty)
        self.act_show_changes.set_enabled(dirty)
        self.act_undo.set_enabled(bool(self.ctx.cfg.undo_stack))
        self.act_redo.set_enabled(bool(self.ctx.cfg.redo_stack))
        files = [f.path.name for f in self.ctx.cfg.dirty_files()] + [p.name for p in self.ctx.cfg.dirty_raw()]
        raw = self._raw_pending()
        if raw is not None and raw.pending_file() is not None and raw.pending_file().path.name not in files:
            files.append(raw.pending_file().path.name)
        names = ", ".join(files)
        self.title.set_subtitle(_("Unsaved: {files}").format(files=names) if dirty else str(self.ctx.cfg.main.path))
        self._update_changed_counts()
        self._live.schedule()  # validate once the edits pause

    def undo(self):
        if self._review_dialog is None and self.ctx.undo():  # "Save" writes what that dialog shows
            self.ctx.changed()
            self.refresh_all()

    def redo(self):
        if self._review_dialog is None and self.ctx.redo():
            self.ctx.changed()
            self.refresh_all()

    def save(self, on_done: Callable[[bool], None] | None = None, *, accept_warnings: bool = False,
             reviewed: bool = False) -> bool:
        """Validate and save. Returns True when it saved right away. When a
        question comes first (files changed on disk, warnings, a read-only
        link) it returns False and saves after the answer. ``on_done(saved)``
        is called exactly once, whatever happens. ``accept_warnings`` saves
        despite warnings without asking (errors and conflicts still stop it),
        ``reviewed`` without showing the changes first."""
        done = on_done or (lambda saved: None)
        if self._review_dialog is not None:  # Ctrl+S while the changes are shown: that dialog decides
            done(False)
            return False
        raw = self._raw_pending()
        if raw is not None:  # typed text is part of what the user wants to save
            ok, error = raw.apply()
            if not ok:
                self.error_dialog(_("Configuration not saved"), error)
                done(False)
                return False
        if not self.ctx.cfg.dirty:
            self._update_state()
            done(True)
            return True
        return self._save(done, accept_warnings=accept_warnings, overwrite=False, reviewed=reviewed)

    def _save(self, done: Callable[[bool], None], *, accept_warnings: bool,
              overwrite: bool | dict[Path, bytes | None],
              reviewed: bool = False) -> bool:
        """One attempt; each question answered with yes tries again with that answer.

        The questions come in this order, each at most once: files changed on
        disk (overwrite?), Umbriel's warnings (save anyway?), read-only links
        (own copy?), then the changes themselves (review), and after writing a
        runtime override of a saved key. The review is last before writing so
        it is only asked when the save can go through, and so that it shows
        what overwriting changed files really does. "Overwrite" counts only for
        what the files held when it was asked (``overwrite``): if one changes on
        disk after that, it is asked again, and so is the review, as what it
        showed is out of date then."""
        cfg = self.ctx.cfg
        self._ignore_monitor_until = GLib.get_monotonic_time() + 2_000_000
        edited = restart.edits(cfg)  # what is on disk is compared, so before saving
        needs_restart = restart.restart_keys(edited)
        result = cfg.save(accept_warnings=accept_warnings, overwrite_external=overwrite,
                          review=not reviewed and self._review_enabled())
        found = list(self._live.apply(result.validation)) if result.validation is not None else []
        self._update_state()
        if result.ok:
            self.banner.set_revealed(False)
            self.ctx.saved(result)
            if needs_restart:
                toast = Adw.Toast(title=esc(_("Saved – some changes take effect only after restarting Umbriel")),
                                  button_label=_("Details"), timeout=8)
                toast.connect("button-clicked", lambda *_a: self._ask(
                    _("Restart Umbriel to apply"),
                    _("Umbriel reads these options only when it starts. Log out and back in to apply them."),
                    [("close", _("Close"))], lambda _r: None, details="\n".join(needs_restart)))
                self.show_toast(toast)
            else:
                self.toast(_("Saved – Umbriel applies the changes automatically"))
            self._watch_files()
            self._warn_overrides(edited)
            done(True)
            return True

        def again(**changes) -> None:
            self._save(done, **{"accept_warnings": accept_warnings, "overwrite": overwrite, "reviewed": reviewed,
                                **changes})

        def cancelled() -> None:
            done(False)

        if result.reason == "review":
            changes = diffview.pending(cfg)
            if changes.empty:  # e.g. the disk already holds what would be written
                again(reviewed=True)
            else:
                self._review_changes(changes, lambda r: again(reviewed=True) if r == "save" else cancelled())
        elif result.reason == "conflict":
            def conflict(response: str) -> None:
                if response == "overwrite":
                    again(overwrite=result.on_disk, reviewed=False)
                    return
                if response == "reload":
                    self.reload(force=True)
                cancelled()

            self._ask(_("Changed outside UmbrielMod"),
                      _("The configuration was changed on disk since it was loaded. Overwrite those changes "
                        "with yours, or reload it from disk (your changes are lost)?"),
                      [("cancel", _("Cancel")), ("reload", _("Reload")), ("overwrite", _("Overwrite"))],
                      conflict, details=result.message, destructive=("reload", "overwrite"))
        elif result.reason == "warnings":
            self._ask(_("Umbriel reports warnings"),
                      _("The configuration is valid, but Umbriel reports problems it will ignore. Save anyway?"),
                      [("cancel", _("Cancel")), ("save", _("Save anyway"))],
                      lambda r: again(accept_warnings=True) if r == "save" else cancelled(),
                      details=result.message, suggested="save", diagnostics=found)
        elif result.reason == "blocked" and result.own_copy and len(result.own_copy) == len(result.blocked):
            links = "\n".join(f"{f.abs_path} → {f.real_path}" for f in result.own_copy)

            def own_copy(response: str) -> None:
                if response != "copy":
                    cancelled()
                    return
                try:
                    for f in result.own_copy:
                        cfg.make_own_copy(f)
                except OSError as exc:
                    self.error_dialog(_("Configuration not saved"), str(exc))
                    cancelled()
                    return
                again()

            self._ask(_("Create your own copy?"),
                      _("These files are links to files you cannot change. UmbrielMod can replace each link with "
                        "a copy of its own that you can edit; the linked files stay as they are, and a backup is "
                        "made first. A tool that manages the link (e.g. Home Manager) may complain or put it back."),
                      [("cancel", _("Cancel")), ("copy", _("Create copy and save"))],
                      own_copy, details=links, suggested="copy")
        else:
            heading = _("Configuration not saved")
            if result.reason == "invalid" and result.validation is not None and result.validation.errors:
                heading = _("Umbriel reports errors – configuration not saved")
            self.error_dialog(heading, result.message, diagnostics=found if result.reason == "invalid" else None)
            cancelled()
        return False

    # ----------------------------------------------------------------- changes (diff)

    _review_dialog: diff_dialog.DiffDialog | None = None

    @staticmethod
    def _review_enabled() -> bool:
        return diff_dialog.review_enabled()

    def _review_changes(self, changes: diffview.Changes, on_response: Callable[[str], None]) -> None:
        """Before writing: the changes, with "Save" and "Cancel"; ``on_response("save"|"cancel")`` runs once."""
        def answered(accepted: bool) -> None:
            self._review_dialog = None
            if not diff_dialog.review_enabled() and self.act_review.get_state().get_boolean():
                self.act_review.set_state(GLib.Variant("b", False))
                self.toast(_("Changes are no longer shown before saving – turn it back on in the menu"))
            on_response("save" if accepted else "cancel")

        self._review_dialog = diff_dialog.DiffDialog(
            changes, "save", answered, body=_("Saving writes these changes. A backup of each file is made first."))
        self._review_dialog.present(self)

    def show_changes(self) -> None:
        """Menu "Show changes": what saving would write, typed text in the raw editor included."""
        changes = diffview.pending(self.ctx.cfg, self._raw_overrides())
        if changes.empty:
            self.toast(_("No unsaved changes"))
            return
        diff_dialog.DiffDialog(changes, "view").present(self)

    def _ask(self, heading: str, body: str, responses: list[tuple[str, str]], on_response: Callable[[str], None],
             *, details: str = "", suggested: str | None = None, destructive: tuple[str, ...] = (),
             diagnostics: list[Located] | None = None) -> None:
        """A question with the first response as cancel; ``on_response(id)`` runs once.

        ``diagnostics`` are listed instead of ``details``, each with a "Show"
        button that closes the dialog (as cancel) and goes to the option or line."""
        dlg = Adw.AlertDialog(heading=heading, body=body)
        for rid, label in responses:
            dlg.add_response(rid, label)
            if rid == suggested:
                dlg.set_response_appearance(rid, Adw.ResponseAppearance.SUGGESTED)
            elif rid in destructive:
                dlg.set_response_appearance(rid, Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_close_response(responses[0][0])
        dlg.set_default_response(suggested or responses[0][0])
        if diagnostics:
            dlg.set_extra_child(self._diagnostics_list(dlg, diagnostics))
        elif details:
            dlg.set_extra_child(_details(details))
        answered: list[str] = []

        def response(_dlg, rid: str) -> None:
            if not answered:  # closing after an answer reports the close response once more
                answered.append(rid)
                on_response(rid)

        dlg.connect("response", response)
        if diagnostics or details:
            present_wide(dlg, self)
        else:
            dlg.present(self)

    def reload(self, force: bool):
        if self._review_dialog is not None:  # "Save" writes what that dialog shows
            return
        if self._dirty() and not force:
            dlg = Adw.AlertDialog(heading=_("Discard unsaved changes?"),
                                  body=_("The configuration will be reloaded from disk."))
            dlg.add_response("cancel", _("Cancel"))
            dlg.add_response("discard", _("Discard"))
            dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.connect("response", lambda _d, r: r == "discard" and self.reload(force=True))
            dlg.present(self)
            return
        self.ctx.cfg.reload()
        raw = self._pages.get("raw")
        if raw is not None:
            raw.discard()
        self.banner.set_revealed(False)
        self._watch_files()
        self.refresh_all()
        self.ctx.refresh_overrides()

    def refresh_docs(self):
        self.toast(_("Fetching the Umbriel documentation for the installed version…"))
        schema = self.ctx.schema
        revision = schema.revision

        def work():
            ok, msg = docsmod.refresh(revision, list(schema.options))
            GLib.idle_add(done, ok, msg)

        def done(ok, msg):
            if ok:
                self.ctx.docs = docsmod.Docs.load(revision)
                self.refresh_all()
            self.toast(msg if ok else _("Error: {message}").format(message=msg))

        threading.Thread(target=work, daemon=True).start()

    # ----------------------------------------------------------------- self-update

    @staticmethod
    def _update_source() -> str | None:
        """updater.install_source() when this installation can be checked for
        updates: "managed" (installs them on request) or a package manager
        (only says how to update); None for source checkouts and unknown ones."""
        source = updater.install_source()
        return source if source == "managed" or source in updater.PACKAGED else None

    def _update_checks_enabled(self) -> bool:
        """Look for updates on start and every few hours? (Never installs.)"""
        return (self._update_source() is not None and settings.get("auto_update", True) is not False
                and os.environ.get("UMBRIELMOD_NO_UPDATE") != "1")

    @staticmethod
    def _periodic_update_check():
        win = MainWindow._current
        if win is None or MainWindow._update_installed:
            return False
        if win._update_checks_enabled():
            win.check_updates(quiet=True)
        return True

    def _announce_new_version(self):
        """After restarting into a new version, say so once."""
        if not updater.is_managed():
            return
        current = updater.summary()
        last = settings.get("last_version")
        if current and current != last:
            settings.set("last_version", current)
            if last:
                GLib.idle_add(lambda: self.toast(_("Updated to {version}").format(version=current)) and False)

    def check_updates(self, quiet: bool):
        """Look for a newer version and offer it in the banner. Never installs:
        that needs a click on "Install" (``install_update``). Package-manager
        installations only get a hint on how to update (``show_update_help``)."""
        source = MainWindow._update_source()
        if source is None:
            return
        if not quiet:
            self.toast(_("Checking for updates…"))

        def work():
            info = updater.check() if source == "managed" else updater.check_packaged(source)
            GLib.idle_add(done, info)

        def done(info):
            win = MainWindow._current or self  # the window may have been rebuilt meanwhile
            if info is None or not info.available:
                if not quiet:
                    win.toast(_("Could not check for updates") if info is None else _("UmbrielMod is up to date"))
            elif not MainWindow._update_installed:
                win._offer_update(info)
            return False

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _update_label(info: updater.UpdateInfo) -> str:
        if info.channel == "release":  # the tag, as updater.summary() shows the installed version
            return info.ref
        return f"{info.ref} ({info.remote[:7]})"

    def _offer_update(self, info: updater.UpdateInfo):
        MainWindow._update_offer = info
        self.update_banner.set_title(esc(_("Update {version} available").format(version=self._update_label(info))))
        self.update_banner.set_button_label(_("Install") if info.source == "managed" else _("How to update?"))
        self.update_banner.set_revealed(True)

    def _on_update_banner(self):
        if MainWindow._update_installed:
            self.restart()
        elif MainWindow._update_offer is not None:
            info = MainWindow._update_offer
            if info.source == "managed":
                self.install_update(info)
            else:
                self.show_update_help(info)

    def show_update_help(self, info: updater.UpdateInfo):
        """A package-manager installation: say how to update it there. Nothing
        is installed from here. A dialog of its own: an AlertDialog is too
        narrow for the commands."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=24, margin_end=24,
                      margin_top=6, margin_bottom=24)
        box.append(Gtk.Label(
            label=_("You have {installed}, installed with {manager}. UmbrielMod does not update this installation "
                    "itself – update it with {manager}:").format(
                installed=info.local, manager=updater.source_name(info.source)),
            wrap=True, xalign=0, margin_bottom=6))
        for text, command in updater.upgrade_steps(info.source, info.ref):
            box.append(Gtk.Label(label=text, wrap=True, xalign=0, margin_top=6, css_classes=["dim-label"]))
            box.append(self._command_row(command))
        url = f"{updater.REPO_URL.removesuffix('.git')}/releases/tag/{info.ref}"
        notes = Gtk.Button(label=_("Release notes"), halign=Gtk.Align.CENTER, margin_top=12, css_classes=["pill"])
        notes.connect("clicked", lambda _b: self.open_uri(url))
        box.append(notes)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.set_content(Gtk.ScrolledWindow(child=box, propagate_natural_height=True,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg = Adw.Dialog(title=_("Update {version} available").format(version=info.ref), content_width=620,
                         child=tv)
        dlg.present(self)

    def _command_row(self, command: str) -> Gtk.Widget:
        """A command in monospace with a button that copies it."""
        label = _unselect_on_first_focus(Gtk.Label(label=command, selectable=True, wrap=True,
                                                   wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, hexpand=True,
                                                   margin_start=12, margin_top=8, margin_bottom=8,
                                                   css_classes=["monospace"]))
        copy = a11y.icon_button(Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER,
                                           margin_end=6, css_classes=["flat"]), _("Copy"))

        def copied(btn):
            # said on the button: a toast would appear behind the dialog
            self.get_clipboard().set(command)
            btn.set_icon_name("object-select-symbolic")
            a11y.icon_button(btn, _("Copied"))

            def back():
                btn.set_icon_name("edit-copy-symbolic")
                a11y.icon_button(btn, _("Copy"))
                return False

            GLib.timeout_add_seconds(2, back)

        copy.connect("clicked", copied)
        row = Gtk.Box(spacing=6, css_classes=["card"])
        row.append(label)
        row.append(copy)
        return row

    def install_update(self, info: updater.UpdateInfo):
        """Install an offered update – only ever called from the user's click."""
        if info.source != "managed":  # a package manager updates this installation, not UmbrielMod
            self.show_update_help(info)
            return
        if info.channel == "release":
            self._run_update(info, allow_unsigned=False)
            return
        dlg = Adw.AlertDialog(
            heading=_("Install an unsigned development build?"),
            body=_("You follow the branch {branch}. Its builds are not signed: UmbrielMod cannot check who "
                   "made them, and installing runs their install script. Only continue if you trust "
                   "every commit on this branch.").format(branch=info.ref))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("install", _("Install anyway"))
        dlg.set_response_appearance("install", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "install" and self._run_update(info, allow_unsigned=True))
        dlg.present(self)

    def _run_update(self, info: updater.UpdateInfo, *, allow_unsigned: bool):
        if MainWindow._update_running:
            return
        MainWindow._update_running = True
        self.update_banner.set_revealed(False)
        self.toast(_("Installing an UmbrielMod update…"))

        def work():
            with updater.update_lock() as free:
                if not free:  # another instance is installing
                    GLib.idle_add(done, False, _("Another UmbrielMod window is already installing an update."))
                    return
                ok, log = updater.apply(info, allow_unsigned=allow_unsigned)
            GLib.idle_add(done, ok, log)

        def done(ok, log):
            MainWindow._update_running = False
            win = MainWindow._current or self
            if ok:
                MainWindow._update_offer = None
                MainWindow._update_installed = updater.summary()
                win._show_update_banner(MainWindow._update_installed)
            else:
                win._offer_update(info)
                win.error_dialog(_("Update failed"), log[-4000:])
            return False

        threading.Thread(target=work, daemon=True).start()

    def _show_update_banner(self, summary: str):
        self.update_banner.set_title(esc(_("UmbrielMod was updated ({version}). Restart to use it.").format(
            version=summary)))
        self.update_banner.set_button_label(_("Restart now"))
        self.update_banner.set_revealed(True)

    def restart(self):
        if self._dirty():
            dlg = Adw.AlertDialog(heading=_("Unsaved changes"),
                                  body=_("Save the changes before restarting?"))
            dlg.add_response("cancel", _("Cancel"))
            dlg.add_response("discard", _("Discard"))
            dlg.add_response("save", _("Save"))
            dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

            def resp(_d, r):
                if r == "discard":
                    updater.restart(sys.argv)
                elif r == "save":
                    self.save(lambda saved: saved and updater.restart(sys.argv))

            dlg.connect("response", resp)
            dlg.present(self)
            return
        updater.restart(sys.argv)

    def set_language(self, action: Gio.SimpleAction, code: str):
        raw = self._raw_pending()
        if raw is not None:  # the rebuilt window would lose the typed text
            raw.confirm_pending(lambda: self.set_language(action, code))
            return
        action.set_state(GLib.Variant("s", code))
        settings.set("language", code or None)
        i18n.load(code or None)
        # rebuild the window in the new language; config state lives in ctx
        self._rebuild(self.ctx)

    def _rebuild(self, ctx: AppContext, page: str | None = None) -> MainWindow:
        """Replace this window by a new one for ``ctx`` (showing ``page``)."""
        app = self.get_application()
        self.ctx._listeners.clear()
        self._stop_live()
        new = MainWindow(app, ctx)
        new.set_default_size(self.get_width(), self.get_height())
        row = new._row_of(page) if page else None
        if row is not None and row.get_visible():
            new.sidebar.select_row(row)
        new.present()
        self._monitors_cancel()
        self.destroy()
        return new

    # ----------------------------------------------------------------- Umbriel Test Drive

    @staticmethod
    def _show_test_drive() -> bool:
        return settings.get(testdrive.SETTING) is True or umbriel.using_build()

    def _toggle_test_drive(self, action: Gio.SimpleAction, _param) -> None:
        value = not action.get_state().get_boolean()
        settings.set(testdrive.SETTING, True if value else None)  # hidden is the default
        action.set_state(GLib.Variant("b", self._show_test_drive()))
        row = self._row_of("testdrive")
        row.set_visible(self._show_test_drive())
        self._index = None  # the page is found by the search only while it is shown
        if row.get_visible() and value:
            self.sidebar.select_row(row)
        elif not row.get_visible() and self.current_page_id() == "testdrive":
            self.sidebar.select_row(self.sidebar.get_row_at_index(0))

    def _update_build_banner(self) -> None:
        build = self.ctx.build
        if build is None:
            self.build_banner.set_revealed(False)
            self.save_btn.set_tooltip_text(_("Validate and save (Ctrl+S) – Umbriel reloads automatically"))
            return
        if umbriel.in_test_session():
            self.build_banner.set_title(esc(_(
                "Test session of {build}: UmbrielMod edits its config copy, and previews and temporary "
                "changes act on this session. To get back to the system Umbriel, log out.").format(
                build=build.label())))
            self.build_banner.set_button_label(None)  # no switching back from here
            self.build_banner.set_revealed(True)
            self.save_btn.set_tooltip_text(_("Validate with the test build and save its config copy; "
                                             "this session reloads it (Ctrl+S)"))
            return
        self.build_banner.set_title(esc(_("Editing for test build {build}: its config copy, schema and "
                                          "validation. Your configuration is not touched.").format(
            build=build.label())))
        self.build_banner.set_revealed(True)
        self.save_btn.set_tooltip_text(_("Validate with the test build and save its config copy (Ctrl+S)"))

    def edit_for(self, build: testdrive.Build | None) -> None:
        """Switch schema, validation and the edited configuration to a test build
        (its config copy) or back to the system Umbriel (None). Unsaved changes
        are saved or discarded first; the running compositor is not touched."""
        if umbriel.in_test_session():
            self.error_dialog(_("Cannot switch in a test session"), _(
                "This session runs {build}, so UmbrielMod edits for it. Log out of the session to get "
                "back to the system Umbriel.").format(build=self.ctx.build.label() if self.ctx.build else ""))
            return
        raw = self._raw_pending()
        if raw is not None:
            raw.confirm_pending(lambda: self.edit_for(build))
            return
        if self._dirty():
            def answered(response: str) -> None:
                if response == "discard":  # they go with this window; a switch that fails keeps both
                    self._switch_to(build)
                elif response == "save":
                    self.save(lambda saved: saved and self._switch_to(build))

            self._ask(_("Unsaved changes"), _("Save the changes before switching?"),
                      [("cancel", _("Cancel")), ("discard", _("Discard")), ("save", _("Save"))], answered,
                      suggested="save", destructive=("discard",))
            return
        self._switch_to(build)

    def _switch_to(self, build: testdrive.Build | None) -> bool:
        previous = umbriel.binary() if umbriel.using_build() else None
        if build is not None and not build.config.is_file():
            self.error_dialog(_("Cannot edit for {build}").format(build=build.label()),
                              _("Its configuration copy is missing: {path}").format(path=build.config))
            return False
        umbriel.use_binary(str(build.binary) if build is not None else None)
        try:
            schema = Schema.load()
        except umbriel.UmbrielError as exc:
            umbriel.use_binary(previous)
            self.error_dialog(_("Could not read the schema of {build}").format(
                build=build.label() if build else _("System Umbriel")), str(exc))
            return False
        _preview_window.PreviewWindow.close_open()  # a preview of the system Umbriel ends with the switch
        from .config import Config

        ctx = AppContext(Config(build.config if build is not None else self.ctx.system_config,
                                test_build=build is not None), schema,
                         docsmod.Docs.load(schema.revision))
        ctx.system_config = self.ctx.system_config
        ctx.build = build
        ctx.changed_only = self.ctx.changed_only
        self._rebuild(ctx, "testdrive")
        return True

    def _monitors_cancel(self):
        for m in self._monitors:
            m.cancel()
        self._monitors = []

    def about(self):
        about = Adw.AboutDialog(
            application_name="UmbrielMod",
            application_icon="io.github.umbrielmod",
            version=__version__,
            comments=_("Graphical configuration for the Umbriel Wayland compositor"),
            translator_credits=_("translator-credits") if _("translator-credits") != "translator-credits" else "",
            license_type=Gtk.License.MIT_X11,
            website="https://dmopp.github.io/umbrielmod/",
            developer_name="Daniel Quolke",
            debug_info=f"Umbriel schema: {self.ctx.schema.version} ({self.ctx.schema.revision})\n"
                       f"Descriptions: revision {self.ctx.docs.revision or '—'}\n"
                       f"Language: {i18n.current_language()} (locale dirs: "
                       f"{', '.join(str(d) for d in i18n.search_dirs())})",
        )
        about.present(self)

    # ----------------------------------------------------------------- feedback

    def toast(self, message: str):
        self.show_toast(Adw.Toast(title=esc(message), timeout=4))

    def show_toast(self, toast: Adw.Toast) -> Adw.Toast:
        """Show ``toast`` without letting toasts pile up; returns the one shown (an equal earlier one, maybe)."""
        return self._toast_queue.add(toast)

    def open_uri(self, uri: str):
        Gtk.UriLauncher(uri=uri).launch(self, None, None, None)

    def show_broken(self, tf) -> None:
        """Open a file that is not valid TOML in the raw editor and say why."""
        self.sidebar.select_row(self._row_of("raw"))
        raw = self._pages.get("raw")
        if raw is not None and tf in self.ctx.cfg.files:
            raw.files.set_selected(self.ctx.cfg.files.index(tf))
        self._ask(_("{file} is not valid TOML").format(file=tf.path.name),
                  _("Fix it here in the raw editor, apply and save. Until then the other pages do not "
                    "show its settings."),
                  [("ok", "OK")], lambda _r: None, details=str(tf.error))

    def error_dialog(self, heading: str, message: str, *, diagnostics: list[Located] | None = None):
        dlg = Adw.AlertDialog(heading=heading)
        dlg.set_extra_child(self._diagnostics_list(dlg, diagnostics) if diagnostics else _details(message))
        dlg.add_response("ok", "OK")
        present_wide(dlg, self)

    # ----------------------------------------------------------------- diagnostics

    def _diagnostics_list(self, dlg: Adw.Dialog, items: list[Located]) -> Gtk.Widget:
        def show(item: Located) -> None:
            dlg.close()  # answers the question with its close response (cancel)
            GLib.idle_add(lambda: self.show_diagnostic(item) or False)

        return diagnostics_list(items, show, str(self.ctx.cfg.dir))

    def _raw_overrides(self) -> dict:
        raw = self._raw_pending()
        return raw.pending_override() if raw is not None else {}

    def _stop_live(self) -> None:
        self._live.stop()
        self.ctx.off_diagnostics(self._on_diagnostics)
        self.ctx.off_overrides(self._on_overrides)
        self.ctx.off_saved(self._refresh_overrides_after_save)

    def _update_row_hints(self) -> None:
        """Hints on the rows of every built page (findings, overrides)."""
        for page in self._pages.values():
            if hasattr(page, "update_diagnostics"):
                page.update_diagnostics()
            else:
                update_diagnostics(self.ctx, page)

    # ----------------------------------------------------------------- runtime overrides

    def refresh_overrides(self) -> None:
        """Menu "Refresh temporary changes": ask the running compositor again."""
        self.ctx.refresh_overrides()
        if not self.ctx.overrides:
            self.toast(_("No temporary changes"))

    def _refresh_overrides_after_save(self, _result) -> None:
        if not self.ctx.refresh_overrides():  # no new overrides: the hints still change ("Try" goes)
            self._update_row_hints()

    def _on_overrides(self) -> None:
        """New overrides: the banner, and hints with "Unset" on the rows of every built page."""
        found = self.ctx.overrides
        n = len(found)
        self.overrides_banner.set_title(esc(_("1 temporary change") if n == 1 else
                                            _("{n} temporary changes").format(n=n)))
        self.overrides_banner.set_tooltip_text(runtime_overrides.summary(found) or None)
        self.overrides_banner.set_revealed(bool(found))
        self._update_row_hints()
        self._update_changed_counts()

    def unset_all_overrides(self) -> None:
        """Banner "Unset all": asks first, the values set at runtime are gone afterwards."""
        found = dict(self.ctx.overrides)
        if not found:
            return
        self._ask(_("Unset all temporary changes?"),
                  _with_list(_("The file and the defaults apply again."), runtime_overrides.summary(found)),
                  [("cancel", _("Cancel")), ("unset", _("Unset all"))],
                  lambda r: r == "unset" and self.ctx.unset_overrides(None),
                  details=_list_details(runtime_overrides.summary(found)), destructive=("unset",))

    def _warn_overrides(self, edited: set[tuple]) -> None:
        """After saving: a runtime override of a saved key keeps winning over the file."""
        keys = runtime_overrides.touched(self.ctx.overrides, edited)
        if not keys:
            return
        listed = runtime_overrides.summary(self.ctx.overrides, keys)
        self._ask(_("Temporary value still applies") if len(keys) == 1 else _("Temporary values still apply"),
                  _with_list(_("Set with “umbriel config set”, it wins over the file until Umbriel exits.")
                             if len(keys) == 1 else
                             _("Set with “umbriel config set”, they win over the file until Umbriel exits."),
                             listed),
                  [("keep", _("Keep")), ("unset", _("Unset override") if len(keys) == 1 else _("Unset overrides"))],
                  lambda r: r == "unset" and self.ctx.unset_overrides(keys),
                  details=_list_details(listed), suggested="unset")

    def _on_diagnostics(self) -> None:
        """New findings: badges in the sidebar, hints on the rows of every built page."""
        by_page: dict[str, list[Located]] = {}
        for item in self.ctx.diagnostics:
            by_page.setdefault(page_for_section(item.section), []).append(item)
        i = 0
        while (row := self.sidebar.get_row_at_index(i)) is not None:
            i += 1
            items = by_page.get(row.page_id, [])
            n, kind = count_label(items)
            badge = row.badge
            badge.set_label(str(n))
            badge.set_visible(bool(items))
            for css in ("error", "warning"):
                (badge.add_css_class if css == kind else badge.remove_css_class)(css)
            text = _("Problems reported by Umbriel: {n}").format(n=n)
            lines = [it.diag.message for it in items[:8]] + (["…"] if len(items) > 8 else [])
            row.set_tooltip_text("\n".join([text, *lines]) if items else None)
            badge.update_property([Gtk.AccessibleProperty.LABEL], [text])
        self._update_row_hints()
        self._update_migrate_banner()

    # ----------------------------------------------------------------- settings of older Umbriel versions

    def _update_migrate_banner(self) -> None:
        """"N settings use names from older Umbriel versions" with "Switch all" (only fixes it can make)."""
        n = len(self.ctx.migrations())
        if n:
            self.migrate_banner.set_title(esc(
                _("1 setting uses a name from an older Umbriel version") if n == 1 else
                _("{n} settings use names from older Umbriel versions").format(n=n)))
        self.migrate_banner.set_revealed(bool(n))

    def _migrate_text(self, fixes: list[migrate.Fix]) -> str:
        """Each change in Umbriel once: what it is, notes on the way, the commit and how many settings follow it."""
        return "\n".join(f"• {text}" for text in migrate.summarize(fixes))

    def apply_migration(self, fix: migrate.Fix) -> None:
        """"Switch to …" of one finding: one undo step, as any other edit; saving writes it."""
        raw = self._raw_pending()
        tf = self.ctx.cfg.file_for(fix.file)
        if tf is None or (raw is not None and raw.pending_file() is tf):
            self.toast(_("This cannot be switched here now – edit it in the raw editor"))
            return
        self.ctx.apply_migrations([fix])
        self.refresh_all()
        note = _(fix.note) if fix.note else ""
        self.toast(" ".join(filter(None, [_("{key} switched – Undo brings it back").format(key=render_path(fix.path)),
                                          note])))

    def migrate_all(self) -> None:
        """Banner "Switch all": the changes in the diff dialog first, nothing is changed before "Switch"."""
        raw = self._raw_pending()
        fixes = [f for f in self.ctx.migrations()
                 if raw is None or raw.pending_file() is not self.ctx.cfg.file_for(f.file)]
        if not fixes:
            self.toast(_("Nothing to switch"))
            return
        groups = self.ctx.files_of(fixes)
        own = {str(tf.real_path): fs for tf, fs in groups}
        changes = diffview.edits(self.ctx.cfg, [tf for tf, _fs in groups],
                                 lambda tf: [migrate.apply(tf, f) for f in own[str(tf.real_path)]])

        def answered(accepted: bool) -> None:
            if not accepted:
                return
            self.ctx.apply_migrations(fixes)
            self.refresh_all()
            n = len(fixes)
            self.toast(_("1 setting switched – Undo brings it back") if n == 1 else
                       _("{n} settings switched – Undo brings them back").format(n=n))

        body = _("These settings are written as older Umbriel versions wrote them, and Umbriel ignores them now. "
                 "Switching writes them as Umbriel reads them today; nothing is saved yet.")
        dlg = diff_dialog.DiffDialog(changes, "migrate", answered, body=f"{body}\n\n{self._migrate_text(fixes)}")
        dlg.present(self)

    def show_diagnostic(self, item: Located) -> None:
        """Go to the option a finding belongs to, else to its line in the raw editor."""
        pid = page_for_section(item.section)
        row = self._row_of(pid) if pid != "raw" and item.path is not None else None
        if row is not None:
            self.sidebar.select_row(row)
            page = self._pages.get(pid)
            if self.current_page_id() == pid and page is not None:
                target = find_shown_row(page, item)
                if target is not None:
                    reveal_row(target)
                    return
        if item.diag.line:
            self.show_in_raw(item)

    def show_in_raw(self, item: Located) -> None:
        """A finding's line in the raw editor; without one, the line that sets its key."""
        if item.diag.line:
            self.sidebar.select_row(self._row_of("raw"))
            raw = self._pages.get("raw")
            if raw is not None and self.current_page_id() == "raw":
                raw.goto(item.diag.file, item.diag.line, item.diag.column)
        elif item.path is not None:
            self.show_location(item.diag.file or str(self.ctx.cfg.main.real_path), tuple(item.path))

    def remove_key(self, item: Located) -> None:
        """"Remove key" of a finding: one undo step, as any other edit; saving writes it."""
        tf = self.ctx.removable_key(item)
        raw = self._raw_pending()
        if tf is None or (raw is not None and raw.pending_file() is tf):
            self.toast(_("The key cannot be removed here now – edit it in the raw editor"))
            return
        self.ctx.delete(tf, tuple(item.path), prune=False)
        self.refresh_all()
        self.toast(_("{key} removed – Undo brings it back").format(key=render_path(item.path)))

    def show_location(self, file: str, path: tuple) -> None:
        """Open ``file`` in the raw editor at the line that sets ``path``."""
        tf = self.ctx.cfg.file_for(file)
        line = (line_of(tf.as_string(), path) if tf is not None else None) or 1
        self.sidebar.select_row(self._row_of("raw"))
        raw = self._pages.get("raw")
        if raw is not None and self.current_page_id() == "raw":
            raw.goto(file, line)

    # ----------------------------------------------------------------- file monitoring

    def _watch_files(self):
        for m in self._monitors:
            m.cancel()
        self._monitors = []
        for f in self.ctx.cfg.files:
            try:
                mon = Gio.File.new_for_path(str(f.real_path)).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            except GLib.Error:
                continue
            mon.connect("changed", self._on_file_changed)
            self._monitors.append(mon)

    def _on_file_changed(self, *_):
        GLib.timeout_add(300, self._check_external)

    def _check_external(self):
        left = self._ignore_monitor_until - GLib.get_monotonic_time()
        if left > 0:
            # right after saving: look again once that is over instead of dropping
            # the event, which may be a real change by another program
            if not self._check_deferred:
                self._check_deferred = True
                GLib.timeout_add(left // 1000 + 50, self._deferred_check)
            return False
        if not self.ctx.cfg.changed_on_disk():
            return False
        if self._dirty():
            # If only files without unsaved edits changed (a colour file another tool
            # rewrites, say), take them over and keep the user's edits. Typed text in
            # the raw editor belongs to one of the files: ask then, as for conflicts.
            if self._raw_pending() is not None or self.ctx.cfg.conflicts():
                self.banner.set_revealed(True)
            else:
                before = list(self.ctx.cfg.detached)
                self.ctx.cfg.refresh_from_disk()
                self._watch_files()
                self.refresh_all()
                gone = [f.path.name for f in self.ctx.cfg.detached if f not in before]
                if gone:  # not saved while nothing includes them
                    self.toast(_("{files} is no longer included; its unsaved changes come back when it is").format(
                        files=", ".join(gone)))
        else:
            self.ctx.cfg.reload()
            self._watch_files()
            self.refresh_all()
            broken = next((f for f in self.ctx.cfg.files if f.error), None)
            self.toast(_("{file} is not valid TOML – fix it before saving").format(file=broken.path.name) if broken
                       else _("The configuration changed on disk and was reloaded"))
        return False

    def _deferred_check(self):
        self._check_deferred = False
        return self._check_external()

    def _close_now(self) -> None:
        _preview_window.PreviewWindow.close_open()
        self.ctx.cfg.reload()
        self.destroy()

    def _on_close(self, *_args):  # not *_: that would shadow the gettext _
        outputs = self._pages.get("outputs")
        if outputs is not None and outputs.asking:  # closing without an answer reverts, as waiting does
            outputs.answer_then(False, self.close)
            return True
        if not self._dirty():
            _preview_window.PreviewWindow.close_open()  # it must not keep the app (and Umbriel) on the preview
            return False
        dlg = Adw.AlertDialog(heading=_("Unsaved changes"),
                              body=_("Save the changes before closing?"))
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("discard", _("Discard"))
        dlg.add_response("save", _("Save"))
        dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def saved_all(saved: bool) -> None:
            if not saved:
                return
            outputs = self._pages.get("outputs")
            if outputs is not None and outputs.asking:  # changed display settings: close after the answer
                outputs.answer_then(None, self.close)
            else:
                self._close_now()

        def resp(_d, r):
            if r == "discard":
                self._close_now()
            elif r == "save":
                self.save(saved_all)

        dlg.connect("response", resp)
        dlg.present(self)
        return True
