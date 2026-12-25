"""Profiles: named states of the configuration to switch between, import and export. No GTK.

A profile holds the main file and the included files that can be edited in
UmbrielMod (``Config.editable_files``) as long as they lie in the config
directory: never a file in the Nix store, a read-only one or one another tool
manages (those are not editable). Shaders, scripts and included files outside
the config directory are not part of it (``snapshot`` names what it left out).

On disk a profile is a directory ``$XDG_DATA_HOME/umbrielmod/profiles/<slug>/``
with ``profile.toml`` (name, date, the files with their SHA-256) and the files
below ``files/``; the exported ``.tar.gz`` has the same layout. Imports are
checked hard before anything is stored (``read_source``): only regular files,
no links, no absolute or ``..`` paths, limited size, valid TOML, matching
checksums. Loading a profile (``apply``) works like saving: validation on a
scratch copy, a backup of every file it writes, atomic writes, and an
automatic profile of the state before it (the way back). It writes only the
main file and files edited in UmbrielMod, or creates files in the config
directory (then unlocked); locked files and files the profile does not know
are left alone.
"""

from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import io
import os
import re
import shutil
import stat
import tarfile
import tempfile
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import tomlkit

from . import __version__, paths
from .config import (
    Config,
    SaveResult,
    _below,
    _bytes_of,
    _writable,
    atomic_write,
    backup_stamp,
    read_text,
    remove_with_backup,
    write_with_backup,
)
from .i18n import _

FORMAT = 1
MANIFEST = "profile.toml"
FILES = "files"
EXTENSION = ".umbrielmod-profile.tar.gz"
MAX_NAME = 64
MAX_FILES = 64  # files of one profile
MAX_MEMBERS = 256  # entries of an archive or directory (files and directories)
MAX_DEPTH = 8  # directory levels below files/
MAX_FILE_BYTES = 1 << 20  # 1 MiB per file
MAX_TOTAL_BYTES = 8 << 20  # 8 MiB unpacked
MAX_ARCHIVE_BYTES = 8 << 20  # 8 MiB packed
AUTO_KEEP = 5  # automatic profiles kept (made before each switch)


def profiles_dir() -> Path:
    return paths.data_home() / "umbrielmod" / "profiles"


class ProfileError(ValueError):
    """A profile that cannot be read, stored or loaded; the message is for people."""


class ProfileExists(ProfileError):
    def __init__(self, existing: Profile):
        super().__init__(_("A profile named “{name}” already exists.").format(name=existing.name))
        self.existing = existing


@dataclass
class ProfileFile:
    path: str  # relative to the config directory, "/"-separated
    text: str
    main: bool = False

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass
class Profile:
    name: str
    files: list[ProfileFile]
    description: str = ""
    created: str = ""  # ISO 8601, local time
    version: str = ""  # UmbrielMod version that made it
    automatic: bool = False  # made before a switch
    imported: bool = False  # came from an import: it may start programs nobody here has looked at
    slug: str = ""  # its directory name once stored

    @property
    def dir(self) -> Path:
        return profiles_dir() / self.slug

    @property
    def main(self) -> ProfileFile:
        return next(f for f in self.files if f.main)

    def created_at(self) -> _dt.datetime | None:
        try:
            return _dt.datetime.fromisoformat(self.created)
        except ValueError:
            return None


# --------------------------------------------------------------------------- names

def check_name(name: str) -> str:
    """The name, stripped; ProfileError when it cannot be one."""
    name = name.strip()
    if not name:
        raise ProfileError(_("The name is empty."))
    if len(name) > MAX_NAME:
        raise ProfileError(_("The name is longer than {n} characters.").format(n=MAX_NAME))
    if any(unicodedata.category(c).startswith("C") for c in name):
        raise ProfileError(_("The name contains control characters."))
    return name


def slugify(name: str) -> str:
    """A directory name for ``name``: lower-case ASCII letters, digits and dashes."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40].strip("-")
    return slug or "profile"


def _unique_slug(base: str) -> str:
    slug, n = base, 1
    while (profiles_dir() / slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


def _check_path(rel: str) -> str:
    """A file path of a profile: relative, "/"-separated, no ``..``, ending in .toml."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel:
        raise ProfileError(_("Invalid file path in the profile: {path}").format(path=rel))
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in ("", ".", "..") for part in rel.split("/")) or len(p.parts) > MAX_DEPTH:
        raise ProfileError(_("Invalid file path in the profile: {path}").format(path=rel))
    if p.suffix != ".toml":
        raise ProfileError(_("Only TOML files can be part of a profile: {path}").format(path=rel))
    return rel


# --------------------------------------------------------------------------- reading

# what tomllib raises for a text it cannot read: TOMLDecodeError is a ValueError, as is
# UnicodeDecodeError and what an integer with thousands of digits gives; RecursionError
# comes from arrays nested very deeply
_UNREADABLE = (ValueError, RecursionError)


def _manifest(text: str, files: dict[str, bytes], *, verify: bool) -> Profile:
    """The profile described by ``text`` (profile.toml) with ``files`` ({path below files/: content})."""
    try:
        data = tomllib.loads(text)
    except _UNREADABLE as exc:
        raise ProfileError(_("{file} is not valid TOML: {error}").format(file=MANIFEST, error=exc)) from exc
    fmt = data.get("format")
    if not isinstance(fmt, int) or isinstance(fmt, bool):
        raise ProfileError(_("{file} has no format version.").format(file=MANIFEST))
    if fmt > FORMAT:
        raise ProfileError(_("The profile was made by a newer UmbrielMod (format {n}); update UmbrielMod "
                             "to use it.").format(n=fmt))
    name = check_name(str(data.get("name", "")))
    entries = data.get("files")
    if not isinstance(entries, list) or not entries:
        raise ProfileError(_("The profile lists no files."))
    if len(entries) > MAX_FILES:
        raise ProfileError(_("The profile has more than {n} files.").format(n=MAX_FILES))
    out: list[ProfileFile] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ProfileError(_("{file} is not valid.").format(file=MANIFEST))
        rel = _check_path(entry.get("path"))
        if rel.casefold() in seen:
            raise ProfileError(_("The profile lists {path} twice.").format(path=rel))
        seen.add(rel.casefold())
        if rel not in files:
            raise ProfileError(_("The profile lacks the file {path}.").format(path=rel))
        content = files[rel]
        if verify and entry.get("sha256") != hashlib.sha256(content).hexdigest():
            raise ProfileError(_("The checksum of {path} does not match: the profile is damaged.").format(path=rel))
        try:
            text_ = content.decode("utf-8").replace("\r\n", "\n")  # as read_text; compared with files
            tomllib.loads(text_)
        except _UNREADABLE as exc:
            raise ProfileError(_("{file} is not valid TOML: {error}").format(file=rel, error=exc)) from exc
        out.append(ProfileFile(rel, text_, entry.get("main") is True))
    extra = sorted(set(files) - {f.path for f in out})
    if extra:
        raise ProfileError(_("The profile contains files it does not list: {files}").format(files=", ".join(extra)))
    if sum(f.main for f in out) != 1:
        raise ProfileError(_("The profile must have exactly one main file."))
    return Profile(name, out, description=str(data.get("description", ""))[:1000],
                   created=str(data.get("created", "")), version=str(data.get("umbrielmod", "")),
                   automatic=data.get("automatic") is True, imported=data.get("imported") is True)


class _Budget:
    """Counts what is read from an untrusted source against the limits."""

    def __init__(self) -> None:
        self.members = self.total = 0

    def member(self) -> None:
        self.members += 1
        if self.members > MAX_MEMBERS:
            raise ProfileError(_("The profile has too many entries."))

    def file(self, rel: str, size: int) -> None:
        if size > MAX_FILE_BYTES:
            raise ProfileError(_("{path} is larger than {size} MiB.").format(path=rel, size=MAX_FILE_BYTES >> 20))
        self.total += size
        if self.total > MAX_TOTAL_BYTES:
            raise ProfileError(_("The profile is larger than {size} MiB.").format(size=MAX_TOTAL_BYTES >> 20))


def _member_name(name: str) -> str:
    """An entry's path in an archive or directory, normalised; ProfileError when it may leave it."""
    while name.startswith("./"):
        name = name[2:]
    name = name.rstrip("/")
    if (not name or name.startswith("/") or "\\" in name or "\0" in name
            or any(part in ("", ".", "..") for part in name.split("/"))):
        raise ProfileError(_("The profile contains an unsafe path: {path}").format(path=name or "/"))
    return name


def _sort(names: dict[str, bytes]) -> tuple[str | None, dict[str, bytes]]:
    """(profile.toml, {path below files/: content}) of everything read; ProfileError for anything else."""
    manifest = names.pop(MANIFEST, None)
    files = {}
    for name, content in names.items():
        if not name.startswith(FILES + "/"):
            raise ProfileError(_("The profile contains an unexpected file: {path}").format(path=name))
        files[name[len(FILES) + 1:]] = content
    if manifest is None:
        raise ProfileError(_("{file} is missing: this is not an UmbrielMod profile.").format(file=MANIFEST))
    try:
        return manifest.decode("utf-8"), files
    except UnicodeDecodeError as exc:
        raise ProfileError(_("{file} is not valid UTF-8.").format(file=MANIFEST)) from exc


def _read_dir(root: Path) -> dict[str, bytes]:
    """Every file below ``root`` ({relative path: content}); no links, nothing but files and directories."""
    budget = _Budget()
    out: dict[str, bytes] = {}

    def walk(directory: Path, rel: str, depth: int) -> None:
        if depth > MAX_DEPTH + 1:
            raise ProfileError(_("The profile is nested too deeply."))
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            raise ProfileError(str(exc)) from exc
        for entry in entries:
            budget.member()
            name = f"{rel}/{entry.name}" if rel else entry.name
            _member_name(name)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ProfileError(str(exc)) from exc
            if stat.S_ISDIR(st.st_mode):
                walk(Path(entry.path), name, depth + 1)
            elif stat.S_ISREG(st.st_mode):
                if st.st_size > MAX_FILE_BYTES:
                    budget.file(name, st.st_size)  # raises before anything is read
                try:
                    with open(entry.path, "rb") as fh:  # what counts is what is read: the size may change
                        data = fh.read(MAX_FILE_BYTES + 1)
                except OSError as exc:
                    raise ProfileError(str(exc)) from exc
                budget.file(name, len(data))
                out[name] = data
            else:
                raise ProfileError(_("The profile contains a link or special file: {path}").format(path=name))

    if root.is_symlink() or not root.is_dir():
        raise ProfileError(_("{path} is not a directory.").format(path=root))
    walk(root, "", 0)
    return out


class _Capped:
    """Reads at most ``limit`` bytes from ``fh``, then refuses: what an archive
    unpacks to is counted as it is read, headers included (tarfile keeps a
    long-name or pax header in memory before it returns the entry)."""

    def __init__(self, fh, limit: int):
        self.fh, self.left = fh, limit

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.left + 1
        data = self.fh.read(min(n, self.left + 1))
        self.left -= len(data)
        if self.left < 0:
            raise ProfileError(_("The profile is larger than {size} MiB.").format(size=MAX_TOTAL_BYTES >> 20))
        return data


def _read_tar(path: Path) -> dict[str, bytes]:
    """Every file of the archive ({path: content}), checked entry by entry
    before it is read; nothing is extracted. Plain or gzip-compressed tar,
    read as a stream through _Capped."""
    try:
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ProfileError(_("The file is larger than {size} MiB.").format(size=MAX_ARCHIVE_BYTES >> 20))
    except OSError as exc:
        raise ProfileError(str(exc)) from exc
    budget = _Budget()
    out: dict[str, bytes] = {}
    # the files, plus a header and padding per entry
    limit = MAX_TOTAL_BYTES + MAX_MEMBERS * 3 * tarfile.BLOCKSIZE + tarfile.RECORDSIZE
    try:
        with open(path, "rb") as raw:
            gz = raw.read(2) == b"\x1f\x8b"
            raw.seek(0)
            source = gzip.GzipFile(fileobj=raw, mode="rb") if gz else raw
            with tarfile.open(fileobj=_Capped(source, limit), mode="r|") as tar:
                while (member := tar.next()) is not None:
                    budget.member()
                    name = _member_name(member.name)
                    if member.isdir():
                        continue
                    if not member.isfile():  # links, devices, fifos
                        raise ProfileError(_("The profile contains a link or special file: {path}").format(path=name))
                    if name in out:
                        raise ProfileError(_("The profile contains {path} twice.").format(path=name))
                    budget.file(name, member.size)
                    fh = tar.extractfile(member)
                    data = fh.read(MAX_FILE_BYTES + 1) if fh is not None else b""
                    if len(data) != member.size:
                        raise ProfileError(_("The archive is damaged."))
                    out[name] = data
    except ProfileError:
        raise
    except (tarfile.TarError, EOFError, OSError, ValueError, gzip.BadGzipFile) as exc:
        raise ProfileError(_("Not a valid profile archive: {error}").format(error=exc)) from exc
    return out


def read_source(path: Path) -> Profile:
    """The profile in ``path`` (an exported archive or a profile directory), fully checked, not stored."""
    path = Path(path)
    names = _read_dir(path) if path.is_dir() and not path.is_symlink() else _read_tar(path)
    manifest, files = _sort(names)
    profile = _manifest(manifest, files, verify=True)
    profile.automatic = False
    return profile


def load(slug: str) -> Profile:
    """A stored profile (checked like an import, except checksums: it may have been edited by hand)."""
    if "/" in slug or slug in ("", ".", ".."):
        raise ProfileError(_("No such profile."))
    manifest, files = _sort(_read_dir(profiles_dir() / slug))
    profile = _manifest(manifest, files, verify=False)
    profile.slug = slug
    return profile


def list_profiles() -> tuple[list[Profile], list[tuple[str, str]]]:
    """(profiles, newest first; [(directory, error)] for directories that are no profile)."""
    out, broken = [], []
    root = profiles_dir()
    if not root.is_dir():
        return out, broken
    for entry in sorted(os.scandir(root), key=lambda e: e.name):
        if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False):
            continue
        try:
            out.append(load(entry.name))
        except ProfileError as exc:
            broken.append((entry.name, str(exc)))
    out.sort(key=lambda p: p.created, reverse=True)
    return out, broken


def find(name: str) -> Profile | None:
    key = name.strip().casefold()
    return next((p for p in list_profiles()[0] if p.name.casefold() == key), None)


# --------------------------------------------------------------------------- writing

def _manifest_text(profile: Profile, *, export: bool = False) -> str:
    doc = tomlkit.document()
    doc["format"] = FORMAT
    doc["name"] = profile.name
    if profile.description:
        doc["description"] = profile.description
    doc["created"] = profile.created
    doc["umbrielmod"] = profile.version
    if not export:  # where it came from is about this computer, not part of the profile
        if profile.automatic:
            doc["automatic"] = True
        if profile.imported:
            doc["imported"] = True
    files = tomlkit.aot()
    for f in profile.files:
        t = tomlkit.table()
        t["path"] = f.path
        if f.main:
            t["main"] = True
        t["sha256"] = f.sha256
        files.append(t)
    doc["files"] = files
    return doc.as_string()


def _write_dir(profile: Profile, target: Path) -> None:
    target.mkdir(parents=True, mode=0o700)
    (target / MANIFEST).write_text(_manifest_text(profile), encoding="utf-8")
    for f in profile.files:
        dest = target / FILES / f.path
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        dest.write_text(f.text, encoding="utf-8")


def store(profile: Profile, *, overwrite: bool = False) -> Profile:
    """Store ``profile`` under its name (a new directory; with ``overwrite`` the
    profile of the same name is replaced). Written to a temporary directory
    first and renamed into place, so a profile is never half there."""
    profile.name = check_name(profile.name)
    existing = find(profile.name)
    if existing is not None and not overwrite:
        raise ProfileExists(existing)
    root = profiles_dir()
    root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".new-", dir=root))
    try:
        shutil.rmtree(tmp)
        _write_dir(profile, tmp)
        _manifest(*_sort(_read_dir(tmp)), verify=False)  # never keep (or replace one with) what cannot be loaded
        if existing is not None:
            profile.slug = existing.slug
            old = Path(tempfile.mkdtemp(prefix=".old-", dir=root))
            os.replace(existing.dir, old / "p")
            os.replace(tmp, profile.dir)
            shutil.rmtree(old, ignore_errors=True)
        else:
            base = slugify(profile.name) if not profile.automatic else "auto-" + slugify(profile.created)
            profile.slug = _unique_slug(base)
            os.replace(tmp, profile.dir)
    except ProfileError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ProfileError(str(exc)) from exc
    return profile


def delete(profile: Profile) -> None:
    if profile.slug and profile.dir.is_dir() and not profile.dir.is_symlink():
        shutil.rmtree(profile.dir)


def rename(profile: Profile, name: str) -> Profile:
    name = check_name(name)
    other = find(name)
    if other is not None and other.slug != profile.slug:
        raise ProfileExists(other)
    profile.name = name
    try:
        atomic_write(profile.dir / MANIFEST, _manifest_text(profile))
    except OSError as exc:
        raise ProfileError(str(exc)) from exc
    return profile


def export(profile: Profile, dest: Path) -> Path:
    """Write ``profile`` as a ``.tar.gz`` to ``dest`` (replaced atomically)."""
    dest = Path(dest)
    entries = [(MANIFEST, _manifest_text(profile, export=True).encode("utf-8"))]
    entries += [(f"{FILES}/{f.path}", f.text.encode("utf-8")) for f in profile.files]
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".umbrielmod", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
            for name, data in entries:
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(data), 0o644, 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                tar.addfile(info, io.BytesIO(data))
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return dest


def import_source(path: Path, *, name: str | None = None, overwrite: bool = False) -> Profile:
    """Check the profile in ``path`` and store it (under ``name`` when given), marked as imported."""
    profile = read_source(path)
    if name is not None:
        profile.name = check_name(name)
    profile.imported = True
    return store(profile, overwrite=overwrite)


# --------------------------------------------------------------------------- configuration

def snapshot(cfg: Config) -> tuple[list[ProfileFile], list[Path]]:
    """The files of the configuration as saved on disk that a profile holds,
    and the editable files it leaves out (outside the config directory).
    Unsaved edits are not part of it. Without a configuration of one's own the
    main file holds the default Umbriel would use."""
    files: list[ProfileFile] = []
    skipped: list[Path] = []
    for tf in cfg.editable_files():
        main = tf is cfg.main
        rel = _below(tf.abs_path, cfg.dir)
        if rel is None:
            skipped.append(tf.abs_path)
            continue
        if main and not tf.exists:
            text = tf.text  # the packaged default (seed) or empty
        else:
            try:
                text = read_text(tf.real_path)
            except FileNotFoundError:
                continue  # an unlocked optional include that does not exist
            except (OSError, ValueError) as exc:
                raise ProfileError(_("{path} cannot be read: {error}").format(path=tf.abs_path, error=exc)) from exc
        files.append(ProfileFile(rel.as_posix(), text, main))
    files.sort(key=lambda f: (not f.main, f.path))
    return files, skipped


def _loadable(f: ProfileFile) -> bool:
    """Whether a profile with this file can be loaded again."""
    try:
        _check_path(f.path)
        tomllib.loads(f.text)
    except (ProfileError, *_UNREADABLE):
        return False
    return len(f.text.encode("utf-8")) <= MAX_FILE_BYTES


def _now() -> str:
    return _dt.datetime.now().replace(microsecond=0).isoformat()


def save_current(cfg: Config, name: str, *, description: str = "", overwrite: bool = False,
                 automatic: bool = False, keep: str = "") -> Profile:
    """Store the configuration as saved on disk as the profile ``name``.
    ``automatic``: made before a switch, pruned to the last AUTO_KEEP, never
    the one with the slug ``keep`` (the profile being loaded)."""
    files, _skipped = snapshot(cfg)
    if automatic:  # the way back holds what it can; loading a profile backs up every file it writes anyway
        files = [f for f in files if f.main or _loadable(f)]
    profile = Profile(name.strip() if automatic else check_name(name), files, description=description,
                      created=_now(), version=__version__, automatic=automatic)
    if automatic:  # never asks; the name has the time, one of the same second is replaced
        when = _dt.datetime.now()
        profile.created = when.isoformat()
        stamp = f" ({when:%Y-%m-%d %H:%M:%S})"
        profile.name = check_name(profile.name[:MAX_NAME - len(stamp)].rstrip() + stamp)
        stored = store(profile, overwrite=True)
        prune_automatic(protect=keep)
        return stored
    return store(profile, overwrite=overwrite)


def prune_automatic(keep: int = AUTO_KEEP, *, protect: str = "") -> None:
    autos = [p for p in list_profiles()[0] if p.automatic and p.slug != protect]  # newest first
    for p in autos[keep:]:
        delete(p)


@dataclass
class Write:
    """One file loading a profile writes."""

    dest: Path  # where it goes (as the configuration names it)
    real: Path  # the file written (a link's target)
    old: str | None  # its content now; None when it does not exist yet
    new: str
    label: str  # relative to the config directory
    main: bool = False


@dataclass
class Plan:
    profile: Profile
    writes: list[Write] = field(default_factory=list)  # only files whose content changes, main file last

    @property
    def empty(self) -> bool:
        return not self.writes

    def overrides(self) -> dict[Path, str]:
        return {w.real: w.new for w in self.writes}


def _target(cfg: Config, f: ProfileFile) -> Path:
    """Where loading writes ``f``: the configuration's main file for the profile's
    main file; else a file edited in UmbrielMod (unlocked, which may be a link
    to a file elsewhere) at that path in the config directory, or a new file
    there that does not leave it. Never a locked or unknown file (another
    program's ``noctalia.toml``, say): ProfileError."""
    if f.main:
        return cfg.main.abs_path
    dest = Path(os.path.normpath(cfg.dir / _check_path(f.path)))
    loaded = next((tf for tf in cfg.files if tf.abs_path == dest), None)
    if loaded is cfg.main:
        raise ProfileError(_("{path} is the main file of the configuration.").format(path=f.path))
    if loaded is not None and (loaded.exists or cfg.editable(loaded)):  # a missing optional include is a new file
        if not cfg.editable(loaded):
            raise ProfileError(_("{path} is not edited in UmbrielMod: turn on editing for it in "
                                 "Menu → Configuration files first.").format(path=f.path))
        return dest
    if str(dest) in cfg.unlocked:  # edited here before: the present configuration just does not include it
        return dest
    if os.path.lexists(dest):
        raise ProfileError(_("{path} exists but is not part of the configuration UmbrielMod edits.").format(
            path=f.path))
    if not Path(os.path.realpath(dest)).is_relative_to(Path(os.path.realpath(cfg.dir))):
        raise ProfileError(_("{path} would be written outside the configuration directory.").format(path=f.path))
    return dest


def plan(cfg: Config, profile: Profile) -> Plan:
    """What loading ``profile`` writes, against the files on disk now (see ``_target``)."""
    out = Plan(profile)
    main_writes = []
    for f in profile.files:
        dest = _target(cfg, f)
        real = Path(os.path.realpath(dest))
        if real.is_dir():
            raise ProfileError(_("{path} is a directory.").format(path=dest))
        try:
            old = read_text(real)
        except FileNotFoundError:
            old = None
        except (OSError, ValueError) as exc:
            raise ProfileError(_("{path} cannot be read: {error}").format(path=dest, error=exc)) from exc
        if old == f.text:
            continue
        rel = _below(dest, cfg.dir)
        w = Write(dest, real, old, f.text, rel.as_posix() if rel is not None else str(dest), f.main)
        (main_writes if f.main else out.writes).append(w)
    out.writes.sort(key=lambda w: w.label)
    out.writes += main_writes  # includes before the file that includes them
    return out


def blocker(cfg: Config) -> str | None:
    """Why no profile can be loaded at all, None when one can (perhaps after making an own copy)."""
    if _writable(cfg.main.real_path) or cfg.can_make_own_copy(cfg.main):
        return None
    if str(cfg.main.real_path).startswith("/nix/store/"):
        return _("The configuration is managed by Nix and cannot be written: change it in your Nix "
                 "configuration. Profiles can still be saved, exported and imported.")
    return _("The configuration cannot be written (read-only). Profiles can still be saved, exported "
             "and imported.")


def apply(cfg: Config, the_plan: Plan, *, accept_warnings: bool = False) -> SaveResult:
    """Load a profile: write the files of ``the_plan`` (from ``plan``).

    Refuses (``reason`` as for Config.save) with unsaved edits ("dirty"),
    when a file changed since the plan was made ("conflict"), when Umbriel
    reports errors ("invalid") or only warnings ("warnings", unless
    ``accept_warnings``) and when files cannot be written ("blocked";
    ``own_copy`` lists the main file when it is a link that can become a file
    of its own). Before writing, the state on disk is stored as an automatic
    profile and every file is backed up; a failure while writing puts back
    what was written, except files another program has changed since. The
    configuration is reloaded afterwards (undo starts afresh)."""
    if cfg.dirty:
        return SaveResult(False, _("The configuration has unsaved changes."), "dirty")
    if the_plan.empty:
        return SaveResult(True, _("The profile matches the configuration."))
    changed = []
    for w in the_plan.writes:
        try:
            now = read_text(w.real)
        except FileNotFoundError:
            now = None
        except OSError:
            now = w.old  # unreadable: writing reports it
        except ValueError:
            now = False  # no longer UTF-8: another content in any case
        if now != w.old:
            changed.append(w.dest)
    if changed:
        return SaveResult(False, _("Changed since the changes were shown:\n{files}").format(
            files="\n".join(map(str, changed))), "conflict")
    validation = cfg.check(the_plan.overrides())
    message = validation.message(str(cfg.dir))
    if not validation.ok:
        return SaveResult(False, message, "invalid", validation)
    if validation.warnings and not accept_warnings:
        return SaveResult(False, message, "warnings", validation)
    blocked = [w.real for w in the_plan.writes if not _writable(w.real)]
    if blocked:
        own = [cfg.main] if cfg.main.real_path in blocked and cfg.can_make_own_copy(cfg.main) else []
        return SaveResult(False, _("These files cannot be written (read-only or managed by another tool?):\n{files}")
                          .format(files="\n".join(map(str, blocked))), "blocked", validation,
                          blocked=blocked, own_copy=own)
    try:
        if cfg.main.error is None:  # a broken main file makes no profile; it is backed up below
            save_current(cfg, _("Before switching to {name}").format(name=the_plan.profile.name), automatic=True,
                         keep=the_plan.profile.slug)
    except ProfileError as exc:
        return SaveResult(False, _("The current state could not be kept as a profile: {error}").format(error=exc),
                          "error", validation)
    stamp = backup_stamp()
    done: list[tuple[Write, bytes]] = []
    try:
        for w in the_plan.writes:
            done.append((w, write_with_backup(w.real, w.new, stamp)))
    except OSError as exc:
        message, theirs = str(exc), []
        for w, ours in reversed(done):  # put back what was written
            if _bytes_of(w.real) != ours:
                theirs.append(str(w.dest))
                continue
            try:
                if w.old is None:
                    remove_with_backup(w.real, ours, stamp)
                else:
                    write_with_backup(w.real, w.old, stamp, ours)
            except OSError as failed:
                message += f"\n{failed}"
        if theirs:
            message += "\n\n" + _("Changed by another program meanwhile and left as they are:\n{files}").format(
                files="\n".join(theirs))
        cfg.reload()
        return SaveResult(False, message, "error", validation)
    cfg.reload()
    for w in the_plan.writes:  # a file the profile created is edited here, so the next profile keeps it
        tf = cfg.file_for(w.real) if w.old is None else None
        if tf is not None and tf is not cfg.main and not cfg.is_unlocked(tf):
            cfg.set_unlocked(tf, True)
    return SaveResult(True, message, validation=validation)
