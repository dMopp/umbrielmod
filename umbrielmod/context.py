"""State shared by all pages: config, schema, docs and change notification."""

from __future__ import annotations

import time
from collections.abc import Callable

from . import diagnostics, migrate, runtime_overrides, testdrive, umbriel
from .config import Config, TomlFile, toml_literal
from .diagnostics import Diagnostics, Located
from .docs import Docs
from .i18n import _
from .schema import Schema


class AppContext:
    def __init__(self, cfg: Config, schema: Schema, docs: Docs):
        self.cfg = cfg
        self.schema = schema
        self.docs = docs
        self._actions: list[umbriel.Action] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._saved_listeners: list[Callable[[object], None]] = []
        self.toast: Callable[[str], None] = print
        self.open_uri: Callable[[str], None] = lambda uri: None
        self._last_edit: tuple = ()
        self._last_edit_time = 0.0
        # findings of the last `umbriel config validate` (see live_check.LiveCheck)
        self.diagnostics = Diagnostics()
        self._diagnostics_listeners: list[Callable[[], None]] = []
        self.request_check: Callable[[], None] = lambda: None  # validate soon (debounced)
        self.show_diagnostic: Callable[[Located], None] = lambda item: None  # go to its option or line
        # the line that sets a key in a file, in the raw editor (file: real path, path: config path)
        self.show_location: Callable[[str, tuple], None] = lambda file, path: None
        self.show_in_raw: Callable[[Located], None] = lambda item: None  # a finding's line in the raw editor
        self.reload_pages: Callable[[], None] = lambda: None  # rebuild them (which file gets an edit changed)
        self.remove_key: Callable[[Located], None] = lambda item: None  # see removable_key
        self.migrate: Callable[[migrate.Fix], None] = lambda fix: None  # see migration_for
        # runtime overrides of the running compositor (`umbriel config set`): config path -> active value
        self.overrides: dict[tuple[str, ...], object] = {}
        self.changed_only = False  # schema pages show only options that differ from the default
        # Umbriel Test Drive: the build edited for (None: the system Umbriel) and the
        # configuration of the system Umbriel to go back to
        self.build = None
        self.system_config = cfg.main.path if cfg is not None else None
        self._overrides_listeners: list[Callable[[], None]] = []

    @property
    def live(self) -> bool:
        """Edits can be tried on the running compositor (previews, `config set`):
        not while editing a test build's config copy from the normal session,
        which the running system Umbriel never reads; but in the test session of
        a build, whose compositor is that build running on the copy."""
        return not umbriel.using_build() or umbriel.in_test_session()

    # ----------------------------------------------------------------- lazy data

    @property
    def actions(self) -> list[umbriel.Action]:
        if self._actions is None:
            self._actions = umbriel.actions()
        return self._actions

    # ----------------------------------------------------------------- edits

    def on_changed(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def off_changed(self, callback: Callable[[], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def changed(self) -> None:
        for cb in list(self._listeners):
            cb()

    def on_saved(self, callback: Callable[[object], None]) -> None:
        """``callback(result)`` after every successful save (``result``: Config.SaveResult)."""
        self._saved_listeners.append(callback)

    def off_saved(self, callback: Callable[[object], None]) -> None:
        if callback in self._saved_listeners:
            self._saved_listeners.remove(callback)

    def saved(self, result) -> None:
        if self.build is not None:  # its session file takes the copy's autostart list as it is now
            # as stored now: the Test Drive page switches autostart entries on objects of its own
            testdrive.write_session_config(testdrive.load_build(self.build.path) or self.build)
        for cb in list(self._saved_listeners):
            cb(result)

    # ----------------------------------------------------------------- diagnostics

    def on_diagnostics(self, callback: Callable[[], None]) -> None:
        """``callback()`` whenever ``diagnostics`` changed."""
        self._diagnostics_listeners.append(callback)

    def off_diagnostics(self, callback: Callable[[], None]) -> None:
        if callback in self._diagnostics_listeners:
            self._diagnostics_listeners.remove(callback)

    def set_diagnostics(self, diagnostics: Diagnostics) -> bool:
        """Store new findings; listeners hear of it only when they differ."""
        if diagnostics == self.diagnostics:
            self.diagnostics = diagnostics  # same findings, maybe newer paths
            return False
        self.diagnostics = diagnostics
        for cb in list(self._diagnostics_listeners):
            cb()
        return True

    def removable_key(self, item: Located) -> TomlFile | None:
        """The file to remove the key of a finding from with "Remove key", None when that is not safe.

        See :func:`diagnostics.removable`; the file must also be loaded, valid TOML and
        without text typed in the raw editor that is not saved yet."""
        if not item.diag.file or item.path is None:
            return None
        tf = self.cfg.file_for(item.diag.file)
        if tf is None or tf.error is not None or tf.real_path in self.cfg.dirty_raw():
            return None
        if not diagnostics.removable(item, tf.as_string()) or not tf.has(tuple(item.path)):
            return None
        return tf

    def migration_for(self, item: Located) -> migrate.Fix | None:
        """How to switch a finding about a setting older Umbriel versions spelled differently
        (:mod:`umbrielmod.migrate`), None when there is none or the file cannot take it now:
        not loaded, not valid TOML, typed text in the raw editor not applied yet, or not
        writable (an include in /etc or the Nix store is only shown)."""
        if not item.diag.file or item.path is None:
            return None
        tf = self.cfg.file_for(item.diag.file)
        if tf is None or tf.error is not None or tf.real_path in self.cfg.dirty_raw() or self.cfg.unwritable([tf], {}):
            return None
        names = [a.name for a in self.actions] if item.path and item.path[0] in ("keybinds", "hot_corners") else None
        return migrate.fix_for(item, tf, schema=self.schema, actions=names or None)

    def migrations(self) -> list[migrate.Fix]:
        """Every fix for the current findings, each once."""
        return migrate.unique(f for it in self.diagnostics if (f := self.migration_for(it)) is not None)

    def files_of(self, fixes: list[migrate.Fix]) -> list[tuple[TomlFile, list[migrate.Fix]]]:
        out: dict[str, tuple[TomlFile, list[migrate.Fix]]] = {}
        for fix in fixes:
            tf = self.cfg.file_for(fix.file)
            if tf is not None:
                out.setdefault(str(tf.real_path), (tf, []))[1].append(fix)
        return list(out.values())

    def apply_migrations(self, fixes: list[migrate.Fix]) -> None:
        """Make the edits of ``fixes``: one undo step per file, as any other edit."""
        for tf, own in self.files_of(fixes):
            self.edit(tf, lambda tf=tf, own=own: [migrate.apply(tf, fix) for fix in own])

    # ----------------------------------------------------------------- included files

    def set_unlocked(self, tf: TomlFile, on: bool) -> None:
        """Allow or end editing an included file in UmbrielMod (remembered by its path)."""
        self.cfg.set_unlocked(tf, on)
        if on:
            self.toast(_("{file} can now be edited here").format(file=tf.path.name))
        self.reload_pages()

    # ----------------------------------------------------------------- runtime overrides

    def on_overrides(self, callback: Callable[[], None]) -> None:
        """``callback()`` whenever ``overrides`` changed."""
        self._overrides_listeners.append(callback)

    def off_overrides(self, callback: Callable[[], None]) -> None:
        if callback in self._overrides_listeners:
            self._overrides_listeners.remove(callback)

    def set_overrides(self, overrides: dict) -> bool:
        """Store the overrides found; listeners hear of it only when they differ."""
        if overrides == self.overrides:
            return False
        self.overrides = dict(overrides)
        for cb in list(self._overrides_listeners):
            cb()
        return True

    def refresh_overrides(self) -> bool:
        """Ask the running compositor for its overrides (a few ms; none without
        a compositor). Called on start, after saving and on request, never polled."""
        if not self.live:  # those of the running system Umbriel do not apply to a build's config copy
            return self.set_overrides({})
        sections = self.schema.sections() if self.schema is not None else []
        return self.set_overrides(umbriel.overrides(sections))

    def override_for(self, path: tuple) -> tuple[tuple[str, ...], object] | None:
        return runtime_overrides.override_for(self.overrides, path)

    def unset_overrides(self, keys: list[tuple] | None = None) -> bool:
        """Drop overrides (all of them for None) so the file or default applies again."""
        if keys is None:
            ok, message = umbriel.unset_all_overrides()
        else:
            ok, message = True, ""
            for key in keys:
                done, why = umbriel.unset_override(key)
                if not done and key in self.overrides:  # one that is gone already is no failure
                    ok, message = False, why
        self.refresh_overrides()
        if ok:
            self.toast(_("Temporary change removed") if keys is not None and len(keys) == 1 else
                       _("Temporary changes removed"))
        else:
            self.toast(_("Could not unset: {message}").format(message=message))
        return ok

    def try_value(self, path: tuple, value) -> bool:
        """Apply a value to the running compositor only (`umbriel config set`), without saving it."""
        if not self.live:
            self.toast(_("Live previews and temporary changes act on the running Umbriel; "
                         "they are off while editing for a test build."))
            return False
        ok, message = umbriel.set_override(path, toml_literal(value))
        self.refresh_overrides()
        if ok:
            self.toast(_("Applied temporarily, not saved"))
        else:
            self.toast(_("Umbriel refused the value: {message}").format(message=message))
        return ok

    def checkpoint(self, tf: TomlFile, path: tuple = ()) -> None:
        """Record an undo step; rapid edits of the same field are coalesced."""
        now = time.monotonic()
        key = (str(tf.real_path), path)
        if key != self._last_edit or now - self._last_edit_time > 1.5 or not path:
            self.cfg.checkpoint(tf)
        self._last_edit, self._last_edit_time = key, now

    def set(self, tf: TomlFile, path: tuple, value) -> None:
        self.checkpoint(tf, path)
        tf.set(path, value)
        self.changed()

    def delete(self, tf: TomlFile, path: tuple, *, prune: bool = True) -> None:
        self.checkpoint(tf, path)
        tf.delete(path, prune=prune)
        self.changed()

    def undo(self) -> bool:
        # the next edit must start a new undo step even if it hits the same field
        self._last_edit = ()
        return self.cfg.undo()

    def redo(self) -> bool:
        self._last_edit = ()
        return self.cfg.redo()

    def edit(self, tf: TomlFile | list[TomlFile], fn: Callable[[], None]) -> None:
        """Run a structural edit (several changes) of one or more files as one undo step."""
        self.cfg.checkpoint(*(tf if isinstance(tf, list) else [tf]))
        self._last_edit = ()
        fn()
        self.changed()
