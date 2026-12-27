"""Outputs: drag-and-drop arrangement plus per-output settings.

After a save that changed display settings the page asks whether to keep them
and puts the previous ones back unless confirmed in time (outputs_confirm)."""

from __future__ import annotations

import math
from collections.abc import Callable

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import a11y, umbriel
from .. import arrangement as keys
from .. import outputs_confirm as confirm
from ..context import AppContext
from ..i18n import _
from ..schema import important_first
from ..widgets import (
    ProblemsGroup,
    TargetGroup,
    doc_button,
    esc,
    full_labels,
    option_row,
    update_diagnostics,
)
from .preview_window import PreviewWindow
from .schema_page import config_path

SNAP = 40  # logical pixels
KEY_COMMIT_MS = 600  # arrow presses this close together are one move (one undo step)
MODE_OPTION = "output.<name>.mode"


def mode_keyword_label(word: str) -> str:
    """Name of a symbolic mode (``highest_refresh`` …) in the mode menu."""
    labels = {"highest_refresh": _("Highest refresh rate"), "highest_resolution": _("Highest resolution")}
    return labels.get(word, word)


def connected_output_options(leaves: list) -> list:
    """Options listed for a connected output: all but its mode, which has a row
    of its own (only that one: ``output.<name>.layout.mode`` is listed)."""
    return [o for o in leaves if o.path != MODE_OPTION]


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _position(value, live: tuple[int, int]) -> tuple[float, float]:
    """``position = [x, y]`` from the config; anything else (still unvalidated
    hand edits) falls back to where the output really is."""
    if isinstance(value, list) and len(value) == 2 and all(_number(v) for v in value):
        return value[0], value[1]
    return live


def _scale(value, live: float) -> float:
    for v in (value, live):
        if _number(v) and v > 0:
            return v
    return 1.0


class Arrangement(Gtk.DrawingArea):
    """Outputs drawn as rectangles in logical coordinates; drag to move.

    With the keyboard: Tab and Shift+Tab select the outputs one after the other
    (and then leave), the arrow keys move the selected one (with Shift further)."""

    def __init__(self, on_moved):
        super().__init__(content_height=240, hexpand=True, focusable=True, css_classes=["arrangement"])
        self.on_moved = on_moved
        self.rects: dict[str, list[float]] = {}  # name -> [x, y, w, h]
        self.labels: dict[str, str] = {}
        self.selected: str | None = None
        self._placed: dict[str, tuple[int, int]] = {}  # the positions before the user moves something
        self._drag: str | None = None
        self._dragging = False  # the pointer went further than a click may
        self._origin = (0.0, 0.0)
        self._view = (1.0, 0.0, 0.0)
        self._key_commit = 0
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._key)
        self.add_controller(key)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: self.queue_draw())
        focus.connect("leave", lambda *_a: (self._commit_keys(), self.queue_draw()))
        self.add_controller(focus)
        a11y.label(self, _("Arrangement of the outputs"))

    # ----------------------------------------------------------------- keyboard

    def do_focus(self, direction: Gtk.DirectionType) -> bool:
        """Tab walks through the outputs before it leaves the arrangement."""
        if direction not in (Gtk.DirectionType.TAB_FORWARD, Gtk.DirectionType.TAB_BACKWARD) or not self.rects:
            return Gtk.DrawingArea.do_focus(self, direction)
        forward = direction == Gtk.DirectionType.TAB_FORWARD
        nxt = keys.step_selection(list(self.rects), self.selected if self.has_focus() else None, forward)
        if nxt is None:
            return False
        self.select(nxt)
        if not self.has_focus():
            self.grab_focus()
        return True

    def select(self, name: str | None, *, announce: bool = True) -> None:
        self.selected = name if name in self.rects else None
        self._describe(announce)
        self.queue_draw()

    def _describe(self, announce: bool) -> None:
        """What a screen reader says about the arrangement: the selected output, where it is, the keys."""
        if self.selected is None:
            text = _("No output selected. Tab selects an output, the arrow keys move it.")
        else:
            x, y = self.rects[self.selected][:2]
            text = _("{output} selected, at {x}, {y}. The arrow keys move it by {step} pixels, with Shift by {big}; "
                     "Tab selects the next output.").format(output=self.selected, x=round(x), y=round(y),
                                                            step=keys.STEP, big=keys.BIG_STEP)
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])
        if announce and self.selected is not None and self.has_focus():
            x, y = self.rects[self.selected][:2]
            a11y.announce(self, _("{output} at {x}, {y}").format(output=self.selected, x=round(x), y=round(y)))

    def _key(self, _ctl, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        if self.selected is None or self._drag is not None:
            return False
        delta = keys.arrow_delta(Gdk.keyval_name(keyval) or "", bool(state & Gdk.ModifierType.SHIFT_MASK))
        if delta is None:
            return False
        keys.nudge(self.rects, self.selected, *delta)
        self._describe(True)
        self.queue_draw()
        # a series of presses becomes one change: written (and the page rebuilt) once they pause
        if self._key_commit:
            GLib.source_remove(self._key_commit)
        self._key_commit = GLib.timeout_add(KEY_COMMIT_MS, lambda: self._commit_keys(from_timer=True))
        return True

    def _commit_keys(self, *, from_timer: bool = False) -> bool:
        """Write the keyboard moves now (also when the focus leaves); returns False for GLib."""
        if not self._key_commit:
            return False
        if not from_timer:
            GLib.source_remove(self._key_commit)
        self._key_commit = 0
        self._report_move()
        return False

    def _positions(self) -> dict[str, tuple[int, int]]:
        return {name: (round(r[0]), round(r[1])) for name, r in self.rects.items()}

    def _report_move(self) -> None:
        """Hand over the new positions, the top-left output at 0,0. Nothing to hand over when no
        output moved, or only all of them together (a single one always ends up at 0,0)."""
        if self._positions() == self._placed:
            return
        positions = keys.normalize(self.rects)
        self.queue_draw()
        if positions != self._placed:
            self.on_moved(positions)

    def set_outputs(self, rects: dict, labels: dict):
        self.rects = {k: list(v) for k, v in rects.items()}
        self._placed = self._positions()
        self.labels = labels
        self.select(self.selected, announce=False)

    def _bounds(self):
        xs = [r[0] for r in self.rects.values()] + [r[0] + r[2] for r in self.rects.values()]
        ys = [r[1] for r in self.rects.values()] + [r[1] + r[3] for r in self.rects.values()]
        return min(xs), min(ys), max(xs), max(ys)

    def _compute_view(self, w, h):
        if not self.rects:
            return 1.0, 0.0, 0.0
        x0, y0, x1, y1 = self._bounds()
        pad = 0.25
        bw, bh = (x1 - x0) * (1 + 2 * pad) or 1, (y1 - y0) * (1 + 2 * pad) or 1
        scale = min(w / bw, h / bh)
        ox = (w - (x1 - x0) * scale) / 2 - x0 * scale
        oy = (h - (y1 - y0) * scale) / 2 - y0 * scale
        return scale, ox, oy

    def _draw(self, _area, cr, w, h):
        if self._drag is None:
            self._view = self._compute_view(w, h)
        scale, ox, oy = self._view
        accent = self.get_color()  # .arrangement in theme.py
        parent = self.get_parent()
        fg = parent.get_color() if parent is not None else accent
        focused = self.has_focus()
        for name, (x, y, rw, rh) in self.rects.items():
            sx, sy, sw, sh = ox + x * scale, oy + y * scale, rw * scale, rh * scale
            active = name == self._drag or name == self.selected
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.45 if active else 0.25)
            cr.rectangle(sx, sy, sw, sh)
            cr.fill_preserve()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.8)
            cr.set_line_width(3 if name == self.selected else 2)
            cr.stroke()
            if focused and name == self.selected:  # the focus ring: where the arrow keys act
                cr.set_source_rgba(accent.red, accent.green, accent.blue, 1.0)
                cr.set_line_width(2)
                cr.set_dash([4.0, 3.0])
                cr.rectangle(sx - 4, sy - 4, sw + 8, sh + 8)
                cr.stroke()
                cr.set_dash([])
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 1.0)
            cr.select_font_face("Sans")
            cr.set_font_size(13)
            text = self.labels.get(name, name)
            ext = cr.text_extents(name)
            cr.move_to(sx + (sw - ext.width) / 2, sy + sh / 2)
            cr.show_text(name)
            cr.set_font_size(11)
            ext2 = cr.text_extents(text)
            cr.move_to(sx + (sw - ext2.width) / 2, sy + sh / 2 + 16)
            cr.show_text(text)

    def _hit(self, px, py):
        scale, ox, oy = self._view
        for name, (x, y, w, h) in reversed(list(self.rects.items())):
            if ox + x * scale <= px <= ox + (x + w) * scale and oy + y * scale <= py <= oy + (y + h) * scale:
                return name
        return None

    def _begin(self, _g, x, y):
        self._commit_keys()
        self._drag = self._hit(x, y)
        self._dragging = False
        self.grab_focus()
        if self._drag:
            self.select(self._drag, announce=False)
            r = self.rects[self._drag]
            self._origin = (r[0], r[1])

    def _update(self, _g, dx, dy):
        if not self._drag:
            return
        if not self._dragging and not self.drag_check_threshold(0, 0, round(dx), round(dy)):
            return  # a click whose pointer shook a little
        self._dragging = True
        scale = self._view[0]
        r = self.rects[self._drag]
        r[0] = self._origin[0] + dx / scale
        r[1] = self._origin[1] + dy / scale
        self._snap(self._drag)
        self.queue_draw()

    def _snap(self, name):
        r = self.rects[name]
        best_x, best_y = None, None
        for other, (x, y, w, h) in self.rects.items():
            if other == name:
                continue
            for cand in (x - r[2], x + w, x, x + w - r[2]):
                if abs(cand - r[0]) < SNAP and (best_x is None or abs(cand - r[0]) < abs(best_x - r[0])):
                    best_x = cand
            for cand in (y - r[3], y + h, y, y + h - r[3]):
                if abs(cand - r[1]) < SNAP and (best_y is None or abs(cand - r[1]) < abs(best_y - r[1])):
                    best_y = cand
        if best_x is not None:
            r[0] = best_x
        if best_y is not None:
            r[1] = best_y

    def _end(self, *_):
        name = self._drag
        self._drag = None
        self.queue_draw()
        if name:
            self._report_move()


class OutputsPage(Adw.PreferencesPage):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self._groups: list = []
        # keep-or-revert after saving display settings
        self._tracker = confirm.SaveTracker()
        self._reverting = False  # the revert's own save asks nothing more
        self._changes: list[confirm.SavedChange] | None = None  # being asked about
        self._asking_soon: list[confirm.SavedChange] | None = None  # from the next idle moment on
        self._answered: Callable[[], None] | None = None  # runs once after the answer (and the revert)
        self._dialog: Adw.AlertDialog | None = None
        self._countdown: confirm.Countdown | None = None
        self._timer = 0
        # while it is part of a shown window (switching pages keeps it realized;
        # closing the window unrealizes it)
        self.connect("realize", self._attach)
        self.connect("unrealize", self._detach)
        # findings of keys no row here edits (unknown keys of an output, say); first on the page
        self.problems = ProblemsGroup(ctx, ("output",))
        self.add(self.problems)
        self.target = TargetGroup(ctx, ("output",))
        self.add(self.target)
        self.refresh()

    def _config_key(self, out: umbriel.Output) -> str:
        """Name of the [output.X] table for a connected output."""
        outputs_cfg = self.ctx.cfg.effective(("output",)) or {}
        for candidate in (out.name, out.config_name, out.description):
            if candidate and candidate in outputs_cfg:
                return candidate
        return out.name

    def refresh(self):
        old = getattr(self, "arrangement", None)
        selected = old.selected if old is not None else None
        had_focus = old is not None and old.has_focus()
        if old is not None:
            old._commit_keys()  # a keyboard move still waiting is written first
            old.on_moved = lambda _positions: None  # the old one is gone: its focus leaving writes nothing
        for g in self._groups:
            self.remove(g)
        self._groups.clear()
        live = umbriel.outputs()
        cfg = self.ctx.cfg
        self.target.update()

        arr_group = Adw.PreferencesGroup(
            title=_("Arrangement"),
            description=_("Drag to move; edges snap together. Positions are logical pixels (after scaling)."
                          ) + " " + _("With the keyboard: Tab selects an output, the arrow keys move it by {step} "
                                      "pixels (with Shift by {big}).").format(step=keys.STEP, big=keys.BIG_STEP),
        )
        self.arrangement = Arrangement(self._moved)
        self.arrangement.selected = selected
        frame = Gtk.Frame(child=self.arrangement)
        arr_group.add(frame)
        self._push(arr_group)

        rects, labels = {}, {}
        self._keys = {}
        for out in live:
            key = self._config_key(out)
            self._keys[out.name] = key
            pos = _position(cfg.effective(("output", key, "position")), out.position)
            scale = _scale(cfg.effective(("output", key, "scale")), out.scale)
            mode = out.current_mode
            mw, mh = (mode.width, mode.height) if mode else (1920, 1080)
            if out.transform in ("90", "270", "flipped-90", "flipped-270"):
                mw, mh = mh, mw
            rects[out.name] = (pos[0], pos[1], mw / scale, mh / scale)
            labels[out.name] = f"{math.floor(mw / scale)}×{math.floor(mh / scale)} @ {scale:g}"
        self.arrangement.set_outputs(rects, labels)
        if had_focus:  # the rebuilt arrangement takes over where the keys were
            GLib.idle_add(lambda: self.arrangement.grab_focus() and False)
        if len(live) < 2:
            arr_group.set_description(arr_group.get_description() + " " + _("Only one monitor connected."))

        leaves = important_first("output.<name>", self.ctx.schema.leaves("output.<name>", stop_at_collections=False))
        handled = set()
        for out in live:
            key = self._keys[out.name]
            handled.add(key)
            g = Adw.PreferencesGroup(title=esc(out.name), description=esc(out.description))
            g.add(self._mode_row(out, key))
            for opt in connected_output_options(leaves):
                g.add(option_row(self.ctx, opt, config_path("output.<name>", ("output", key), opt)))
            self._push(g)

        self._remember()
        for key in (cfg.effective(("output",)) or {}):
            if key in handled:
                continue
            g = Adw.PreferencesGroup(title=esc(key), description=_("Not connected – settings are kept."))
            for opt in leaves:
                g.add(option_row(self.ctx, opt, config_path("output.<name>", ("output", key), opt)))
            self._push(g)
        self.problems.update(self)

    def update_diagnostics(self):
        update_diagnostics(self.ctx, self)
        self.problems.update(self)

    def _mode_row(self, out: umbriel.Output, key: str) -> Adw.ComboRow:
        path = ("output", key, "mode")
        current = self.ctx.cfg.effective(path)
        if isinstance(current, str) and (mode := umbriel.configured_mode(out.modes, current)) is not None:
            current = mode.config_string()  # "@60" in the file may mean the 59.94 Hz mode
        keywords = list(umbriel.mode_keywords()) if out.modes else []  # nothing to pick from without modes
        values = [None] + keywords + [m.config_string() for m in out.modes]
        labels = ([_("Automatic (preferred mode)")] + [mode_keyword_label(w) for w in keywords]
                  + [m.label() for m in out.modes])
        if current and current not in values:
            values.append(current)
            labels.append(_("{mode} (from config)").format(mode=current))
        row = full_labels(Adw.ComboRow(title=_("Mode"), model=Gtk.StringList.new(labels), use_markup=True))
        row.set_subtitle(esc(self.ctx.docs.describe("output.<name>.mode") or _("Resolution and refresh rate")))
        row.add_suffix(doc_button(self.ctx, self.ctx.docs.url("output.<name>.mode"), "mode"))
        row.set_subtitle_lines(2)
        row.set_selected(values.index(current) if current in values else 0)

        def changed(*_args):  # not *_: that would hide the gettext _
            v = values[row.get_selected()]
            tf = self.ctx.cfg.write_file(path)
            if v is None:
                if tf.has(path):
                    self.ctx.delete(tf, path)
                elif (owner := self.ctx.cfg.winner(path)) is not None:  # a locked include sets it
                    self.ctx.toast(_("Set in {file}").format(file=owner.path.name))
            else:
                self.ctx.set(tf, path, v)

        row.connect("notify::selected", changed)
        return row

    def _moved(self, positions: dict):
        moves = [(("output", self._keys.get(name, name), "position"), [x, y]) for name, (x, y) in positions.items()]
        files = {path: self.ctx.cfg.write_file(path) for path, _value in moves}

        def do():
            for path, value in moves:
                files[path].set(path, value)

        self.ctx.edit(list(dict.fromkeys(files.values())), do)
        self.ctx.toast(_("Positions updated – not saved yet"))
        GLib.idle_add(lambda: self.refresh() and False)

    def _push(self, g):
        self.add(g)
        self._groups.append(g)

    # ----------------------------------------------------------------- keep or revert

    def _window(self):
        """The main window (it has ``save(on_done)``), or None outside one."""
        root = self.get_root()
        return root if root is not None and hasattr(root, "save") else None

    def _remember(self) -> None:
        if self._changes is None:
            self._tracker.remember(self.ctx.cfg.files)

    def _attach(self, *_args):
        self._detach()
        self.ctx.on_changed(self._remember)
        self.ctx.on_saved(self._on_saved)
        self._remember()

    def _detach(self, *_args):
        self.ctx.off_saved(self._on_saved)
        self.ctx.off_changed(self._remember)
        self._stop_timer()
        self._changes = self._asking_soon = self._answered = None
        if self._dialog is not None:
            dlg, self._dialog = self._dialog, None
            dlg.force_close()

    def _on_saved(self, _result) -> None:
        changes = self._tracker.saved(self.ctx.cfg.files)
        # editing for a test build: the running Umbriel never reads that copy
        if changes and not self._reverting and self.ctx.live:
            # after the window's own handling of the save (toast, file monitors)
            self._asking_soon = changes
            GLib.idle_add(self._ask_now)

    def _ask_now(self) -> bool:
        changes, self._asking_soon = self._asking_soon, None
        if changes is not None:
            self.ask_keep(changes)
        return False

    @property
    def asking(self) -> bool:
        """Saved display settings wait for "keep" or "revert"."""
        return self._changes is not None or self._asking_soon is not None

    def answer_then(self, keep: bool | None, then: Callable[[], None]) -> None:
        """Run ``then`` after the question was answered and a revert saved; with ``keep`` given
        that is the answer, now."""
        self._answered = then
        if keep is None:
            return
        self._ask_now()
        dlg = self._dialog
        self._decided(keep)
        if dlg is not None:
            dlg.force_close()

    def ask_keep(self, changes: list[confirm.SavedChange]) -> None:
        """Ask whether to keep saved display settings; revert unless confirmed in time."""
        win = self._window()
        if win is None or self._changes is not None:
            return
        # Umbriel reads the saved settings only when it is not on a preview's configuration
        PreviewWindow.close_open()
        self._changes = changes
        self._countdown = confirm.Countdown()
        dlg = Adw.AlertDialog(heading=_("Keep these display settings?"))
        dlg.add_response("revert", _("Revert"))
        dlg.add_response("keep", _("Keep changes"))
        dlg.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
        # Escape, closing and Enter on a screen one cannot read all mean: revert
        dlg.set_close_response("revert")
        dlg.set_default_response("revert")
        dlg.connect("response", lambda _d, rid: self._decided(rid == "keep"))
        self._dialog = dlg
        self._update_body()
        self._timer = GLib.timeout_add(250, self._tick)
        dlg.present(win)

    def _update_body(self) -> None:
        if self._dialog is not None and self._countdown is not None:
            self._dialog.set_body(_("Umbriel applied the new display settings. If the screen does not look right, "
                                    "just wait: the previous settings return in {seconds} s.").format(
                seconds=self._countdown.remaining()))

    def _tick(self) -> bool:
        if self._countdown is None:
            self._timer = 0
            return False
        if self._countdown.expired:
            self._timer = 0
            dlg = self._dialog
            self._decided(False)
            if dlg is not None:
                dlg.force_close()
            return False
        self._update_body()
        return True

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._countdown = None

    def _decided(self, keep: bool) -> None:
        changes, self._changes = self._changes, None
        if changes is None:  # closing after an answer reports the close response once more
            return
        self._stop_timer()
        self._dialog = None
        if keep:
            self.ctx.toast(_("Display settings kept"))
            self._run_answered()
        else:
            self.revert(changes)

    def _run_answered(self) -> None:
        then, self._answered = self._answered, None
        if then is not None:
            # once the question itself is gone: a window with an open dialog does not close
            GLib.idle_add(lambda: then() and False)

    def revert(self, changes: list[confirm.SavedChange]) -> None:
        """Put the previous display settings back (one undo step per file) and save."""
        cfg = self.ctx.cfg
        # the main file first: it decides which of the other files are part of the configuration
        for change in sorted(changes, key=lambda c: c.path != cfg.main.abs_path):
            tf = next((f for f in cfg.files if f.abs_path == change.path), None)
            if tf is not None:
                self.ctx.edit(tf, lambda tf=tf, change=change: confirm.apply_revert(tf, change))
                if tf is cfg.main:
                    cfg.resolve_includes()
        self.refresh()
        win = self._window()
        if win is None:
            return

        def done(saved: bool) -> None:
            self._reverting = False
            self.ctx.toast(_("Previous display settings restored") if saved else
                           _("Previous display settings restored, but not saved"))
            if saved:
                self._run_answered()
            self._answered = None  # not saved: the window stays, nothing gets lost

        self._reverting = True
        # warnings were accepted with the settings now reverted; asking again, or showing
        # the changes, on a screen nobody can read would keep it black. A conflict still asks.
        win.save(done, accept_warnings=True, reviewed=True)
