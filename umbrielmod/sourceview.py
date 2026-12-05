"""The text buffer and view of the raw editor: GtkSourceView 5 when it is installed.

GtkSourceView is optional. With it the raw editor gets TOML syntax
highlighting, line numbers, the current line and matching brackets marked,
automatic indentation and spaces for Tab, in a colour scheme that follows
light and dark mode. Without it the editor is a plain ``Gtk.TextView``, as
before. Everything else (search, the marked findings, undo) uses only the
``Gtk.TextBuffer`` API and works the same with either.
"""

from __future__ import annotations

import gi
from gi.repository import Adw, GObject, Gtk

try:
    gi.require_version("GtkSource", "5")
    from gi.repository import GtkSource
except (ImportError, ValueError):  # not installed, or only another major version
    GtkSource = None

LANGUAGE = "toml"
SCHEMES = {False: ("Adwaita", "classic"), True: ("Adwaita-dark", "classic-dark")}  # first one that exists
INDENT = 4
_initialized = False


def available() -> bool:
    return GtkSource is not None


def _init() -> None:
    global _initialized
    if not _initialized:
        GtkSource.init()
        _initialized = True


def new_buffer(language_id: str = LANGUAGE) -> Gtk.TextBuffer:
    """A buffer with undo; with GtkSourceView one that highlights TOML (or ``language_id``, e.g. "diff")."""
    if GtkSource is None:
        return Gtk.TextBuffer(enable_undo=True)
    _init()
    buffer = GtkSource.Buffer(enable_undo=True, highlight_syntax=True, highlight_matching_brackets=True,
                              implicit_trailing_newline=False)  # the text is the file's, byte for byte
    language = GtkSource.LanguageManager.get_default().get_language(language_id)
    if language is not None:
        buffer.set_language(language)
    _follow_style(buffer)
    return buffer


def new_view(buffer: Gtk.TextBuffer, *, editor: bool = True, **props) -> Gtk.TextView:
    """The view for *buffer* (from :func:`new_buffer`), with the given ``Gtk.TextView`` properties.

    ``editor=False``: text to read only (a diff), without line numbers and editing aids."""
    if GtkSource is None or not isinstance(buffer, GtkSource.Buffer):
        return Gtk.TextView(buffer=buffer, **props)
    if not editor:
        return GtkSource.View(buffer=buffer, **props)
    return GtkSource.View(buffer=buffer, show_line_numbers=True, highlight_current_line=True,
                          auto_indent=True, indent_on_tab=True, insert_spaces_instead_of_tabs=True,
                          tab_width=INDENT, indent_width=INDENT, smart_backspace=True, **props)


def scheme_for(dark: bool):
    """The style scheme for light or dark mode, or None when GtkSourceView has none of them."""
    manager = GtkSource.StyleSchemeManager.get_default()
    for name in SCHEMES[dark]:
        if (scheme := manager.get_scheme(name)) is not None:
            return scheme
    return None


def _follow_style(buffer) -> None:
    """Use the light or dark scheme now and whenever the app switches (e.g. a new Noctalia palette).

    A property binding, so nothing keeps the buffer alive: it ends with either object."""
    Adw.StyleManager.get_default().bind_property("dark", buffer, "style-scheme", GObject.BindingFlags.SYNC_CREATE,
                                                 lambda _binding, dark: scheme_for(dark))
