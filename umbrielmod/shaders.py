"""Install and configure effects from the community Umbriel shader collection.

Only settings that Umbriel itself understands are exposed:

* preset keys from ``[effects.preset."name"]`` (which depend on the kind),
* the border ``light`` table,
* selection via ``[effects]`` slots, ``animation.<event>.effect``,
  window rules, output ``screen_effect`` and pools,
* tuning via top-level ``#define`` / ``const`` values in the GLSL source,
  which is how the collection documents per-shader adjustments.
"""

from __future__ import annotations

import math
import os
import re
import select
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import tomlkit

from . import config as cfgmod
from . import paths
from .i18n import N_

REPO_SLUG = "noctalia-dev/community-umbriel-shaders"
REPO_URL = f"https://github.com/{REPO_SLUG}"

KINDS = ("border", "window", "screen", "cursor", "animation")
# display names (translate with i18n._ when shown)
KIND_LABELS = {
    "border": N_("Border"),
    "window": N_("Window"),
    "screen": N_("Screen"),
    "cursor": N_("Cursor"),
    "animation": N_("Animation"),
}
SLOT_KINDS = ("border", "window", "screen", "cursor")

# Umbriel's preset keys per kind (upstream docs/user/effects.md): every kind has
# kind/shader/palette; only borders take padding/speed/animated/overlay/light and
# only cursors take radius.
PRESET_KEYS = {
    "border": ("palette", "padding", "speed", "animated", "overlay"),
    "window": ("palette",),
    "screen": ("palette",),
    "cursor": ("palette", "radius"),
    "animation": ("palette",),
}
LIGHT_KEYS = ("spread", "intensity", "threshold")
LIGHT_DEFAULTS = {"spread": 80, "intensity": 1.0, "threshold": 0.5}
PRESET_DEFAULTS = {"palette": False, "padding": 0, "speed": 1.0, "animated": True, "overlay": "", "radius": 0}

POINTER_HISTORY_TOKENS = ("umbriel_pointer_path", "umbriel_pointer_count")


def cache_repo_dir() -> Path:
    return paths.cache_home() / "umbrielmod" / "community-umbriel-shaders"


def install_root(cfg: cfgmod.Config | None = None) -> Path:
    """Where community effects are installed: in the user's config directory, but
    for a test build next to its copy of the configuration (``cfg``), which has
    its own copy of them; the user's own are not touched while editing it."""
    base = cfg.dir if cfg is not None and cfg.test_build else cfgmod.config_dir()
    return base / "shaders" / "community"


# --------------------------------------------------------------------------- repository


def repo_revision(repo: Path | None = None) -> str:
    repo = repo or cache_repo_dir()
    if not (repo / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%h · %cs"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip()


# git's progress phases as (start, share) of the whole download
_PROGRESS_PHASES = {"Receiving objects": (0.0, 0.85), "Resolving deltas": (0.85, 0.1), "Updating files": (0.95, 0.05)}
_PROGRESS_RE = re.compile(rf"({'|'.join(_PROGRESS_PHASES)}):\s+(\d+)%")
_GIT_STALL_TIMEOUT = 300  # seconds without any output from git


def parse_progress(line: str) -> float | None:
    """Overall fraction (0–1) for one line of ``git --progress`` output."""
    m = _PROGRESS_RE.search(line)
    if not m:
        return None
    start, share = _PROGRESS_PHASES[m.group(1)]
    return start + share * int(m.group(2)) / 100


def _run_git(cmd: list[str], progress: Callable[[float], None] | None) -> tuple[bool, str]:
    """Run git and report its progress. Returns (ok, everything but progress lines)."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")  # the phase names are parsed
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    fd = proc.stdout.fileno()
    pending, messages, last = "", [], -1.0
    try:
        while True:
            if not select.select([fd], [], [], _GIT_STALL_TIMEOUT)[0]:
                raise subprocess.TimeoutExpired(cmd, _GIT_STALL_TIMEOUT)
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            lines = re.split(r"[\r\n]", pending + chunk.decode("utf-8", "replace"))
            pending = lines.pop()  # git updates a line with \r, so it may be incomplete
            for line in lines:
                fraction = parse_progress(line)
                if fraction is None:
                    if line.strip():
                        messages.append(line)
                elif fraction > last:
                    last = fraction
                    if progress:
                        progress(fraction)
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
    return proc.returncode == 0, "\n".join(m for m in [*messages, pending] if m.strip())


def sync_repo(repo: Path | None = None, progress: Callable[[float], None] | None = None) -> tuple[bool, str]:
    """Clone or fast-forward the collection (shallow). Blocking; ``progress``
    is called from the same thread with the overall fraction (0–1)."""
    repo = repo or cache_repo_dir()
    fresh = repo.with_name(repo.name + ".new")
    try:
        if (repo / ".git").exists():
            steps = [
                ["git", "-C", str(repo), "fetch", "--progress", "--depth", "1", "origin"],
                ["git", "-C", str(repo), "reset", "--hard", "FETCH_HEAD"],
            ]
        else:  # clone next to it, so an interrupted clone never looks like the catalogue
            repo.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(fresh, ignore_errors=True)
            steps = [["git", "clone", "--progress", "--depth", "1", REPO_URL, str(fresh)]]
        for cmd in steps:
            ok, output = _run_git(cmd, progress)
            if not ok:
                return False, output
        if fresh.exists():
            shutil.rmtree(repo, ignore_errors=True)
            fresh.rename(repo)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return True, repo_revision(repo)


# --------------------------------------------------------------------------- effects


def _read_toml(path: Path) -> dict:
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8")).unwrap()
    except Exception:
        return {}


def _table(data, key: str) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _presets_of(data: dict) -> dict[str, dict]:
    presets = _table(_table(data, "effects"), "preset")
    return {name: p for name, p in presets.items() if isinstance(p, dict)}


def _includes_of(data: dict) -> list[str]:
    inc = _table(data, "include")
    out = []
    for files in (inc.get("files"), _table(inc, "optional").get("files")):
        if isinstance(files, list):
            out.extend(f for f in files if isinstance(f, str))
    return out


class UnsafeEffect(OSError):
    """A catalogue effect that does more than define effects."""


# All an effect may contain or activate. The rest of a configuration can run
# commands (`keybinds`, `general.autostart`, `scratchpad[].spawn_when_empty`).
EFFECT_TABLES = {"effects", "include"}
ACTIVATION_TABLES = ("effects", "animation")
# What an activation example (config.toml next to an effect) may set, with the
# expected value type: the effect slots, the animation switch and, per event,
# the effect and its timing. Everything else is dropped.
ACTIVATION_SLOTS = {slot: str for slot in SLOT_KINDS}
ACTIVATION_EVENT_KEYS = {"effect": str, "enabled": bool, "duration_ms": int, "curve": str, "style": str}
_EVENT_RE = re.compile(r"[a-z][a-z0-9_]*")


def safe_file(path: Path, base: Path) -> bool:
    """A regular file, not a symlink, whose real path lies inside ``base``.

    Catalogue content is untrusted: a symlinked README or preview image must
    not make UmbrielMod read (and show or copy) a file from elsewhere."""
    try:
        return (not path.is_symlink() and path.is_file()
                and path.resolve().is_relative_to(base.resolve()))
    except (OSError, ValueError):
        return False


def _typed(value, kind: type) -> bool:
    # bool is an int subclass: an int key must not accept true/false
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


def filter_activation(data: dict) -> dict:
    """Only the whitelisted activation keys of ``data`` (see ACTIVATION_SLOTS)."""
    out: dict = {}
    effects = {k: v for k, v in _table(data, "effects").items()
               if k in ACTIVATION_SLOTS and _typed(v, ACTIVATION_SLOTS[k]) and v}
    if effects:
        out["effects"] = effects
    animation: dict = {}
    for key, value in _table(data, "animation").items():
        if key == "enabled":
            if isinstance(value, bool):
                animation[key] = value
        elif isinstance(value, dict) and _EVENT_RE.fullmatch(key):
            event = {k: v for k, v in value.items()
                     if k in ACTIVATION_EVENT_KEYS and _typed(v, ACTIVATION_EVENT_KEYS[k])}
            if event:
                animation[key] = event
    if animation:
        out["animation"] = animation
    return out


_HEADING_RE = re.compile(r"^#\s+(.+)$", re.M)
_LICENSE_RE = re.compile(r"\]\(((?:\.\./)+LICENSES/[^)]+)\)")


@dataclass
class Effect:
    """An effect directory containing ``effect.toml`` (catalog or installed)."""

    root: Path  # collection root (repo or install root)
    rel: Path  # e.g. border/flowering-vine
    presets: dict[str, dict] = field(default_factory=dict)
    includes: list[str] = field(default_factory=list)

    @property
    def dir(self) -> Path:
        return self.root / self.rel

    def _file(self, name: str) -> Path | None:
        """``name`` in the effect directory, if it is a safe regular file."""
        path = self.dir / name
        if self.dir.is_symlink() or not self.dir.resolve().is_relative_to(self.root.resolve()):
            return None
        return path if safe_file(path, self.dir) else None

    @property
    def effect_toml(self) -> Path:
        return self.dir / "effect.toml"

    @property
    def kind(self) -> str:
        for p in self.presets.values():
            if p.get("kind") in KINDS:
                return p["kind"]
        return self.rel.parts[0] if self.rel.parts else ""

    @property
    def name(self) -> str:
        """The main preset name (the one matching the directory if possible)."""
        names = list(self.presets)
        if not names:
            return self.rel.name
        return next((n for n in names if n == self.rel.name), names[0])

    @property
    def shader_paths(self) -> list[Path]:
        out = []
        for p in self.presets.values():
            shader = p.get("shader")
            if isinstance(shader, str) and shader and not shader.startswith("~"):
                path = self._file(shader)
                if path is not None:
                    out.append(path.resolve())
        return out

    @property
    def readme(self) -> str:
        path = self._file("README.md")
        try:
            return path.read_text(encoding="utf-8", errors="replace") if path else ""
        except OSError:
            return ""

    @property
    def title(self) -> str:
        m = _HEADING_RE.search(self.readme)
        return m.group(1).strip() if m else self.rel.name.replace("-", " ").title()

    @property
    def summary(self) -> str:
        """First prose paragraph of the README."""
        text = self.readme
        for para in re.split(r"\n\s*\n", text):
            p = para.strip()
            if not p or p.startswith(("#", "!", "|", "```", "<", "-", "*")):
                continue
            return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", " ".join(p.split()))
        return ""

    @property
    def preview(self) -> Path | None:
        for name in ("preview.png", "preview.gif", "preview.jpg"):
            path = self._file(name)
            if path is not None:
                return path
        return None

    @property
    def animated_preview(self) -> Path | None:
        return self._file("preview.gif")

    def animation_durations(self) -> dict[str, int]:
        """event → duration_ms from the activation example (defaults 250)."""
        out: dict[str, int] = {}
        for event, table in (self.activation.get("animation") or {}).items():
            if isinstance(table, dict) and table.get("effect"):
                duration = table.get("duration_ms", 250)
                out[event] = duration if isinstance(duration, int) else 250
        return out

    @property
    def needs_pointer_history(self) -> bool:
        for sp in self.shader_paths:
            try:
                src = sp.read_text(encoding="utf-8")
            except (OSError, ValueError):
                continue
            if any(tok in src for tok in POINTER_HISTORY_TOKENS):
                return True
        return False

    @property
    def activation(self) -> dict:
        """The activation example (config.toml next to the effect), limited
        to selecting effects (see filter_activation)."""
        path = self._file("config.toml")
        return filter_activation(_read_toml(path)) if path else {}

    @property
    def license_files(self) -> list[Path]:
        out = []
        licenses = self.root.resolve() / "LICENSES"
        for m in _LICENSE_RE.finditer(self.readme):
            p = (self.dir / m.group(1)).resolve()
            if p.is_relative_to(licenses) and safe_file(p, licenses) and p not in out:
                out.append(p)
        return out

    def companions(self) -> list[Path]:
        """Effect directories pulled in by this effect's own ``[include]``."""
        out = []
        for inc in self.includes:
            p = (self.dir / inc).resolve()
            out.append(p.parent if p.name == "effect.toml" else p)
        return out


def unsafe_reason(effect: Effect, _seen: set[Path] | None = None) -> str:
    """Why a catalogue effect must not be loaded ("" when it is fine).

    Umbriel follows includes, so everything an effect pulls in is checked as
    well: an include must be another effect's ``effect.toml`` inside the
    collection, and that effect must be safe in turn."""
    seen = set() if _seen is None else _seen
    root = effect.root.resolve()
    toml = effect.effect_toml.resolve()
    if toml in seen:
        return ""
    seen.add(toml)
    if not toml.is_relative_to(root):
        return "effect.toml is outside the collection"
    if effect.dir.is_symlink() or effect.effect_toml.is_symlink() or not effect.dir.resolve().is_relative_to(root):
        return "effect directory or effect.toml is a symlink"
    try:
        tables = tomlkit.parse(effect.effect_toml.read_text(encoding="utf-8"))
    except Exception as exc:  # Umbriel may still read it (a BOM, say): not checked is not safe
        return f"effect.toml cannot be read: {exc}"
    extra = set(tables) - EFFECT_TABLES
    if extra:
        return f"effect.toml sets {', '.join(sorted(extra))}"
    base = effect.dir.resolve()
    for preset in effect.presets.values():
        shader = preset.get("shader")
        if isinstance(shader, str) and (shader.startswith("~") or not (effect.dir / shader).resolve().is_relative_to(base)):
            return f"shader outside the effect: {shader}"
        if isinstance(shader, str) and (effect.dir / shader).is_symlink():
            return f"shader is a symlink: {shader}"
    for inc in effect.includes:
        target = (effect.dir / inc).resolve()
        if inc.startswith("~") or not target.is_relative_to(root):
            return f"include outside the collection: {inc}"
        if target.name != "effect.toml" or not target.is_file():
            return f"include is not another effect: {inc}"
        reason = unsafe_reason(load_effect(root, target.parent), seen)
        if reason:
            return f"include {inc}: {reason}"
    return ""


def load_effect(root: Path, effect_dir: Path) -> Effect:
    data = _read_toml(effect_dir / "effect.toml")
    return Effect(root=root, rel=effect_dir.relative_to(root), presets=_presets_of(data), includes=_includes_of(data))


def scan(root: Path) -> list[Effect]:
    """All effect directories below ``root`` (sorted by kind, then name)."""
    if not root.exists():
        return []
    effects = []
    for toml in root.glob("*/*/effect.toml"):
        if ".git" in toml.parts:
            continue
        effects.append(load_effect(root, toml.parent))
    order = {k: i for i, k in enumerate(KINDS)}
    return sorted(effects, key=lambda e: (order.get(e.kind, 99), e.rel.name))


def catalog() -> list[Effect]:
    effects = []
    for effect in scan(cache_repo_dir()):
        reason = unsafe_reason(effect)
        if reason:
            print(f"umbrielmod: skipping effect {effect.rel}: {reason}", file=sys.stderr)
        else:
            effects.append(effect)
    return effects


def installed(cfg: cfgmod.Config | None = None) -> list[Effect]:
    return scan(install_root(cfg))


def installed_dir(effect: Effect, cfg: cfgmod.Config | None = None) -> Path:
    return install_root(cfg) / effect.rel


def installed_effect(effect: Effect, cfg: cfgmod.Config | None = None) -> Effect:
    """The installed copy of ``effect``."""
    return load_effect(install_root(cfg), installed_dir(effect, cfg))


def is_installed(effect: Effect, cfg: cfgmod.Config | None = None) -> bool:
    return (installed_dir(effect, cfg) / "effect.toml").exists()


# --------------------------------------------------------------------------- install


def install_files(effect: Effect, cfg: cfgmod.Config | None = None) -> list[Path]:
    """Copy an effect plus its companion overlays into the install root.

    Files already installed and edited locally are kept as ``.local`` copies
    and changed preset settings are taken over, so updating never silently
    discards tuning. Returns the installed dirs.
    """
    # check everything (companions included) before the first file is copied
    reason = unsafe_reason(effect)
    if reason:
        raise UnsafeEffect(f"{effect.rel}: {reason}")
    repo_root = effect.root.resolve()
    plan: list[tuple[Effect, Path]] = []
    pending = [effect.dir.resolve()]
    while pending:
        src = pending.pop()
        try:
            rel = src.relative_to(repo_root)
        except ValueError:
            continue
        dst = install_root(cfg) / rel
        if any(d == dst for _e, d in plan):
            continue
        eff = load_effect(repo_root, src)
        plan.append((eff, dst))
        pending.extend(eff.companions())
    created = [dst for _e, dst in plan if not dst.exists()]
    try:
        return [_copy_effect(eff, dst) for eff, dst in plan]
    except BaseException:
        for dst in created:  # no half-installed effect directories
            shutil.rmtree(dst, ignore_errors=True)
        raise


def _copy_effect(eff: Effect, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for f in eff.dir.iterdir():
        if f.is_file() and not f.is_symlink() and f.suffix in (".toml", ".glsl", ".md") and f.name != "config.toml":
            target = dst / f.name
            orig = dst / (f.name + ".orig")
            merged = None
            if f.suffix == ".glsl" and target.exists():
                if orig.exists() and orig.read_bytes() != target.read_bytes():
                    shutil.copy2(target, dst / (f.name + ".local"))
            elif f.name == "effect.toml" and target.exists():
                # installed by a version that kept no original: compare with the new file
                if (orig if orig.exists() else f).read_bytes() != target.read_bytes():
                    shutil.copy2(target, dst / (f.name + ".local"))
                    merged = _with_own_settings(f, orig, target)
            if merged is None:
                shutil.copy2(f, target)
            else:
                cfgmod.atomic_write(target, merged)
            if f.suffix == ".glsl" or f.name == "effect.toml":
                shutil.copy2(f, orig)
    for lic in eff.license_files:
        shutil.copy2(lic, dst / lic.name)
    return dst


def _with_own_settings(new: Path, orig: Path, installed: Path) -> str | None:
    """The text of ``new`` with the preset settings the user changed in ``installed``
    since ``orig``; None if there are none or nobody can tell."""
    before, mine = _presets_of(_read_toml(orig)), _presets_of(_read_toml(installed))
    out = cfgmod.TomlFile(new)
    if not before or out.error:
        return None
    changed = False
    for name in mine.keys() & before.keys() & _presets_of(_read_toml(new)).keys():
        for key in (*PRESET_DEFAULTS, "light"):
            if mine[name].get(key) == before[name].get(key):
                continue
            path = ("effects", "preset", name, key)
            if key in mine[name]:
                out.set(path, mine[name][key])
            else:
                out.delete(path, prune=False)
            changed = True
    return out.as_string() if changed else None


def remove_files(effect: Effect, cfg: cfgmod.Config | None = None) -> None:
    """Delete an installed effect directory (companions are kept because
    other effects may share them)."""
    d = installed_dir(effect, cfg)
    if d.exists() and install_root(cfg).resolve() in d.resolve().parents:
        real = d.resolve()
        shutil.rmtree(d)
        if cfg is not None:  # unsaved edits of files that are gone must not come back with a new install
            cfg.detached = [f for f in cfg.detached if real not in f.real_path.parents]
        parent = d.parent
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()


# --------------------------------------------------------------------------- config integration


def include_entry(cfg: cfgmod.Config, effect: Effect) -> str:
    """Include path as written in the main config: relative to the config's
    own directory (where Umbriel resolves it, also with ``-c``), else absolute."""
    target = installed_dir(effect, cfg) / "effect.toml"
    for base in (cfg.dir, Path(os.path.realpath(cfg.dir))):
        if target.is_relative_to(base):
            return str(target.relative_to(base))
    return str(target)


def is_included(cfg: cfgmod.Config, effect: Effect) -> bool:
    real = (installed_dir(effect, cfg) / "effect.toml").resolve()
    return any(f.real_path == real for f in cfg.includes())


def add_include(cfg: cfgmod.Config, effect: Effect) -> None:
    if is_included(cfg, effect):
        return
    files = cfg.main.get(("include", "files"))
    files = list(files) if isinstance(files, list) else [files] if isinstance(files, str) else []
    files.append(include_entry(cfg, effect))
    cfg.main.set(("include", "files"), cfgmod.toml_array(files))
    cfg.resolve_includes()


def remove_include(cfg: cfgmod.Config, effect: Effect) -> None:
    real = (installed_dir(effect, cfg) / "effect.toml").resolve()
    for key in (("include", "files"), ("include", "optional", "files")):
        entries = cfg.main.get(key)
        if not isinstance(entries, list):
            continue
        keep = []
        for e in entries:
            if not isinstance(e, str):
                keep.append(e)
                continue
            p = Path(os.path.expanduser(e))
            p = p if p.is_absolute() else cfg.dir / p
            if p.resolve() != real:
                keep.append(e)
        if keep != entries:
            if keep:
                cfg.main.set(key, cfgmod.toml_array(keep))
            else:
                cfg.main.delete(key, prune=True)
    cfg.resolve_includes()


def needed_by(effect: Effect, cfg: cfgmod.Config | None = None) -> list[Effect]:
    """The other installed effects that include this one."""
    own = installed_dir(effect, cfg).resolve()
    return [e for e in installed(cfg) if e.dir.resolve() != own and own in e.companions()]


def _selects(value, names: set[str]) -> bool:
    return isinstance(value, str) and value in names


def references(cfg: cfgmod.Config, names: set[str]) -> list[tuple]:
    """Paths that select one of ``names`` in the files that can be edited (the main file
    and unlocked includes), each once."""
    return list(dict.fromkeys(path for tf in cfg.editable_files() for path in _file_references(tf, names)))


def _file_references(m: cfgmod.TomlFile, names: set[str]) -> list[tuple]:
    out: list[tuple] = []
    effects = _table(m.doc, "effects")  # what is there may have any type
    for slot in SLOT_KINDS:
        if _selects(effects.get(slot), names):
            out.append(("effects", slot))
    for event, table in _table(m.doc, "animation").items():
        if isinstance(table, dict) and _selects(table.get("effect"), names):
            out.append(("animation", event, "effect"))
    rules = m.doc.get("window_rule")
    for i, rule in enumerate(rules if isinstance(rules, list) else []):
        for key in ("border_effect", "window_effect"):
            if isinstance(rule, dict) and _selects(rule.get(key), names):
                out.append(("window_rule", i, key))
    for name, out_cfg in _table(m.doc, "output").items():
        if isinstance(out_cfg, dict) and _selects(out_cfg.get("screen_effect"), names):
            out.append(("output", name, "screen_effect"))
    for pool, pcfg in _table(effects, "pool").items():
        choose = pcfg.get("choose") if isinstance(pcfg, dict) else None
        if isinstance(choose, list) and any(_selects(c, names) for c in choose):
            out.append(("effects", "pool", pool, "choose"))
    return out


def clear_references(cfg: cfgmod.Config, names: set[str]) -> int:
    count = 0
    for tf in cfg.editable_files():
        for path in reversed(_file_references(tf, names)):
            if path[-1] == "choose":
                tf.set(path, [c for c in tf.get(path) if not _selects(c, names)])
            else:
                tf.delete(path, prune=True)
            count += 1
    return count


def _flatten(data: dict, prefix: tuple = ()) -> list[tuple[tuple, object]]:
    out = []
    for k, v in data.items():
        if isinstance(v, dict):
            out.extend(_flatten(v, prefix + (k,)))
        else:
            out.append((prefix + (k,), v))
    return out


def activation_changes(effect: Effect) -> list[tuple[tuple, object]]:
    return _flatten(effect.activation)


def apply_activation(cfg: cfgmod.Config, effect: Effect) -> list[tuple]:
    changes = activation_changes(effect)
    for path, value in changes:
        cfg.write_file(path).set(path, value)
    return [p for p, _ in changes]


def preset_names(cfg: cfgmod.Config) -> dict[str, str]:
    """All preset names known to the configuration → kind."""
    out: dict[str, str] = {}
    for f in cfg.files:
        presets = f.get(("effects", "preset"))
        for name, p in (presets if isinstance(presets, dict) else {}).items():
            out[name] = p.get("kind", "") if isinstance(p, dict) else ""
    return out


def pool_names(cfg: cfgmod.Config) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in cfg.files:
        pools = f.get(("effects", "pool"))
        for name, p in (pools if isinstance(pools, dict) else {}).items():
            out[name] = p.get("kind", "") if isinstance(p, dict) else ""
    return out


PALETTE_KEYS = ("accent_primary", "accent_secondary", "warning", "error")


def palette_colors(cfg: cfgmod.Config, schema) -> list[tuple[str, str]]:
    """The four colours Umbriel passes to palette presets, in shader order
    (``umbriel_palette_at`` wraps through them)."""
    out = []
    for key in PALETTE_KEYS:
        value = cfg.effective(("colors", key))
        if value is None:
            opt = schema.options.get(f"colors.{key}")
            value = opt.default if opt is not None else "#000000ff"
        out.append((key, value))
    return out


def suggestions_for(cfg: cfgmod.Config, kind: str | None, *, pools: bool = True, off: bool = False) -> list[str]:
    names = [n for n, k in preset_names(cfg).items() if kind is None or k == kind]
    if pools:
        names += [n for n, k in pool_names(cfg).items() if kind is None or k == kind]
    if off:
        names.append("off")
    return sorted(set(names), key=str.lower)


def kind_for_option(schema_path: str) -> tuple[str | None, bool, bool]:
    """Which preset kind an option of format ``effect`` selects.

    Returns (kind, pools allowed, "off" allowed).
    """
    if schema_path.startswith("animation."):
        return "animation", False, False
    if schema_path.endswith(".overlay"):
        return "window", False, False
    if schema_path.endswith("border_effect"):
        return "border", True, True
    if schema_path.endswith("window_effect"):
        return "window", True, True
    if schema_path.endswith("screen_effect"):
        return "screen", True, True
    if schema_path.startswith("effects.pool"):
        return None, False, False
    for slot in SLOT_KINDS:
        if schema_path == f"effects.{slot}":
            return slot, True, False
    return None, True, False


# --------------------------------------------------------------------------- GLSL constants


@dataclass
class ShaderConst:
    name: str
    kind: str  # "define" or "const"
    type: str  # float, int, bool, vec2, vec3, vec4
    values: list
    line: int
    start: int  # value span within the line
    end: int
    comment: str = ""

    @property
    def is_color(self) -> bool:
        return self.type in ("vec3", "vec4") and bool(re.search(r"col|tint|hue|rgb", self.name, re.I)) \
            and all(0.0 <= v <= 1.0 for v in self.values)


_NUM = r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?"
_DEFINE_RE = re.compile(rf"^#define\s+(\w+)\s+(?P<v>{_NUM})\s*(?://\s*(?P<c>.*))?$")
_CONST_RE = re.compile(
    r"^const\s+(?P<t>float|int|bool|vec2|vec3|vec4)\s+(?P<n>\w+)\s*=\s*(?P<v>[^;]+?)\s*;\s*(?://\s*(?P<c>.*))?$"
)
_VEC_RE = re.compile(rf"^vec([234])\(\s*({_NUM}(?:\s*,\s*{_NUM})*)\s*\)$")


def parse_constants(src: str) -> list[ShaderConst]:
    """Top-level numeric ``#define`` and ``const`` declarations."""
    out: list[ShaderConst] = []
    in_block = False
    for i, line in enumerate(src.splitlines()):
        stripped = line
        if in_block:
            if "*/" in line:
                in_block = False
            continue
        if line.lstrip().startswith("/*") and "*/" not in line:
            in_block = True
            continue
        if line[:1].isspace():
            continue  # locals inside functions
        if m := _DEFINE_RE.match(stripped):
            raw = m.group("v")
            typ = "float" if re.search(r"[.eE]", raw) else "int"
            val = float(raw) if typ == "float" else int(raw)
            out.append(ShaderConst(m.group(1), "define", typ, [val], i, m.start("v"), m.end("v"), (m.group("c") or "").strip()))
            continue
        if m := _CONST_RE.match(stripped):
            typ, raw = m.group("t"), m.group("v").strip()
            values: list | None = None
            if typ == "bool" and raw in ("true", "false"):
                values = [raw == "true"]
            elif typ in ("float", "int") and re.fullmatch(_NUM, raw):
                values = [float(raw) if typ == "float" else int(float(raw))]
            elif typ.startswith("vec") and (vm := _VEC_RE.match(raw)):
                n = int(typ[-1])
                comps = [float(x) for x in re.split(r"\s*,\s*", vm.group(2).strip())]
                if len(comps) == 1:
                    comps *= n
                if len(comps) == n:
                    values = comps
            if values is not None:
                out.append(ShaderConst(m.group("n"), "const", typ, values, i, m.start("v"), m.end("v"), (m.group("c") or "").strip()))
    return out


def format_float(v: float) -> str:
    s = f"{v:.6g}"
    if not re.search(r"[.eEn]", s):  # nan/inf contain n
        s += ".0"
    return s


def format_value(const: ShaderConst, values: list) -> str:
    if const.type == "bool":
        return "true" if values[0] else "false"
    if const.type == "int":
        return str(int(values[0]))
    if const.type == "float":
        return format_float(float(values[0]))
    return f"{const.type}({', '.join(format_float(float(v)) for v in values)})"


def set_constant(src: str, const: ShaderConst, values: list) -> str:
    """Replace a constant's value; non-finite numbers (no GLSL literal) leave ``src`` unchanged."""
    if const.type != "bool" and not all(math.isfinite(float(v)) for v in values):
        return src
    lines = src.splitlines(keepends=True)
    line = lines[const.line]
    lines[const.line] = line[: const.start] + format_value(const, values) + line[const.end:]
    return "".join(lines)


def sync_ring_padding(src: str, padding: int) -> str:
    """Keep ``#define ring_padding`` equal to the preset's ``padding``
    (the collection requires both to match)."""
    for c in parse_constants(src):
        if c.name == "ring_padding" and c.kind == "define":
            return set_constant(src, c, [float(padding)])
    return src
