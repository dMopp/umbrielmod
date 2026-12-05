"""Validate the configuration in the background while it is edited.

Umbriel is asked after loading, after saving (the save's own validation is
reused) and a moment after the last change – never once per keystroke and never
on the main loop: `umbriel config validate` runs in a thread, at most one at a
time; a change during a run is checked once more after it. The located result
goes to ``ctx.diagnostics``.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib

from . import umbriel
from .context import AppContext
from .diagnostics import Diagnostics, locate

DELAY_MS = 700  # quiet time after the last change before Umbriel is asked


class LiveCheck:
    def __init__(self, ctx: AppContext, extra_overrides: Callable[[], dict[Path, str]] | None = None, *,
                 delay_ms: int = DELAY_MS):
        self.ctx = ctx
        self.extra_overrides = extra_overrides or dict  # e.g. text typed in the raw editor
        self.delay_ms = delay_ms
        self._timer = 0
        self._running = False
        self._again = False
        self._stopped = False
        self._last_key: tuple | None = None
        self.runs = 0  # validations started (for tests)

    # ----------------------------------------------------------------- what is validated

    def snapshot(self) -> tuple[dict[Path, str], dict[str, str], tuple]:
        """(overrides for Config.check, text of every file by real path, key)."""
        cfg = self.ctx.cfg
        overrides: dict[Path, str] = {f.real_path: f.as_string() for f in cfg.dirty_files()}
        overrides.update(cfg.dirty_raw())
        overrides.update(self.extra_overrides() or {})
        texts = {str(f.real_path): f.as_string() for f in cfg.files}
        texts.update({str(p): t for p, t in overrides.items()})
        key = (tuple(sorted((str(p), t) for p, t in overrides.items())),
               tuple((str(f.real_path), f.exists, f.text) for f in cfg.files))
        return overrides, texts, key

    def locate(self, validation: umbriel.Validation, texts: dict[str, str] | None = None) -> Diagnostics:
        texts = texts if texts is not None else self.snapshot()[1]

        def read_text(file: str) -> str | None:
            real = os.path.realpath(file)
            if real in texts:
                return texts[real]
            return Path(real).read_text(encoding="utf-8")

        return Diagnostics(locate(validation, read_text=read_text, schema=self.ctx.schema),
                           main=str(self.ctx.cfg.main.real_path))

    def apply(self, validation: umbriel.Validation | None) -> Diagnostics:
        """Show the findings of a validation of the current state (e.g. by save())."""
        if validation is None or validation.failed:  # Umbriel crashed: keep what is shown
            return self.locate(validation) if validation is not None else self.ctx.diagnostics
        _overrides, texts, key = self.snapshot()
        found = self.locate(validation, texts)
        if not self._stopped:
            self._last_key = key
            self.ctx.set_diagnostics(found)
        return found

    # ----------------------------------------------------------------- scheduling

    def schedule(self, delay_ms: int | None = None) -> None:
        """Validate after ``delay_ms`` without further calls (default: DELAY_MS)."""
        if self._stopped:
            return
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(self.delay_ms if delay_ms is None else delay_ms, self._fire)

    def cancel(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def stop(self) -> None:
        """For good (the window closes): no further runs, results are dropped."""
        self.cancel()
        self._stopped = True

    @property
    def busy(self) -> bool:
        return bool(self._timer) or self._running

    def _fire(self) -> bool:
        self._timer = 0
        if self._stopped:
            return False
        if self._running:
            self._again = True
            return False
        overrides, texts, key = self.snapshot()
        if key == self._last_key:
            return False  # nothing changed since the last result
        if not umbriel.available():
            return False  # no Umbriel, nothing to ask (saving says so)
        self._running = True
        self.runs += 1
        cfg = self.ctx.cfg

        def work():
            try:
                result = cfg.check(overrides)
            except Exception as exc:  # never leave _running set
                result = umbriel.Validation(output=str(exc), failed=True)
            GLib.idle_add(self._done, result, texts, key)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _done(self, result: umbriel.Validation, texts: dict[str, str], key: tuple) -> bool:
        self._running = False
        if self._stopped:
            return False
        if not result.failed:
            self._last_key = key
            self.ctx.set_diagnostics(self.locate(result, texts))
        if self._again:
            self._again = False
            self.schedule(0)
        return False
