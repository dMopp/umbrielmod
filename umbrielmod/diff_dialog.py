"""The dialog that shows a :class:`diffview.Changes`: before saving, from the
menu ("Show changes") and before a backup is loaded.

All files are in one scrollable, read-only text view: for each file a heading
line with its path, what kind of change it is and "+n −m", then its diff. One
view and not one per file: a text view lays its text out bit by bit and only
then knows its full height, so views stacked in a box get cut off, while a
view that scrolls itself handles any length. With GtkSourceView the diff is
highlighted as the "diff" language; either way added and removed lines get a
tinted background. The tint only repeats what the "+" and "−" at the start of
each line say.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, Gdk, GObject, Gtk, Pango

from . import settings, sourceview
from .diffview import Changes, FileDiff
from .i18n import _

SETTING = "review_changes"  # show the changes before saving (default: yes)

# (tag name, first characters of a diff line, properties)
TAGS = (
    ("diff-added", "+", {"paragraph_background_rgba": "rgba(46, 194, 126, 0.16)"}),
    ("diff-removed", "-", {"paragraph_background_rgba": "rgba(224, 27, 36, 0.16)"}),
    ("diff-hunk", "@@", {"weight": Pango.Weight.BOLD, "foreground_rgba": "rgba(53, 132, 228, 1)"}),
    ("diff-note", "\\", {"style": Pango.Style.ITALIC}),
)
HEADING_TAGS = {
    "diff-file": {"weight": Pango.Weight.BOLD, "scale": 1.15, "pixels_below_lines": 6},
    "diff-file-gap": {"pixels_above_lines": 22},  # space above every file but the first
    "diff-status": {"weight": Pango.Weight.NORMAL, "style": Pango.Style.ITALIC, "scale": 0.87},
    "diff-count-added": {"foreground_rgba": "rgba(38, 162, 105, 1)"},
    "diff-count-removed": {"foreground_rgba": "rgba(224, 27, 36, 1)"},
}


def review_enabled() -> bool:
    return settings.get(SETTING, True) is not False


def _rgba(text: str) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    rgba.parse(text)
    return rgba


def _status(diff: FileDiff) -> str:
    if diff.status == "new":
        return _("New file")
    if diff.status == "deleted":
        return _("Deleted")
    return _("Included by {file}").format(file=diff.included_by) if diff.included_by else ""


def diff_buffer(changes: Changes) -> tuple[Gtk.TextBuffer, list[int]]:
    """The text of every file's heading and diff, tagged; and the line number of each heading."""
    buffer = sourceview.new_buffer("diff")
    tags = {}
    for name, _prefix, props in TAGS:
        tags[name] = buffer.create_tag(name, **{k: _rgba(v) if k.endswith("_rgba") else v for k, v in props.items()})
    for name, props in HEADING_TAGS.items():
        tags[name] = buffer.create_tag(name, **{k: _rgba(v) if k.endswith("_rgba") else v for k, v in props.items()})
    # the "diff" language greys out lines that are no diff lines, the headings among them:
    # they get the text colour of light or dark mode (a binding: it ends with the tag)
    Adw.StyleManager.get_default().bind_property(
        "dark", tags["diff-file"], "foreground-rgba", GObject.BindingFlags.SYNC_CREATE,
        lambda _binding, dark: _rgba("rgba(255, 255, 255, 0.92)" if dark else "rgba(0, 0, 0, 0.82)"))
    headings: list[int] = []

    def add(text: str, *names: str) -> None:
        buffer.insert_with_tags(buffer.get_end_iter(), text, *(tags[n] for n in names))

    for i, diff in enumerate(changes.files):
        headings.append(buffer.get_line_count() - 1)
        gap = ("diff-file-gap",) if i else ()
        add(diff.label + "  ", "diff-file", *gap)
        status = _status(diff)
        if status:
            add(f"({status})  ", "diff-file", "diff-status", *gap)
        add(f"+{diff.added}", "diff-file", "diff-count-added", *gap)
        add(" ", "diff-file", *gap)
        add(f"−{diff.removed}", "diff-file", "diff-count-removed", *gap)
        add("\n", "diff-file", *gap)
        for j, line in enumerate(diff.lines):
            name = next((n for n, prefix, _p in TAGS if line.startswith(prefix)), None)
            end = "\n" if j < len(diff.lines) - 1 or i < len(changes.files) - 1 else ""
            if name is None:
                add(line + end)
            else:
                add(line, name)
                add(end)
    if hasattr(buffer, "set_enable_undo"):
        buffer.set_enable_undo(False)
    return buffer, headings


def diff_view(changes: Changes) -> Gtk.TextView:
    """The read-only diff of every file. It takes keyboard focus: with the cursor hidden,
    the arrow and page keys scroll it."""
    buffer, view_headings = diff_buffer(changes)
    view = sourceview.new_view(buffer, editor=False, editable=False, cursor_visible=False, monospace=True,
                               wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
                               left_margin=12, right_margin=12, css_classes=["diff-view"])
    view.headings = view_headings
    view.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                         [_("Changes"), changes.summary()])
    return view


class DiffDialog(Adw.Dialog):
    """Shows ``changes``. ``mode``: "save" (Cancel/Save and "Don't show again"),
    "restore" (Cancel/Restore), "migrate" (Cancel/Switch), "split" (Cancel/Split),
    "profile" (Cancel/Load) or "view" (Close). ``on_response`` gets True for the
    accepting button and False otherwise, exactly once (Escape and the close
    button count as Cancel)."""

    def __init__(self, changes: Changes, mode: str, on_response: Callable[[bool], None] | None = None, *,
                 heading: str = "", body: str = ""):
        titles = {"save": _("Review changes"), "restore": _("Restore backup?"), "migrate": _("Switch to the new names?"),
                  "split": _("Split into files?"), "profile": _("Load profile?"), "view": _("Unsaved changes")}
        # the diff scrolls; this only asks for a height that fits short diffs without empty space
        lines = sum(len(d.lines) for d in changes.files)
        height = 200 + 40 * len(changes.files) + 24 * len(changes.broken) + 18 * lines + (40 if body else 0)
        super().__init__(title=titles[mode], content_width=860, content_height=max(320, min(height, 760)))
        self.mode = mode
        self.changes = changes
        self._on_response = on_response or (lambda accepted: None)
        self._answered = False

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=18, margin_end=18,
                          margin_top=6)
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
        self.view = diff_view(changes)
        self.scroller = Gtk.ScrolledWindow(child=self.view, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        content.append(Gtk.Frame(child=self.scroller, css_classes=["view"], vexpand=True))

        bar = Gtk.Box(spacing=12, margin_start=18, margin_end=18, margin_top=12, margin_bottom=12)
        self.dont_ask = Gtk.CheckButton(label=_("_Don't show this before saving again"), use_underline=True,
                                        hexpand=True, visible=mode == "save")
        bar.append(self.dont_ask)
        if mode != "save":
            bar.append(Gtk.Box(hexpand=True))
        buttons = {"save": [("cancel", _("_Cancel")), ("accept", _("_Save"))],
                   "restore": [("cancel", _("_Cancel")), ("accept", _("_Restore"))],
                   "migrate": [("cancel", _("_Cancel")), ("accept", _("S_witch"))],
                   "split": [("cancel", _("_Cancel")), ("accept", _("S_plit"))],
                   "profile": [("cancel", _("_Cancel")), ("accept", _("_Load"))],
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
        tv.set_content(content)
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
