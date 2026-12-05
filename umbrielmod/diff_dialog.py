"""The dialog that shows a :class:`diffview.Changes`: before saving, from the
menu ("Show changes") and before a backup is loaded.

Each file gets a section with its path, what kind of change it is and
"+n −m", then its diff. With GtkSourceView the diff is highlighted as the
"diff" language; either way added and removed lines get a tinted background.
The tint only repeats what the "+" and "−" at the start of each line say.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, Gdk, Gtk, Pango

from . import settings, sourceview
from .diffview import Changes, FileDiff
from .i18n import _

SETTING = "review_changes"  # show the changes before saving (default: yes)

# (tag name, first characters of the line, properties)
TAGS = (
    ("diff-added", "+", {"paragraph_background_rgba": "rgba(46, 194, 126, 0.16)"}),
    ("diff-removed", "-", {"paragraph_background_rgba": "rgba(224, 27, 36, 0.16)"}),
    ("diff-hunk", "@@", {"weight": Pango.Weight.BOLD, "foreground_rgba": "rgba(53, 132, 228, 1)"}),
    ("diff-note", "\\", {"style": Pango.Style.ITALIC}),
)


def review_enabled() -> bool:
    return settings.get(SETTING, True) is not False


def _rgba(text: str) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    rgba.parse(text)
    return rgba


def diff_view(diff: FileDiff) -> Gtk.TextView:
    """The read-only diff of one file, keyboard-focusable so it can be read and scrolled without a mouse."""
    buffer = sourceview.new_buffer("diff")
    tags = {}
    for name, _prefix, props in TAGS:
        props = {k: _rgba(v) if k.endswith("_rgba") else v for k, v in props.items()}
        tags[name] = buffer.create_tag(name, **props)
    buffer.set_text(diff.text)
    for i, line in enumerate(diff.lines):
        name = next((n for n, prefix, _p in TAGS if line.startswith(prefix)), None)
        if name is None:
            continue
        ok, start = buffer.get_iter_at_line(i)
        if ok:
            end = start.copy()
            end.forward_to_line_end()
            buffer.apply_tag(tags[name], start, end)
    if hasattr(buffer, "set_enable_undo"):
        buffer.set_enable_undo(False)
    view = sourceview.new_view(buffer, editor=False, editable=False, cursor_visible=False, monospace=True,
                               wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8,
                               left_margin=10, right_margin=10, css_classes=["diff-view"])
    view.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                         [_("Changes in {file}").format(file=diff.label), diff.stat_spoken()])
    return view


def _status(diff: FileDiff) -> str:
    if diff.status == "new":
        return _("New file")
    if diff.status == "deleted":
        return _("Deleted")
    return _("Included by {file}").format(file=diff.included_by) if diff.included_by else ""


def file_section(diff: FileDiff) -> Gtk.Widget:
    """Path, kind of change and "+n −m" above the diff."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    head = Gtk.Box(spacing=8)
    path = Gtk.Label(label=diff.label, xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                     selectable=True, css_classes=["heading", "monospace"])
    head.append(path)
    status = _status(diff)
    if status:
        head.append(Gtk.Label(label=status, valign=Gtk.Align.CENTER, css_classes=["kind-badge"]))
    stat = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, tooltip_text=diff.stat_spoken())
    stat.append(Gtk.Label(label=f"+{diff.added}", css_classes=["success", "numeric"]))
    stat.append(Gtk.Label(label=f"−{diff.removed}", css_classes=["error", "numeric"]))
    stat.update_property([Gtk.AccessibleProperty.LABEL], [diff.stat_spoken()])
    head.append(stat)
    box.append(head)
    box.append(Gtk.Frame(child=diff_view(diff), css_classes=["view"]))
    return box


class DiffDialog(Adw.Dialog):
    """Shows ``changes``. ``mode``: "save" (Cancel/Save and "Don't show again"),
    "restore" (Cancel/Restore) or "view" (Close). ``on_response`` gets True
    for Save/Restore and False otherwise, exactly once (Escape and the close
    button count as Cancel)."""

    def __init__(self, changes: Changes, mode: str, on_response: Callable[[bool], None] | None = None, *,
                 heading: str = "", body: str = ""):
        titles = {"save": _("Review changes"), "restore": _("Restore backup?"), "view": _("Unsaved changes")}
        # a text view reports its full height only after laying its text out, later than the
        # dialog measures itself: ask for a height from the number of lines (smaller windows shrink it)
        lines = sum(len(d.lines) for d in changes.files)
        height = 170 + 70 * len(changes.files) + 20 * len(changes.broken) + 18 * lines + (40 if body else 0)
        super().__init__(title=titles[mode], content_width=860, content_height=max(320, min(height, 760)))
        self.mode = mode
        self.changes = changes
        self._on_response = on_response or (lambda accepted: None)
        self._answered = False

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=18, margin_end=18,
                          margin_top=6, margin_bottom=18)
        if heading:
            content.append(Gtk.Label(label=heading, xalign=0, wrap=True, css_classes=["title-3"]))
        if body:
            content.append(Gtk.Label(label=body, xalign=0, wrap=True))
        self.summary = Gtk.Label(label=changes.summary(), xalign=0, wrap=True, css_classes=["dim-label"])
        content.append(self.summary)
        for label, error in changes.broken:
            note = Gtk.Label(label=_("{file} is not valid TOML and is not saved: {error}").format(
                file=label, error=error.splitlines()[0] if error else ""),
                xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["warning"])
            content.append(note)
        self.sections = [file_section(d) for d in changes.files]
        for section in self.sections:
            content.append(section)
        scroller = Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)

        bar = Gtk.Box(spacing=12, margin_start=18, margin_end=18, margin_top=12, margin_bottom=12)
        self.dont_ask = Gtk.CheckButton(label=_("_Don't show this before saving again"), use_underline=True,
                                        hexpand=True, visible=mode == "save")
        bar.append(self.dont_ask)
        if mode != "save":
            bar.append(Gtk.Box(hexpand=True))
        buttons = {"save": [("cancel", _("_Cancel")), ("accept", _("_Save"))],
                   "restore": [("cancel", _("_Cancel")), ("accept", _("_Restore"))],
                   "view": [("cancel", _("_Close"))]}[mode]
        self.buttons: dict[str, Gtk.Button] = {}
        for rid, label in buttons:
            btn = Gtk.Button(label=label, use_underline=True, css_classes=["pill"])
            btn.connect("clicked", lambda _b, r=rid: self.respond(r == "accept"))
            bar.append(btn)
            self.buttons[rid] = btn
        main = self.buttons.get("accept") or self.buttons["cancel"]
        main.add_css_class("suggested-action")
        self.set_default_widget(main)
        self.set_focus(main)

        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.set_content(scroller)
        tv.add_bottom_bar(bar)
        self.set_child(tv)
        self.connect("closed", lambda _d: self._answer(False))  # Escape, the close button

    def respond(self, accepted: bool) -> None:
        """Answer as if the button was pressed, and close."""
        self._answer(accepted)
        self.close()

    def _answer(self, accepted: bool) -> None:
        if self._answered:
            return
        self._answered = True
        if self.mode == "save" and self.dont_ask.get_active():
            settings.set(SETTING, False)
        self._on_response(accepted)
