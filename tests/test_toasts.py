"""Toasts do not pile up (no GTK: stand-in toasts)."""

from __future__ import annotations

from umbrielmod.toasts import Toasts


class FakeToast:
    def __init__(self, title: str, button: str | None = None):
        self.title, self.button, self.dismissed = title, button, False
        self._handlers = []

    def get_title(self):
        return self.title

    def get_button_label(self):
        return self.button

    def connect(self, signal, callback, *args):
        assert signal == "dismissed"
        self._handlers.append(callback)
        return len(self._handlers)

    def dismiss(self):  # as Adw.Toast: emits "dismissed"
        self.dismissed = True
        for cb in self._handlers:
            cb(self)


def queue():
    shown = []
    return Toasts(shown.append), shown


def test_the_same_notice_again_shows_the_one_already_there():
    q, shown = queue()
    first = q.add(FakeToast("Positions updated – not saved yet"))
    again = q.add(FakeToast("Positions updated – not saved yet"))
    assert again is first and shown == [first, first]  # shown again: its time starts anew
    assert q.alive == [first] and not first.dismissed


def test_a_new_notice_replaces_the_previous_one():
    q, shown = queue()
    saved = q.add(FakeToast("Saved"))
    moved = q.add(FakeToast("Positions updated – not saved yet"))
    assert saved.dismissed and not moved.dismissed and q.alive == [moved]
    assert shown == [saved, moved]


def test_a_toast_with_a_button_is_not_pushed_out_by_a_notice():
    q, _shown = queue()
    offer = q.add(FakeToast("Build done. Remove the older build?", "Remove…"))
    note = q.add(FakeToast("Saved"))
    assert not offer.dismissed and q.alive == [offer, note]
    other = q.add(FakeToast("Copied"))
    assert note.dismissed and not offer.dismissed and q.alive == [offer, other]


def test_a_toast_with_a_button_and_the_same_title_replaces_the_old_one():
    q, shown = queue()
    title = "Saved – some changes take effect only after restarting Umbriel"
    old = q.add(FakeToast(title, "Details"))
    new = q.add(FakeToast(title, "Details"))  # its details are those of the new save
    assert old.dismissed and new is not old and q.alive == [new] and shown == [old, new]


def test_dismissed_toasts_are_forgotten():
    q, shown = queue()
    first = q.add(FakeToast("Saved"))
    first.dismiss()  # timed out or closed by the user
    second = q.add(FakeToast("Saved"))
    assert second is not first and q.alive == [second] and shown == [first, second]
