"""Toasts that do not pile up (no GTK here: the toasts are passed in).

An ``Adw.ToastOverlay`` shows toasts one after the other, so repeated notices
(moving an output several times, saving twice) used to queue up and stay on
screen long after they mattered. ``Toasts`` keeps the overlay to what is current:

- the same plain notice again (one without a button) is not queued a second
  time: the one already there is shown again, which starts its time anew;
- a new plain notice replaces the previous plain one, shown or still waiting;
- a toast with a button is never pushed out by a plain notice (its button may
  be what the user still wants); one with the same title replaces it, as its
  button may now do something else (the details of another save, say).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol


class Toast(Protocol):
    def get_title(self) -> str | None: ...
    def get_button_label(self) -> str | None: ...
    def dismiss(self) -> None: ...
    def connect(self, signal: str, callback: Callable, *args) -> int: ...


def is_plain(toast: Toast) -> bool:
    """A notice without a button."""
    return not toast.get_button_label()


class Toasts:
    """Adds toasts through ``show`` (``Adw.ToastOverlay.add_toast``) without letting them pile up."""

    def __init__(self, show: Callable[[Toast], None]):
        self._show = show
        self._alive: list[Toast] = []  # shown or waiting, oldest first

    @property
    def alive(self) -> list[Toast]:
        return list(self._alive)

    def add(self, toast: Toast) -> Toast:
        """Show ``toast``; returns the toast that is shown for it (an earlier equal one, maybe)."""
        title = toast.get_title()
        for old in list(self._alive):
            if old.get_title() != title:
                continue
            if is_plain(old) and is_plain(toast):
                self._show(old)  # already there: showing it again starts its time anew
                return old
            self._drop(old)  # same title, but a button that may do something else now
        if is_plain(toast):
            for old in [t for t in self._alive if is_plain(t)]:
                self._drop(old)
        self._alive.append(toast)
        toast.connect("dismissed", self._dismissed)
        self._show(toast)
        return toast

    def _drop(self, toast: Toast) -> None:
        if toast in self._alive:
            self._alive.remove(toast)
        toast.dismiss()

    def _dismissed(self, toast: Toast, *_args) -> None:
        if toast in self._alive:
            self._alive.remove(toast)
