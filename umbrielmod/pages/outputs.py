"""Outputs: drag-and-drop arrangement plus per-output settings.

After a save that changed display settings the page asks whether to keep them
and puts the previous ones back unless confirmed in time (outputs_confirm)."""

from __future__ import annotations

import math

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from .. import outputs_confirm as confirm
from .. import umbriel
from ..context import AppContext
from ..i18n import _
from ..widgets import doc_button, esc, option_row
from .schema_page import config_path

SNAP = 40  # logical pixels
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
    """Outputs drawn as rectangles in logical coordinates; drag to move."""

    def __init__(self, on_moved):
        super().__init__(content_height=240, hexpand=True)
        self.on_moved = on_moved
        self.rects: dict[str, list[float]] = {}  # name -> [x, y, w, h]
        self.labels: dict[str, str] = {}
        self._drag: str | None = None
        self._origin = (0.0, 0.0)
        self._view = (1.0, 0.0, 0.0)
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)

    def set_outputs(self, rects: dict, labels: dict):
        self.rects = {k: list(v) for k, v in rects.items()}
        self.labels = labels
        self.queue_draw()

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
        fg = self.get_color()
        for name, (x, y, rw, rh) in self.rects.items():
            sx, sy, sw, sh = ox + x * scale, oy + y * scale, rw * scale, rh * scale
            active = name == self._drag
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.55 if active else 0.35)
            cr.rectangle(sx, sy, sw, sh)
            cr.fill_preserve()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.8)
            cr.set_line_width(2)
            cr.stroke()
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
        self._drag = self._hit(x, y)
        if self._drag:
            r = self.rects[self._drag]
            self._origin = (r[0], r[1])

    def _update(self, _g, dx, dy):
        if not self._drag:
            return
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
        if not name:
            return
        # normalise so the top-left output sits at 0,0
        x0, y0, *_rest = self._bounds()
        for r in self.rects.values():
            r[0], r[1] = r[0] - x0, r[1] - y0
        self.queue_draw()
        self.on_moved({k: (round(v[0]), round(v[1])) for k, v in self.rects.items()})


class OutputsPage(Adw.PreferencesPage):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self._groups: list = []
        # keep-or-revert after saving display settings
        self._tracker = confirm.SaveTracker()
        self._save_action: Gio.SimpleAction | None = None
        self._hook = 0
        self._handler = 0
        self._changes: list[confirm.SavedChange] | None = None  # being asked about
        self._dialog: Adw.AlertDialog | None = None
        self._countdown: confirm.Countdown | None = None
        self._timer = 0
        self.connect("realize", self._attach)
        self.connect("unrealize", self._detach)
        self.refresh()

    def _config_key(self, out: umbriel.Output) -> str:
        """Name of the [output.X] table for a connected output."""
        outputs_cfg = self.ctx.cfg.main.get(("output",)) or {}
        for candidate in (out.name, out.config_name, out.description):
            if candidate and candidate in outputs_cfg:
                return candidate
        return out.name

    def refresh(self):
        for g in self._groups:
            self.remove(g)
        self._groups.clear()
        live = umbriel.outputs()
        tf = self.ctx.cfg.main

        arr_group = Adw.PreferencesGroup(
            title=_("Arrangement"),
            description=_("Drag to move; edges snap together. Positions are logical pixels (after scaling)."),
        )
        self.arrangement = Arrangement(self._moved)
        frame = Gtk.Frame(child=self.arrangement)
        arr_group.add(frame)
        self._push(arr_group)

        rects, labels = {}, {}
        self._keys = {}
        for out in live:
            key = self._config_key(out)
            self._keys[out.name] = key
            pos = _position(tf.get(("output", key, "position")), out.position)
            scale = _scale(tf.get(("output", key, "scale")), out.scale)
            mode = out.current_mode
            mw, mh = (mode.width, mode.height) if mode else (1920, 1080)
            if out.transform in ("90", "270", "flipped-90", "flipped-270"):
                mw, mh = mh, mw
            rects[out.name] = (pos[0], pos[1], mw / scale, mh / scale)
            labels[out.name] = f"{math.floor(mw / scale)}×{math.floor(mh / scale)} @ {scale:g}"
        self.arrangement.set_outputs(rects, labels)
        if len(live) < 2:
            arr_group.set_description(arr_group.get_description() + " " + _("Only one monitor connected."))

        leaves = [o for o in self.ctx.schema.leaves("output.<name>", stop_at_collections=False)]
        handled = set()
        for out in live:
            key = self._keys[out.name]
            handled.add(key)
            g = Adw.PreferencesGroup(title=esc(out.name), description=esc(out.description))
            g.add(self._mode_row(out, key))
            for opt in connected_output_options(leaves):
                g.add(option_row(self.ctx, opt, config_path("output.<name>", ("output", key), opt)))
            self._push(g)

        for key in (tf.get(("output",)) or {}):
            if key in handled:
                continue
            g = Adw.PreferencesGroup(title=esc(key), description=_("Not connected – settings are kept."))
            for opt in leaves:
                g.add(option_row(self.ctx, opt, config_path("output.<name>", ("output", key), opt)))
            self._push(g)

    def _mode_row(self, out: umbriel.Output, key: str) -> Adw.ComboRow:
        tf = self.ctx.cfg.main
        path = ("output", key, "mode")
        current = tf.get(path)
        keywords = list(umbriel.mode_keywords()) if out.modes else []  # nothing to pick from without modes
        values = [None] + keywords + [m.config_string() for m in out.modes]
        labels = ([_("Automatic (preferred mode)")] + [mode_keyword_label(w) for w in keywords]
                  + [m.label() for m in out.modes])
        if current and current not in values:
            values.append(current)
            labels.append(_("{mode} (from config)").format(mode=current))
        row = Adw.ComboRow(title=_("Mode"), model=Gtk.StringList.new(labels), use_markup=True)
        row.set_subtitle(esc(self.ctx.docs.describe("output.<name>.mode") or _("Resolution and refresh rate")))
        row.add_suffix(doc_button(self.ctx, self.ctx.docs.url("output.<name>.mode"), "mode"))
        row.set_subtitle_lines(2)
        row.set_selected(values.index(current) if current in values else 0)

        def changed(*_):
            v = values[row.get_selected()]
            if v is None:
                if tf.has(path):
                    self.ctx.delete(tf, path)
            else:
                self.ctx.set(tf, path, v)

        row.connect("notify::selected", changed)
        return row

    def _moved(self, positions: dict):
        tf = self.ctx.cfg.main

        def do():
            for name, (x, y) in positions.items():
                tf.set(("output", self._keys.get(name, name), "position"), [x, y])

        self.ctx.edit(tf, do)
        self.ctx.toast(_("Positions updated – not saved yet"))
        GLib.idle_add(lambda: self.refresh() and False)

    def _push(self, g):
        self.add(g)
        self._groups.append(g)

    # ----------------------------------------------------------------- keep or revert

    def _window(self):
        """The main window (it has ``save(on_done)``), or None outside one."""
        root = self.get_root()
        return root if root is not None and hasattr(root, "save") and hasattr(root, "get_visible_dialog") else None

    def _attach(self, *_args):
        win = self._window()
        action = win.lookup_action("save") if win is not None else None
        if not isinstance(action, Gio.SimpleAction) or self._hook:
            return
        self._save_action = action
        # The hook runs before every handler of the action, so it sees the files
        # as they were before saving; the handler, connected after the window's
        # own, runs once the window has saved or asked its first question.
        self._hook = GObject.add_emission_hook(Gio.SimpleAction, "activate", self._before_save)
        self._handler = action.connect("activate", self._after_save)

    def _detach(self, *_args):
        if self._hook:
            GObject.remove_emission_hook(Gio.SimpleAction, "activate", self._hook)
            self._hook = 0
        if self._handler and self._save_action is not None:
            self._save_action.disconnect(self._handler)
            self._handler = 0
        self._save_action = None
        self._tracker.cancel()
        self._stop_timer()
        self._changes = None
        if self._dialog is not None:
            self._dialog.force_close()
            self._dialog = None

    def _before_save(self, action, *_args) -> bool:
        if action is self._save_action and self._changes is None:
            self._tracker.before_save(self.ctx.cfg.files)
        return True  # keep the hook

    def _after_save(self, *_args) -> None:
        win = self._window()
        if not self._tracker.pending or win is None:
            return
        dlg = win.get_visible_dialog()
        if dlg is None:
            self._saved()
            return
        # a question came first: the files now hold what is written once it is answered
        self._tracker.saving(self.ctx.cfg.files)
        self._wait_for(dlg)

    def _wait_for(self, dlg: Adw.Dialog) -> None:
        def closed(*_args):
            GLib.idle_add(self._next_question)

        dlg.connect("closed", closed)

    def _next_question(self) -> bool:
        win = self._window()
        dlg = win.get_visible_dialog() if win is not None else None
        if dlg is not None:  # the answer led to another question (warnings after a conflict …)
            self._wait_for(dlg)
        else:
            self._saved()
        return False

    def _saved(self) -> None:
        changes = self._tracker.after_save(self.ctx.cfg.files)
        if changes:
            self.ask_keep(changes)

    def ask_keep(self, changes: list[confirm.SavedChange]) -> None:
        """Ask whether to keep saved display settings; revert unless confirmed in time."""
        win = self._window()
        if win is None or self._changes is not None:
            return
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
        else:
            self.revert(changes)

    def revert(self, changes: list[confirm.SavedChange]) -> None:
        """Put the previous display settings back (one undo step per file) and save."""
        files = {f.abs_path: f for f in self.ctx.cfg.files}
        for change in changes:
            tf = files.get(change.path)
            if tf is not None:
                self.ctx.edit(tf, lambda tf=tf, change=change: confirm.apply_revert(tf, change))
        self.refresh()
        win = self._window()
        if win is None:
            return

        def done(saved: bool) -> None:
            self.ctx.toast(_("Previous display settings restored") if saved else
                           _("Previous display settings restored, but not saved"))

        win.save(done)
