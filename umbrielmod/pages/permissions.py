"""Permissions: what the running Umbriel remembers it allowed applications to do.

Two kinds of approval are remembered and can be revoked over the IPC socket:
global shortcuts (``global-shortcuts``, ``global-shortcuts-revoke``) and input
capture (``input-capture-permissions``, ``input-capture-revoke``). Nothing here is
in the configuration: revoking acts on the running compositor at once, after a
question. An Umbriel without these commands shows a note instead.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, Gtk

from .. import shortcuts
from ..context import AppContext
from ..docs import section_url
from ..i18n import _
from ..widgets import doc_button, esc, icon_button


class PermissionsPage(Gtk.Box):
    def __init__(self, ctx: AppContext, window: Gtk.Window | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ctx, self.window = ctx, window
        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        bar.append(Gtk.Label(label=_("What the running Umbriel allows applications to do. "
                                     "Changes here take effect at once; nothing is saved in the configuration."),
                             xalign=0, hexpand=True, wrap=True, css_classes=["dim-label"]))
        bar.append(icon_button("view-refresh-symbolic", _("Ask Umbriel again"), self.refresh))
        bar.append(doc_button(ctx, section_url("security", "Global shortcut approval"), _("Permissions")))
        self.append(bar)
        self.page = Adw.PreferencesPage(vexpand=True)
        self.append(self.page)
        self._groups: list[Adw.PreferencesGroup] = []
        self.refresh()

    # ----------------------------------------------------------------- building

    def refresh(self) -> None:
        for g in self._groups:
            self.page.remove(g)
        self._groups.clear()
        self._push(self._shortcut_group(shortcuts.global_shortcuts(timeout=1.5)))
        self._push(self._capture_group(shortcuts.capture_grants(timeout=1.5)))

    def _push(self, g: Adw.PreferencesGroup) -> None:
        self.page.add(g)
        self._groups.append(g)

    @staticmethod
    def _note(group: Adw.PreferencesGroup, answer: shortcuts.Answer) -> None:
        if answer.unsupported:
            text = _("This Umbriel cannot list these permissions.")
        else:
            text = _("Umbriel did not answer: {error}").format(error=answer.error)
        row = Adw.ActionRow(title=esc(text), title_lines=3)
        row.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic", valign=Gtk.Align.CENTER))
        group.add(row)

    @staticmethod
    def _empty(group: Adw.PreferencesGroup, text: str) -> None:
        group.add(Adw.ActionRow(title=esc(text), css_classes=["dim-label"]))

    @staticmethod
    def _revoke_button(label: str, tooltip: str, callback: Callable[[], None]) -> Gtk.Button:
        btn = Gtk.Button(label=label, valign=Gtk.Align.CENTER, tooltip_text=tooltip, css_classes=["flat", "error"])
        btn.connect("clicked", lambda *_a: callback())
        return btn

    def _shortcut_group(self, answer: shortcuts.Answer) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(
            title=_("Global shortcuts"),
            description=_("Applications whose global shortcuts you approved. Revoking stops their shortcuts and "
                          "closes their sessions; they have to ask again. Chords set on the Global shortcuts "
                          "page stay in the configuration."))
        g.kind = "global_shortcuts"
        if not answer.ok:
            self._note(g, answer)
            return g
        apps: list[shortcuts.App] = answer.value
        if not apps:
            self._empty(g, _("No application has asked for global shortcuts"))
            return g
        for app in apps:
            n = len(app.shortcuts)
            parts = [_("1 shortcut") if n == 1 else _("{n} shortcuts").format(n=n),
                     _("running") if app.live else _("remembered")]
            if any(s.pending for s in app.shortcuts):
                parts.append(_("waiting for approval"))
            row = Adw.ActionRow(title=esc(app.application or _("(no application ID)")), subtitle=esc(" · ".join(parts)))
            row.set_tooltip_text("\n".join(f"{s.id}: {s.description}" if s.description else s.id
                                           for s in app.shortcuts) or None)
            btn = self._revoke_button(_("Revoke…"), _("Forget the approval of {app}").format(app=app.application),
                                      lambda a=app.application: self._confirm_shortcuts(a))
            row.add_suffix(btn)
            row.revoke_button = btn
            row.application = app.application
            g.add(row)
        if len(apps) > 1:
            g.add(self._all_row(_("Forget the approval of every application"),
                                lambda: self._confirm_shortcuts(shortcuts.ALL)))
        return g

    def _capture_group(self, answer: shortcuts.Answer) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(
            title=_("Input capture"),
            description=_("Applications allowed to take over the keyboard and pointer, such as Deskflow sharing "
                          "them with another computer. Revoking stops their capture at once."))
        g.kind = "input_capture"
        g.set_header_suffix(doc_button(self.ctx, section_url("security", "Input capture"), _("Input capture")))
        if not answer.ok:
            self._note(g, answer)
            return g
        grants: list[shortcuts.CaptureGrant] = answer.value
        if not grants:
            self._empty(g, _("No application is allowed to capture input"))
            return g
        for grant in grants:
            caps = ", ".join(shortcuts.capability_names(grant.capabilities)) or _("nothing")
            parts = [caps, shortcuts.persist_label(grant.persist_mode), _("ID {id}").format(id=grant.id)]
            row = Adw.ActionRow(title=esc(grant.application or _("Unnamed application")),
                                subtitle=esc(" · ".join(parts)))
            btn = self._revoke_button(_("Revoke…"), _("Forget this permission and stop its capture"),
                                      lambda gr=grant: self._confirm_capture(gr))
            row.add_suffix(btn)
            row.revoke_button = btn
            row.grant_id = grant.id
            g.add(row)
        if len(grants) > 1:
            g.add(self._all_row(_("Forget every permission and stop all captures"), lambda: self._confirm_capture(None)))
        return g

    @staticmethod
    def _all_row(tooltip: str, callback: Callable[[], None]) -> Adw.ButtonRow:
        row = Adw.ButtonRow(title=_("Revoke all…"), tooltip_text=tooltip)
        row.add_css_class("destructive-action")
        row.connect("activated", lambda *_a: callback())
        row.revoke_all = True
        return row

    # ----------------------------------------------------------------- revoking

    def _ask(self, heading: str, body: str, on_yes: Callable[[], None]) -> Adw.AlertDialog:
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("revoke", _("Revoke"))
        dlg.set_response_appearance("revoke", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: on_yes() if r == "revoke" else None)
        dlg.present(self.window or self)
        self.question = dlg  # for tests
        return dlg

    def _done(self, ok: bool, err: str, success: str) -> None:
        self.ctx.toast(success if ok else _("Umbriel refused: {error}").format(error=err))
        self.refresh()

    def _confirm_shortcuts(self, application: str) -> None:
        if application == shortcuts.ALL:
            heading = _("Revoke all global shortcut approvals?")
            body = _("Every application's global shortcuts stop working and its sessions close. Applications "
                     "have to ask again, and you approve them again in Umbriel's prompt.")
            success = _("All global shortcut approvals revoked")
        else:
            heading = _("Revoke the global shortcuts of {app}?").format(app=application)
            body = _("Its global shortcuts stop working and its sessions close. When it asks again, you approve "
                     "it again in Umbriel's prompt. Chords in the configuration stay.")
            success = _("Global shortcuts of {app} revoked").format(app=application)
        self._ask(heading, body, lambda: self._done(*shortcuts.revoke_global_shortcuts(application), success))

    def _confirm_capture(self, grant: shortcuts.CaptureGrant | None) -> None:
        if grant is None:
            heading = _("Revoke all input capture permissions?")
            body = _("Every remembered permission is forgotten and running captures stop. Applications have to "
                     "ask again.")
            target, success = shortcuts.ALL, _("All input capture permissions revoked")
        else:
            name = grant.application or _("Unnamed application")
            heading = _("Revoke input capture for {app}?").format(app=name)
            body = _("The permission is forgotten and its capture stops at once. The application has to ask again.")
            target, success = grant.id, _("Input capture permission of {app} revoked").format(app=name)
        self._ask(heading, body, lambda: self._done(*shortcuts.revoke_capture(target), success))
