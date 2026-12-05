"""Thin wrappers around the `umbriel` command line interface."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import time
from dataclasses import dataclass, field

BINARY = "umbriel"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class UmbrielError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which(BINARY) is not None


def _run(*args: str, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [BINARY, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UmbrielError(str(exc)) from exc


def version() -> str:
    return _run("--version").stdout.strip()


def schema_json() -> dict:
    proc = _run("config", "schema", "--json")
    if proc.returncode != 0:
        raise UmbrielError(proc.stderr.strip() or "umbriel config schema failed")
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise UmbrielError(f"umbriel config schema: {exc}") from exc


@dataclass(frozen=True)
class Diagnostic:
    """One finding of `umbriel config validate`.

    ``file`` is the path Umbriel read (after Config.check: the real file the
    finding belongs to), ``line`` and ``column`` start at 1; all three are
    None when Umbriel could not locate the finding."""

    severity: str  # "error" or "warning"
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None

    @property
    def is_error(self) -> bool:
        return self.severity != "warning"

    def location(self, base: str | None = None) -> str:
        """``file:line:column`` (file relative to ``base`` when it lies below it)."""
        if not self.file:
            return ""
        name = self.file
        if base and os.path.isabs(name) and name.startswith(base.rstrip(os.sep) + os.sep):
            name = os.path.relpath(name, base)
        return ":".join([name] + [str(n) for n in (self.line, self.column) if n])

    def display(self, base: str | None = None) -> str:
        where = self.location(base)
        return f"{self.severity}: {where}: {self.message}" if where else f"{self.severity}: {self.message}"


@dataclass
class Validation:
    """Result of `umbriel config validate`: errors block saving, warnings do not."""

    diagnostics: list[Diagnostic] = field(default_factory=list)
    output: str = ""  # what Umbriel printed (without colours), for anything not parsed
    failed: bool = False  # it failed without a single diagnostic (crash, missing binary)

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.is_error]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if not d.is_error]

    @property
    def ok(self) -> bool:
        return not self.failed and not self.errors

    def for_file(self, path: str) -> list[Diagnostic]:
        """Findings in one file (e.g. to show them next to its options)."""
        real = os.path.realpath(path)
        return [d for d in self.diagnostics if d.file and os.path.realpath(d.file) == real]

    def message(self, base: str | None = None) -> str:
        if not self.diagnostics:
            return self.output or ("config: ok" if self.ok else "configuration invalid")
        return "\n".join(d.display(base) for d in self.diagnostics)

    def replace_path(self, old: str, new: str) -> None:
        """Report paths of a scratch copy as the paths they stand for."""

        def fix(text: str | None) -> str | None:
            return text.replace(old, new) if text else text

        self.output = fix(self.output)
        self.diagnostics = [Diagnostic(d.severity, fix(d.message), fix(d.file), d.line, d.column)
                            for d in self.diagnostics]


# `severity: [file:line[:column]: ]message`, the text output of versions without --json
_DIAG_RE = re.compile(r"^(error|warning): (?:(/[^:\n]*|[^:\s][^:\n]*\.toml):(\d+)(?::(\d+))?: )?(.*)$")


def _position(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def parse_validate_json(text: str) -> Validation | None:
    """Diagnostics of `config validate --json`; None if ``text`` is not that output."""
    try:
        data = json.loads(text.strip().splitlines()[-1] if text.strip() else "")
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("diagnostics"), list):
        return None
    diags = []
    for d in data["diagnostics"]:
        if not isinstance(d, dict):
            continue
        diags.append(Diagnostic(
            "warning" if d.get("severity") == "warning" else "error",
            str(d.get("message", "")),
            d.get("file") if isinstance(d.get("file"), str) and d.get("file") else None,
            _position(d.get("line")), _position(d.get("column")),
        ))
    # "valid" is false for warnings as well; only errors count
    # the JSON itself is no message for people; the diagnostics are
    return Validation(diags, "", failed=data.get("valid") is False and not diags)


def parse_validate_text(text: str, returncode: int) -> Validation:
    """Diagnostics from the plain text output (Umbriel versions without --json)."""
    diags = []
    for line in text.splitlines():
        m = _DIAG_RE.match(line.strip())
        if m:
            severity, file, line_no, column, message = m.groups()
            diags.append(Diagnostic(severity, message, file, int(line_no) if line_no else None,
                                    int(column) if column else None))
    return Validation(diags, text.strip(), failed=returncode != 0 and not diags)


def check(config_path: str) -> Validation:
    """Run `umbriel config validate --json -c <path>` (plain text on versions
    without --json). Umbriel also fails on mere warnings; only errors count."""
    try:
        proc = _run("config", "validate", "--json", "-c", config_path)
        result = parse_validate_json(proc.stdout)
        if result is not None:
            return result
        proc = _run("config", "validate", "-c", config_path)  # older Umbriel: no --json
    except UmbrielError as exc:
        return Validation([Diagnostic("error", str(exc))], str(exc))
    return parse_validate_text(_ANSI_RE.sub("", proc.stdout + proc.stderr), proc.returncode)


def validate(config_path: str) -> tuple[bool, str]:
    """(ok, message) of `check`: only errors make it fail, not warnings."""
    result = check(config_path)
    return result.ok, result.message()


def msg(action: str, *args: str) -> tuple[bool, str]:
    """Send an action with its arguments (separate words) to the running compositor."""
    try:
        proc = _run("msg", action, *args)
    except UmbrielError as exc:
        return False, str(exc)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


# --------------------------------------------------------------------------- actions


@dataclass
class Action:
    name: str  # e.g. "workspace-switch"
    arg: str  # e.g. "<index>", "[<window-id>]" or "" when it takes none
    group: str
    description: str

    @property
    def takes_arg(self) -> bool:
        return bool(self.arg)

    @property
    def arg_required(self) -> bool:
        return self.arg.startswith("<")


_ACTION_RE = re.compile(r"^  (\S+)(?: (\S.*?))?\s{2,}(\S.*)$")


def split_action(action: str) -> tuple[str, str]:
    """(name, arguments) of a keybind action. Arguments are separate words;
    ``name:argument`` is how configs for older Umbriel versions wrote them."""
    m = re.match(r"([^\s:]*)[\s:]?\s*(.*)$", action, re.S)
    return m.group(1), m.group(2).strip()


def parse_actions(help_text: str) -> list[Action]:
    actions: list[Action] = []
    group = ""
    for line in help_text.splitlines():
        if line and not line.startswith(" ") and not line.endswith(":") and not line.startswith(("Usage", "Send", "Use", "Available")):
            group = line.strip()
            continue
        m = _ACTION_RE.match(line)
        if m and group:
            actions.append(Action(m.group(1), m.group(2) or "", group, m.group(3).strip()))
    return actions


def actions() -> list[Action]:
    try:
        return parse_actions(_run("msg", "--help").stdout)
    except UmbrielError:
        return []


# --------------------------------------------------------------------------- outputs


@dataclass
class Mode:
    width: int
    height: int
    refresh: float
    preferred: bool = False
    current: bool = False

    def config_string(self) -> str:
        hz = round(self.refresh)
        return f"{self.width}x{self.height}@{hz}"

    def label(self) -> str:
        from .i18n import _

        tags = [t for t, on in ((_("current"), self.current), (_("preferred"), self.preferred)) if on]
        extra = f"  ({', '.join(tags)})" if tags else ""
        return f"{self.width}×{self.height} @ {self.refresh:.3f} Hz{extra}"


@dataclass
class Output:
    name: str
    description: str = ""
    config_name: str = ""
    enabled: bool = True
    position: tuple[int, int] = (0, 0)
    scale: float = 1.0
    transform: str = "normal"
    modes: list[Mode] = field(default_factory=list)

    @property
    def current_mode(self) -> Mode | None:
        return next((m for m in self.modes if m.current), self.modes[0] if self.modes else None)

    def logical_size(self) -> tuple[int, int]:
        mode = self.current_mode
        if not mode:
            return (1920, 1080)
        w, h = mode.width, mode.height
        if self.transform in ("90", "270", "flipped-90", "flipped-270"):
            w, h = h, w
        return (round(w / self.scale), round(h / self.scale))


_MODE_RE = re.compile(r"^\s+(\d+)x(\d+) @ ([\d.]+) Hz(.*)$")


def parse_outputs(text: str) -> list[Output]:
    outputs: list[Output] = []
    cur: Output | None = None
    for line in text.splitlines():
        if line and not line.startswith(" "):
            name, _sep, desc = line.partition(" ")
            cur = Output(name=name, description=desc.strip().strip('"'))
            outputs.append(cur)
            continue
        if cur is None:
            continue
        s = line.strip()
        if m := _MODE_RE.match(line):
            flags = m.group(4)
            cur.modes.append(
                Mode(int(m.group(1)), int(m.group(2)), float(m.group(3)),
                     "preferred" in flags, "current" in flags)
            )
        elif s.startswith("Config name:"):
            cur.config_name = s.split(":", 1)[1].strip().strip('"')
        elif s.startswith("Enabled:"):
            cur.enabled = s.endswith("yes")
        elif s.startswith("Position:"):
            x, _sep, y = s.split(":", 1)[1].strip().partition(",")
            cur.position = (int(x), int(y))
        elif s.startswith("Scale:"):
            cur.scale = float(s.split(":", 1)[1])
        elif s.startswith("Transform:"):
            cur.transform = s.split(":", 1)[1].strip()
    return outputs


def _whole(value, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _real(value, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def parse_outputs_json(text: str) -> list[Output] | None:
    """Outputs from `umbriel outputs --json`; None if ``text`` is not that output.

    Also takes the IPC reply itself (``{"ok": [...]}``)."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict) and "ok" in data:
        data = data["ok"]
    if not isinstance(data, list):
        return None
    outputs: list[Output] = []
    for item in data:
        if not isinstance(item, dict) or not _text(item.get("name")):
            continue
        pos = item.get("position") if isinstance(item.get("position"), dict) else {}
        modes = [
            Mode(_whole(m.get("width")), _whole(m.get("height")), _whole(m.get("refresh_mhz")) / 1000,
                 m.get("preferred") is True, m.get("current") is True)
            for m in item.get("modes") or [] if isinstance(m, dict)
        ] if isinstance(item.get("modes"), list) else []
        scale = _real(item.get("scale"), 1.0)
        outputs.append(Output(
            name=item["name"],
            description=_text(item.get("description")),
            config_name=_text(item.get("config_name")),
            enabled=item.get("enabled") is not False,
            position=(_whole(pos.get("x")), _whole(pos.get("y"))),
            scale=scale if scale > 0 else 1.0,
            transform=_text(item.get("transform")) or "normal",
            modes=[m for m in modes if m.width > 0 and m.height > 0],
        ))
    return outputs


def outputs() -> list[Output]:
    """Connected outputs: `umbriel outputs --json`, or the text of versions without it."""
    try:
        proc = _run("outputs", "--json")
        if proc.returncode == 0:
            parsed = parse_outputs_json(proc.stdout)
            if parsed is not None:
                return parsed
        proc = _run("outputs")
    except UmbrielError:
        return []
    if proc.returncode != 0:
        return []
    try:
        return parse_outputs(proc.stdout)
    except ValueError:  # output format of another Umbriel version
        return []


# Symbolic values of `output.<name>.mode` besides WIDTHxHEIGHT[@HZ], newest Umbriel first.
MODE_KEYWORDS = ("highest_refresh", "highest_resolution")


def known_mode_keywords(validation: Validation, lines: dict[str, int]) -> tuple[str, ...]:
    """The keywords a probe config accepted. ``lines`` maps each keyword to the
    line of its ``mode =`` in that config (table ``output.umbrielmod-probe-<keyword>``)."""
    if validation.failed or validation.errors:  # no answer (no binary, a crash): offer none
        return ()
    rejected = set()
    for word, line in lines.items():
        for d in validation.diagnostics:
            if f"output.umbrielmod-probe-{word}." in d.message or (d.line == line and d.file):
                rejected.add(word)
    return tuple(w for w in lines if w not in rejected)


def mode_probe(words: tuple[str, ...] = MODE_KEYWORDS) -> tuple[str, dict[str, int]]:
    """(config text, line of each keyword) that sets every keyword on an output of its own."""
    text, lines = "", {}
    for word in words:
        text += f'[output.umbrielmod-probe-{word}]\n'
        lines[word] = text.count("\n") + 1
        text += f'mode = "{word}"\n\n'
    return text, lines


_mode_keywords: tuple[str, ...] | None = None


def mode_keywords() -> tuple[str, ...]:
    """The symbolic modes the installed Umbriel accepts (asked once: a config with
    each of them is validated; Umbriel warns about values it does not know)."""
    global _mode_keywords
    if _mode_keywords is None:
        import tempfile

        text, lines = mode_probe()
        with tempfile.TemporaryDirectory(prefix="umbrielmod-") as tmp:
            path = os.path.join(tmp, "config.toml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            _mode_keywords = known_mode_keywords(check(path), lines)
    return _mode_keywords


# --------------------------------------------------------------------------- windows


def windows() -> list[dict]:
    """Snapshot of open windows (first event of `umbriel subscribe windows`)."""
    try:
        proc = subprocess.Popen([BINARY, "subscribe", "windows"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return []
    line = b""
    try:
        fd = proc.stdout.fileno()
        deadline = time.monotonic() + 2.0
        while b"\n" not in line and (left := deadline - time.monotonic()) > 0:
            if not select.select([fd], [], [], left)[0]:
                break
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            line += chunk
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()
    return parse_windows_event(line.split(b"\n", 1)[0].decode("utf-8", "replace"))


def parse_windows_event(text: str) -> list[dict]:
    """The windows of one `umbriel subscribe windows` event (``{"event": …, "data": [...]}``)."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data.get("data") if isinstance(data, dict) else None
    return [w for w in items if isinstance(w, dict)] if isinstance(items, list) else []


# --------------------------------------------------------------------------- layers

LAYERS = ("background", "bottom", "top", "overlay")  # layer-shell layers, bottom to top


@dataclass(frozen=True)
class Layer:
    """One layer-shell surface (bar, dock, launcher, wallpaper …) of `umbriel layers --json`."""

    namespace: str
    layer: str = ""  # one of LAYERS, or "" when Umbriel did not say
    output: str = ""
    anchor: tuple[str, ...] = ()
    keyboard_interactivity: str = ""
    mapped: bool = True
    focused: bool = False


def parse_layers_json(text: str) -> list[Layer] | None:
    """Layer surfaces from `umbriel layers --json`; None if ``text`` is not that output.

    Also takes the IPC reply itself (``{"ok": [...]}``). Entries without a
    namespace are left out: a layer rule cannot name them."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict) and "ok" in data:
        data = data["ok"]
    if not isinstance(data, list):
        return None
    layers: list[Layer] = []
    for item in data:
        if not isinstance(item, dict) or not _text(item.get("namespace")):
            continue
        anchor = item.get("anchor") if isinstance(item.get("anchor"), list) else []
        layer = _text(item.get("layer"))
        layers.append(Layer(
            namespace=item["namespace"],
            layer=layer if layer in LAYERS else "",
            output=_text(item.get("output")),
            anchor=tuple(a for a in anchor if isinstance(a, str)),
            keyboard_interactivity=_text(item.get("keyboard_interactivity")),
            mapped=item.get("mapped") is not False,
            focused=item.get("focused") is True,
        ))
    return layers


def layers() -> list[Layer]:
    """Open layer surfaces; empty without a compositor or with an Umbriel that has no `layers --json`."""
    try:
        proc = _run("layers", "--json")
    except UmbrielError:
        return []
    if proc.returncode != 0:
        return []
    return parse_layers_json(proc.stdout) or []


_COMPOSITOR_NAMES = (BINARY, f".{BINARY}-wrapped")  # Nix wraps the binary


def _compositor_config(argv: list[str], environ: dict[str, str], cwd: str) -> str | None:
    """Config path of a ``umbriel [-s cmd] [-c config]`` command line; None
    when the arguments are a subcommand (``umbriel msg …``), not the compositor."""
    config = None
    args = iter(argv[1:])
    for arg in args:
        if arg == "-c":
            config = next(args, None)
        elif arg == "-s":
            next(args, None)
        else:
            return None
    if config:
        return os.path.normpath(os.path.join(cwd, os.path.expanduser(config)))
    home = environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(home):
        home = os.path.join(environ.get("HOME") or os.path.expanduser("~"), ".config")
    return os.path.join(home, "umbriel", "config.toml")


def running_config() -> str | None:
    """The config file the running compositor (of this user) was started with.

    Umbriel cannot be asked which file it has loaded, so this reads its command
    line. None when there is no compositor or more than one."""
    found: dict[str, str] = {}  # real path -> path as given (a link keeps its includes' base)
    uid = os.getuid()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return None
    for pid in pids:
        base = f"/proc/{pid}"
        try:
            if os.stat(base).st_uid != uid:
                continue
            with open(f"{base}/cmdline", "rb") as fh:
                argv = [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
            if not argv or os.path.basename(argv[0]) not in _COMPOSITOR_NAMES:
                continue
            with open(f"{base}/environ", "rb") as fh:
                env = dict(e.decode("utf-8", "replace").partition("=")[::2] for e in fh.read().split(b"\0") if e)
            path = _compositor_config(argv, env, os.readlink(f"{base}/cwd"))
        except OSError:
            continue
        if path:
            found.setdefault(os.path.realpath(path), path)
    return next(iter(found.values())) if len(found) == 1 else None


def config_replace(path: str) -> tuple[bool, str]:
    """Make the running compositor load (and watch) another config file."""
    try:
        proc = _run("config-replace", path)
    except UmbrielError as exc:
        return False, str(exc)
    return proc.returncode == 0, _ANSI_RE.sub("", proc.stdout + proc.stderr).strip()
