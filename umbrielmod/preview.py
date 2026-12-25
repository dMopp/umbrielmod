"""Live previews rendered by Umbriel itself.

Umbriel can only apply presets it has loaded. For effects that are not part of
the running configuration (catalogue effects, or animation effects that need
their event selection), a preview session writes a copy of the saved
``config.toml`` next to it that additionally includes the effect, validates it
and switches the compositor to it with ``umbriel config-replace``. Stopping the
session switches back to the real file. Nothing the user saved is modified.

Border and window presets are then applied to the preview window only
(``effect-<slot>-set <name> --window <window-id>``); screen and cursor presets are
applied globally on request and reset when the preview closes.
"""

from __future__ import annotations

import fcntl
import os
import re
import stat
import tempfile
from pathlib import Path

from . import config as cfgmod
from . import paths, shaders, umbriel
from .i18n import _

PREVIEW_NAME = ".umbrielmod-preview.toml"


def preview_path(cfg: cfgmod.Config) -> Path:
    return cfg.dir / PREVIEW_NAME


def active_config(cfg: cfgmod.Config) -> Path:
    """The file the running compositor uses (what a preview must switch back to).
    Without a detectable compositor: Umbriel's default config path."""
    found = umbriel.running_config()
    return Path(found) if found else cfgmod.default_config_path()


def is_active(cfg: cfgmod.Config) -> bool:
    """Is the edited configuration the one the compositor is running? In a test
    session the compositor runs the session file, which includes the edited
    config copy next to it."""
    active = active_config(cfg)
    if umbriel.in_test_session():
        active = active.parent / "config.toml"
    return os.path.realpath(active) == os.path.realpath(cfg.main.abs_path)


def _back_to(cfg: cfgmod.Config) -> Path:
    """The file to switch back to after a preview."""
    return active_config(cfg) if umbriel.in_test_session() else cfg.main.abs_path


def _lock(cfg: cfgmod.Config) -> int | None:
    """Claim the preview file: a descriptor to close afterwards, None while a preview runs, in this
    or another UmbrielMod. The directory is locked, as the file itself is replaced; a crash releases it."""
    fd = os.open(cfg.dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError:
        pass  # a file system without locks: as if nobody else were there
    return fd


def recover(cfg: cfgmod.Config) -> tuple[bool, str] | None:
    """Undo a preview left behind by a crash, not one that is still shown.

    Returns None when there was none, else (ok, message). If Umbriel cannot
    switch back, the preview file stays (Umbriel may still be using it) and
    the next start tries again."""
    path = preview_path(cfg)
    if not path.exists() and not path.is_symlink():
        return None
    lock = _lock(cfg)
    if lock is None:
        return None
    try:
        # back to what the compositor was started with – not to the edited file,
        # which may be another config (`umbrielmod -c other.toml`)
        ok, msg = umbriel.config_replace(str(active_config(cfg)))
        if not ok:
            return False, msg
        path.unlink(missing_ok=True)
    except OSError as exc:
        return False, str(exc)
    finally:
        os.close(lock)
    return True, ""


def _write_private(target: Path, text: str, like: Path) -> None:
    """Write ``target`` atomically with the permissions of ``like`` (at most
    0600 when ``like`` cannot be read). A symlink at ``target`` is replaced,
    not followed."""
    try:
        mode = stat.S_IMODE(like.stat().st_mode)
    except OSError:
        mode = 0o600
    fd, tmp = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), mode & 0o666)
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _loaded_presets(cfg: cfgmod.Config) -> set[str]:
    """Presets defined by the configuration as saved on disk."""
    disk = cfgmod.Config(cfg.main.path)
    return set(shaders.preset_names(disk))


class PreviewSession:
    def __init__(self, cfg: cfgmod.Config, effect: shaders.Effect):
        self.cfg = cfg
        self.effect = effect
        self.palette: bool | None = None  # None: as configured; else override `palette`
        self.windows: list[tuple[str, int, int]] = []
        self.replaced = False
        self.applied: list[tuple[str, ...]] = []  # reset actions to run on stop
        self._locked: int | None = None  # see _lock
        self.closed = False  # after stop(): late timers must not switch anything on again

    @property
    def kind(self) -> str:
        return self.effect.kind

    @property
    def name(self) -> str:
        return self.effect.name

    def animation_events(self) -> list[str]:
        return [p[1] for p, _v in shaders.activation_changes(self.effect)
                if len(p) == 3 and p[0] == "animation" and p[2] == "effect"]

    def start(self, windows: list[tuple[str, int, int]] | None = None) -> tuple[bool, str]:
        """Load a temporary copy of the saved config that has the preset (and,
        for animations, its event selection) plus floating rules for our own
        preview windows ``(title, width, height)``. Returns (ok, message)."""
        if windows is not None:
            self.windows = list(windows)
        if self.closed:
            return False, _("The preview was closed.")
        if umbriel.using_build() and not umbriel.in_test_session():
            # the compositor runs the system Umbriel, not the build being edited for
            return False, _("Live previews and temporary changes act on the running Umbriel; "
                             "they are off while editing for a test build.")
        if not self.cfg.main.exists:  # nothing to switch back to afterwards
            return False, _("Save the configuration once before using the live preview.")
        if not self.replaced and not is_active(self.cfg):
            # switching back would leave the compositor on the edited file
            return False, _("The live preview only works for the configuration Umbriel is running ({path}).").format(
                path=active_config(self.cfg))
        if self._locked is None:
            self._locked = _lock(self.cfg)
            if self._locked is None:
                return False, _("Another live preview is still open.")
        target = preview_path(self.cfg)
        # Umbriel already runs on the file when a shown preview is loaded again
        previous = target.read_text(encoding="utf-8") if self.replaced and target.is_file() else None
        try:
            ok, msg = self._load(target)
        except Exception as exc:  # unwritable config dir, broken effect files
            ok, msg = False, str(exc)
        if not ok:
            if previous is None:
                target.unlink(missing_ok=True)
                self._unlock()
            else:  # keep what it runs on, so stop() and recover() can still switch back
                _write_private(target, previous, self.cfg.main.real_path)
        return ok, msg

    def _unlock(self) -> None:
        if self._locked is not None:
            os.close(self._locked)
            self._locked = None

    def _load(self, target: Path) -> tuple[bool, str]:
        original = self.cfg.main.real_path
        _write_private(target, original.read_text(encoding="utf-8"), original)
        tmp = cfgmod.TomlFile(target)
        if self.palette is not None:
            # include a copy of the effect with `palette` overridden instead of the original
            original = self.effect.effect_toml.resolve()
            for key in (("include", "files"), ("include", "optional", "files")):
                entries = tmp.get(key) or []
                keep = [e for e in entries if _resolve(self.cfg.dir, e) != original]
                if keep != entries:
                    tmp.set(key, keep)
            files = list(tmp.get(("include", "files"), []) or [])
            files.append(str(_palette_copy(self.effect, self.palette)))
            tmp.set(("include", "files"), files)
        elif self.name not in _loaded_presets(self.cfg):
            files = list(tmp.get(("include", "files"), []) or [])
            files.append(str(self.effect.effect_toml))
            tmp.set(("include", "files"), files)
        if self.kind == "animation":
            for path, value in shaders.activation_changes(self.effect):
                if path[0] == "animation":
                    tmp.set(path, value)
        for title, width, height in self.windows:
            idx = tmp.append_table(("window_rule",), {})
            tmp.set(("window_rule", idx, "match", "title"), "^" + re.escape(title) + "$")
            tmp.set(("window_rule", idx, "default_floating"), True)
            tmp.set(("window_rule", idx, "default_floating_size_px"), {"width": width, "height": height})
            tmp.set(("window_rule", idx, "default_position"), {"anchor": "center", "x": 0, "y": 0})
            tmp.set(("window_rule", idx, "default_focused"), True)
        _write_private(target, tmp.as_string(), original)
        ok, msg = umbriel.validate(str(target))
        if not ok:
            return False, msg
        ok, msg = umbriel.config_replace(str(target))
        if not ok:
            return False, msg
        self.replaced = True
        return True, ""

    def apply_to_window(self, window_id: str) -> tuple[bool, str]:
        if self.kind not in ("border", "window") or self.closed:
            return True, ""
        ok, msg = umbriel.msg(f"effect-{self.kind}-set", self.name, "--window", window_id)
        if ok:
            self.applied.append((f"effect-{self.kind}-reset", window_id))
        return ok, msg

    def set_global(self, enabled: bool) -> tuple[bool, str]:
        """Screen/cursor presets: show on the whole output / pointer."""
        if self.kind not in ("screen", "cursor") or self.closed:
            return True, ""
        reset = (f"effect-{self.kind}-reset",)
        if enabled:
            ok, msg = umbriel.msg(f"effect-{self.kind}-set", self.name)
            if ok and reset not in self.applied:
                self.applied.append(reset)
            return ok, msg
        if reset in self.applied:
            self.applied.remove(reset)
        return umbriel.msg(*reset)

    def stop(self) -> tuple[bool, str]:
        """Reset what the preview switched on and go back to the real config.

        If Umbriel cannot switch back, the preview file stays (Umbriel still
        uses it) and ``replaced`` stays set, so a later ``stop()`` or
        ``recover()`` on the next start can try again. Returns (ok, message)."""
        self.closed = True
        for action in self.applied:
            umbriel.msg(*action)
        self.applied.clear()
        try:
            if not self.replaced:
                return True, ""
            ok, msg = umbriel.config_replace(str(_back_to(self.cfg)))
            if not ok:
                return False, msg
            self.replaced = False
            try:
                preview_path(self.cfg).unlink(missing_ok=True)
            except OSError:
                pass  # recover() tries again on the next start
            return True, ""
        finally:
            self._unlock()


def _resolve(base: Path, entry: str) -> Path:
    p = Path(os.path.expanduser(entry))
    return (p if p.is_absolute() else base / p).resolve()


def _palette_copy(effect: shaders.Effect, palette: bool) -> Path:
    """Copy an effect next to the cache with every preset's ``palette`` set."""
    import shutil

    import tomlkit

    dest = paths.cache_home() / "umbrielmod" / "preview-effect"
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    # only the effect's own regular files: a symlink in the catalogue must not
    # copy a file from elsewhere into the preview
    for f in effect.dir.iterdir():
        if f.suffix in (".toml", ".glsl") and f.name != "config.toml" and shaders.safe_file(f, effect.dir):
            shutil.copy2(f, dest / f.name)
    toml = dest / "effect.toml"
    if not toml.is_file():
        raise OSError(f"{effect.rel}: effect.toml is not a regular file")
    doc = tomlkit.parse(toml.read_text(encoding="utf-8"))
    inc = doc.get("include")
    if inc is not None:  # companion includes are relative to the original directory
        for table in (inc, inc.get("optional")):
            if table is not None and "files" in table:
                table["files"] = [str((effect.dir / f).resolve()) for f in table["files"]]
    for preset in doc.get("effects", {}).get("preset", {}).values():
        preset["palette"] = palette
    toml.write_text(doc.as_string(), encoding="utf-8")
    return toml


def find_window(title: str, pid: int | None = None) -> dict | None:
    """Umbriel's record (id, geometry, state) of one of our own windows."""
    pid = pid or os.getpid()
    for w in umbriel.windows():
        if w.get("title") == title and (not w.get("pid") or w.get("pid") == pid):
            return w
    return None


def find_window_id(title: str, pid: int | None = None) -> str | None:
    w = find_window(title, pid)
    return w.get("id") if w else None
