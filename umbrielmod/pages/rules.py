"""Window and layer rules, with shortcuts to create a rule from an open window or layer."""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, Gtk

from .. import a11y, umbriel
from ..context import AppContext
from ..i18n import _
from ..rule_match import (
    BY_APP_ID,
    BY_BOTH,
    BY_TITLE,
    layer_items,
    layer_rule,
    window_match,
    window_match_choices,
    window_toast,
)
from ..widgets import ProblemsGroup, SuggestButton, TargetGroup, esc, update_diagnostics
from .schema_page import AoTGroup


class _IndexPicker(SuggestButton):
    """A SuggestButton that reports the position of the picked entry: open windows can share an app ID."""

    def _activated(self, _lb, row):
        self.get_popover().popdown()
        self._on_pick(row.get_index())


def _picker(button: SuggestButton, label: str, tooltip: str) -> SuggestButton:
    button.set_icon_name("")
    button.set_child(Adw.ButtonContent(icon_name="find-location-symbolic", label=label))
    button.set_tooltip_text(tooltip)
    a11y.label(button, label)
    return button


def match_dialog(win: dict, on_choice: Callable[[str], None]) -> Adw.AlertDialog:
    """Ask whether a rule for ``win`` matches its app ID, its title or both, showing each regex."""
    dlg = Adw.AlertDialog(heading=_("New window rule"), prefer_wide_layout=True,
                          body=_("Which property of the window should the rule match? "
                                 "The title of many apps changes with the open document."))
    group = Adw.PreferencesGroup()
    labels = {BY_APP_ID: _("App ID"), BY_TITLE: _("Title"), BY_BOTH: _("App ID and title")}
    checks: dict[str, Gtk.CheckButton] = {}
    first = None
    for by in (BY_APP_ID, BY_TITLE, BY_BOTH):
        match = window_match(win, by)
        check = Gtk.CheckButton(valign=Gtk.Align.CENTER, group=first)
        check.update_property([Gtk.AccessibleProperty.LABEL], [labels[by]])
        first = first or check
        preview = "\n".join(f"{k} = {v}" for k, v in match.items())
        row = Adw.ActionRow(title=labels[by], subtitle=f"<tt>{esc(preview)}</tt>", activatable_widget=check)
        row.add_prefix(check)
        row.set_sensitive(by in window_match_choices(win))
        group.add(row)
        checks[by] = check
    checks[window_match_choices(win)[0]].set_active(True)
    dlg.set_extra_child(group)
    dlg.add_response("cancel", _("Cancel"))
    dlg.add_response("create", _("Create rule"))
    dlg.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
    dlg.set_default_response("create")
    dlg.set_close_response("cancel")
    dlg.checks = checks  # for tests

    def respond(_dlg, response: str):
        if response == "create":
            on_choice(next(by for by, c in checks.items() if c.get_active()))

    dlg.connect("response", respond)
    return dlg


class WindowRulesPage(Adw.PreferencesPage):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self._windows: list[dict] = []

        def items():
            self._windows = umbriel.windows()
            return [(w.get("app_id") or _("(no app ID)"), w.get("title", "")) for w in self._windows]

        picker = _picker(_IndexPicker(items, lambda i: self.from_window(self._windows[i])),
                         _("From open window"), _("New rule for an open window, matching its app ID, title or both"))
        intro = Adw.PreferencesGroup(
            description=_("Rules apply in order; later rules override earlier ones. "
                          "Each rule only lists the keys it sets – add more with “Add”.")
        )
        self.add(intro)
        self.target = TargetGroup(ctx, ("window_rule",))
        self.add(self.target)
        self.problems = ProblemsGroup(ctx, ("window_rule",))  # keys no rule has a row for (unknown keys)
        self.add(self.problems)
        self.group = AoTGroup(ctx, "window_rule", ("window_rule",), extra_header=picker)
        self.add(self.group)
        self.problems.update(self)

    def from_window(self, win: dict):
        """Create a rule for the open window ``win``; asks how to match when it has both an app ID and a title."""
        choices = window_match_choices(win)
        if not choices:
            self.ctx.toast(_("This window has neither an app ID nor a title"))
            return

        def create(by: str):
            self.group.add_entry({"match": window_match(win, by)})
            self.ctx.toast(window_toast(win, by))

        if len(choices) == 1:
            create(choices[0])
        else:
            match_dialog(win, create).present(self.get_root())

    def refresh(self):
        self.target.update()
        self.group.refresh()
        self.problems.update(self)

    def update_diagnostics(self):
        update_diagnostics(self.ctx, self)
        self.problems.update(self)


class LayerRulesPage(Adw.PreferencesPage):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx

        def pick(namespace: str):
            self.group.add_entry(layer_rule(namespace))
            ctx.toast(_("Rule for layer {namespace} created").format(namespace=namespace))

        picker = _picker(SuggestButton(lambda: layer_items(umbriel.layers()), pick),
                         _("From open layer"), _("New rule matching the namespace of an open layer (bar, dock, launcher …)"))
        self.target = TargetGroup(ctx, ("layer_rule",))
        self.add(self.target)
        self.problems = ProblemsGroup(ctx, ("layer_rule",))
        self.add(self.problems)
        self.group = AoTGroup(ctx, "layer_rule", ("layer_rule",), extra_header=picker)
        self.add(self.group)
        self.problems.update(self)

    def refresh(self):
        self.target.update()
        self.group.refresh()
        self.problems.update(self)

    def update_diagnostics(self):
        update_diagnostics(self.ctx, self)
        self.problems.update(self)
