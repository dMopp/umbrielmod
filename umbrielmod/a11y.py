"""Names for screen readers.

GTK gives a button that shows only an icon no accessible name, and a tooltip is
not one either; an image without a name is read as "image". ``label()`` names
such a widget, ``icon()`` makes an image that is either named (it means
something on its own) or hidden from screen readers (decoration next to text
that says the same).
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

LABEL = Gtk.AccessibleProperty.LABEL


def label(widget: Gtk.Widget, text: str) -> Gtk.Widget:
    """Set the name a screen reader says for ``widget``; returns ``widget``."""
    widget.update_property([LABEL], [text])
    return widget


def icon(icon_name: str, text: str | None = None, **props) -> Gtk.Image:
    """An icon: named ``text`` when it carries meaning, otherwise left out for screen readers."""
    if text is None:
        return Gtk.Image(icon_name=icon_name, accessible_role=Gtk.AccessibleRole.PRESENTATION, **props)
    image = Gtk.Image(icon_name=icon_name, **props)
    if "tooltip_text" not in props:
        image.set_tooltip_text(text)
    return label(image, text)


def icon_button(button: Gtk.Widget, text: str, tooltip: str | None = None) -> Gtk.Widget:
    """Name an icon-only button (or toggle or menu button) and give it a tooltip."""
    button.set_tooltip_text(tooltip or text)
    return label(button, text)


def announce(widget: Gtk.Widget, text: str,
             priority: Gtk.AccessibleAnnouncementPriority = Gtk.AccessibleAnnouncementPriority.MEDIUM) -> bool:
    """Have a screen reader say ``text`` now; returns whether it was passed on.

    GTK's test backend has no announcements, and GTK 4.24 calls it regardless and
    crashes once ``widget`` has the focus. GTK also falls back to that backend when
    no accessibility bus is running, so without this check a desktop without
    AT-SPI would crash here. There is no screen reader to tell in that case anyway.
    """
    context = widget.get_at_context()
    if context is None or context.__gtype__.name == "GtkTestATContext":
        return False
    widget.announce(text, priority)
    return True
