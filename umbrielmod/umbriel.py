"""Thin wrappers around the `umbriel` command line interface."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import time
from dataclasses import dataclass, field

# The installed ("system") Umbriel: the running compositor and everything that
# talks to it (IPC, `msg`, outputs, previews) uses this one – except in the
# test session of a build, where the build itself is the compositor.
BINARY = "umbriel"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# An Umbriel build (Umbriel Test Drive) whose schema and validation are used
# instead of the system Umbriel's; None for the system Umbriel.
_build_binary: str | None = None
# Inside the test session of a build (UmbrielMod started by its start script):
# the config file that compositor was started with; None everywhere else.
_session_config: str | None = None


class UmbrielError(RuntimeError):
    pass


def binary() -> str:
    """The Umbriel used for the schema, validation and the list of actions."""
    return _build_binary or BINARY


def use_binary(path: str | None) -> None:
    """Use the Umbriel at ``path`` for schema and validation (None: the system
    Umbriel again). The running compositor is never switched."""
    global _build_binary, _mode_keywords
    _build_binary = str(path) if path else None
    _mode_keywords = None  # asked of the other binary


def using_build() -> bool:
    """Schema and validation come from a test build, not the system Umbriel."""
    return _build_binary is not None


def enter_test_session(path: str, config: str) -> None:
    """This process runs in the test session of the build at ``path`` (its
    ``umbriel``), whose compositor was started with ``config``: the build is
    used for everything, talking to the running compositor included."""
    global _session_config
    use_binary(path)
    _session_config = str(config)


def in_test_session() -> bool:
    return _session_config is not None


def leave_test_session() -> None:
    """The system Umbriel again (for tests: a real test session lasts as long as the process)."""
    global _session_config
    _session_config = None
    use_binary(None)


def session_binary() -> str:
    """The Umbriel of the running compositor this process talks to."""
    return _build_binary if _session_config is not None and _build_binary else BINARY


def available() -> bool:
    return shutil.which(binary()) is not None


def _run(*args: str, timeout: float = 10.0, system: bool = False,
         program: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run Umbriel's CLI: the selected binary, the running compositor's with
    ``system`` (to talk to it), or ``program``."""
    cmd = program or (session_binary() if system else binary())
    try:
        return subprocess.run(
            [cmd, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UmbrielError(str(exc)) from exc


def version() -> str:
    return _run("--version").stdout.strip()


def binary_key() -> str:
    """Tells binaries apart that report the same version (``umbriel 0.1.0``
    plus a revision that may be ``unknown`` or ``local``): a short hash of the
    resolved path of ``binary()``."""
    import hashlib

    found = shutil.which(binary())
    real = os.path.realpath(found) if found else binary()
    return hashlib.sha256(real.encode()).hexdigest()[:12]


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


def check(config_path: str, *, program: str | None = None) -> Validation:
    """Run `umbriel config validate --json -c <path>` (plain text on versions
    without --json) with the selected binary, or ``program``. Umbriel also
    fails on mere warnings; only errors count."""
    try:
        proc = _run("config", "validate", "--json", "-c", config_path, program=program)
        result = parse_validate_json(proc.stdout)
        if result is not None:
            return result
        proc = _run("config", "validate", "-c", config_path, program=program)  # older Umbriel: no --json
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
        proc = _run("msg", action, *args, system=True)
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
        # exact: Umbriel takes the closest mode, so "@60" for 59.94 Hz would pick another one
        return f"{self.width}x{self.height}@{f'{self.refresh:.3f}'.rstrip('0').rstrip('.')}"

    def label(self) -> str:
        from .i18n import _

        tags = [t for t, on in ((_("current"), self.current), (_("preferred"), self.preferred)) if on]
        extra = f"  ({', '.join(tags)})" if tags else ""
        return f"{self.width}×{self.height} @ {self.refresh:.3f} Hz{extra}"


def configured_mode(modes: list[Mode], text: str) -> Mode | None:
    """The mode Umbriel uses for ``mode = "1920x1080@60"``: the closest refresh rate of that size.
    None when none is within 1 Hz, or without a refresh rate."""
    m = re.fullmatch(r"(\d+)x(\d+)@(\d+(?:\.\d+)?)", text.strip())
    if m is None:
        return None
    width, height, hz = int(m[1]), int(m[2]), float(m[3])
    same = [mode for mode in modes if (mode.width, mode.height) == (width, height) and abs(mode.refresh - hz) < 1]
    return min(same, key=lambda mode: abs(mode.refresh - hz), default=None)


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
        proc = _run("outputs", "--json", system=True)
        if proc.returncode == 0:
            parsed = parse_outputs_json(proc.stdout)
            if parsed is not None:
                return parsed
        proc = _run("outputs", system=True)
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
        proc = subprocess.Popen([session_binary(), "subscribe", "windows"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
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


def focused_window() -> dict | None:
    """The window with keyboard focus (`umbriel focused-window --json`), None
    without one or without a compositor. Unlike ``focused`` in a windows
    snapshot, which every workspace keeps for its own last window."""
    try:
        proc = _run("focused-window", "--json", timeout=3.0, system=True)
    except UmbrielError:
        return None
    try:
        data = json.loads(proc.stdout) if proc.returncode == 0 else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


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
        proc = _run("layers", "--json", system=True)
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
    line. None when there is no compositor or more than one. In a test session
    (where the system Umbriel keeps running beside the build) it is the file
    the build was started with."""
    if _session_config is not None:
        return _session_config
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
        proc = _run("config-replace", path, system=True)
    except UmbrielError as exc:
        return False, str(exc)
    return proc.returncode == 0, _ANSI_RE.sub("", proc.stdout + proc.stderr).strip()


# --------------------------------------------------------------------------- runtime overrides
#
# `umbriel config set <key> <value>` overrides a value in the running compositor
# until it exits (memory only, kept through reloads and config-replace). There
# is no command that lists them, so `overrides()` asks `config-get` over the IPC
# socket: its reply says ``override: true`` for a key and for every table that
# holds an overridden key (src/config/overrides.cpp `contains`). Starting at the
# top-level sections and following only those tables takes about 25 requests
# when nothing is overridden (a few ms); a process per key would take seconds.


def socket_path() -> str | None:
    """The compositor's IPC socket, found as the `umbriel` CLI finds it
    (src/cli/ipc_client.cpp): $UMBRIEL_SOCKET, else
    $XDG_RUNTIME_DIR/umbriel-$WAYLAND_DISPLAY.sock."""
    if path := os.environ.get("UMBRIEL_SOCKET"):
        return path
    runtime, display = os.environ.get("XDG_RUNTIME_DIR"), os.environ.get("WAYLAND_DISPLAY")
    if runtime and display:
        return os.path.join(runtime, f"umbriel-{display}.sock")
    return None


def compositor_env(key: str) -> str | None:
    """``key`` in the environment of the compositor this process talks to:
    the process listening on its IPC socket, as the kernel reports it
    (SO_PEERCRED), if it runs as this user. Only that one variable is read.
    None without a compositor or without the variable. Connecting without a
    request is fine: Umbriel closes such a connection quietly."""
    path = socket_path()
    peercred = getattr(socket, "SO_PEERCRED", None)
    if not path or peercred is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            sock.connect(path)
            creds = sock.getsockopt(socket.SOL_SOCKET, peercred, struct.calcsize("3i"))
        pid, uid, _gid = struct.unpack("3i", creds)
        if pid <= 0 or uid != os.getuid():
            return None
        with open(f"/proc/{pid}/environ", "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    prefix = key.encode() + b"="
    return next((e[len(prefix):].decode("utf-8", "replace") for e in data.split(b"\0") if e.startswith(prefix)),
                None)


_MAX_REPLY = 1 << 20  # what the CLI accepts too


def ipc(cmd: str, args: list[str] | None = None, *, timeout: float = 2.0, path: str | None = None) -> dict:
    """Send one request to the compositor and return its reply (``{"ok": …}``
    or ``{"err": "…"}``). Umbriel answers one request per connection and then
    closes it. Raises UmbrielError without a compositor or a readable reply."""
    path = path or socket_path()
    if not path:
        raise UmbrielError("no Umbriel socket (is the compositor running?)")
    request = {"cmd": cmd} if args is None else {"cmd": cmd, "args": list(args)}
    data = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall(json.dumps(request).encode() + b"\n")
            while b"\n" not in data and len(data) <= _MAX_REPLY:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
    except OSError as exc:
        raise UmbrielError(f"umbriel {cmd}: {exc}") from exc
    try:
        reply = json.loads(data.split(b"\n", 1)[0])
    except ValueError:
        reply = None
    if not isinstance(reply, dict) or not ("ok" in reply or isinstance(reply.get("err"), str)):
        raise UmbrielError(f"umbriel {cmd}: malformed reply")
    return reply


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def config_key(path) -> str:
    """A config path such as ("output", "DP-1", "scale") as the dotted key
    `umbriel config` takes; segments other than bare TOML keys are quoted."""
    return ".".join(str(s) if _BARE_KEY.fullmatch(str(s)) else json.dumps(str(s), ensure_ascii=False)
                    for s in path)


def parse_config_get(reply: dict) -> tuple[bool, object] | None:
    """(override, value) of a `config-get` reply; None for an error or another shape."""
    ok = reply.get("ok") if isinstance(reply, dict) else None
    if not isinstance(ok, dict) or not isinstance(ok.get("override"), bool):
        return None
    return ok["override"], ok.get("value")


def overrides(sections, *, timeout: float = 2.0, path: str | None = None) -> dict[tuple[str, ...], object]:
    """The runtime overrides of the running compositor: config path -> active value.

    ``sections`` are the top-level keys to look at (the schema's sections).
    Overridden tables are reported key by key; an overridden array (a rule
    list) is one entry. Empty without a compositor, with an Umbriel that has no
    `config-get`, or when it does not answer within ``timeout`` seconds."""
    path = path or socket_path()
    if not path:
        return {}
    deadline = time.monotonic() + timeout
    found: dict[tuple[str, ...], object] = {}
    todo = [(str(s),) for s in dict.fromkeys(sections)]
    try:
        while todo:
            key = todo.pop(0)
            left = deadline - time.monotonic()
            if left <= 0:
                return {}
            answer = parse_config_get(ipc("config-get", [config_key(key)], timeout=left, path=path))
            if answer is None or not answer[0]:  # unknown key (not in this version), or nothing overridden
                continue
            value = answer[1]
            if isinstance(value, dict) and value:
                todo.extend(key + (str(k),) for k in value)
            else:
                found[key] = value
    except UmbrielError:  # no compositor (any more), or it stalled
        return {}
    return found


def _reply_result(reply: dict) -> tuple[bool, str]:
    if "err" in reply:
        return False, reply["err"]
    return True, ""


def set_override(path, literal: str) -> tuple[bool, str]:
    """`umbriel config set <key> <literal>`: ``literal`` is a TOML value. Umbriel
    refuses values that cause any new error or warning and says why."""
    try:
        return _reply_result(ipc("config-set", [config_key(path), literal]))
    except UmbrielError as exc:
        return False, str(exc)


def unset_override(path) -> tuple[bool, str]:
    """`umbriel config unset <key>`: the file's value or the default applies again."""
    try:
        return _reply_result(ipc("config-unset", [config_key(path)]))
    except UmbrielError as exc:
        return False, str(exc)


def unset_all_overrides() -> tuple[bool, str]:
    """`umbriel config unset --all`."""
    try:
        return _reply_result(ipc("config-unset", ["--all"]))
    except UmbrielError as exc:
        return False, str(exc)
