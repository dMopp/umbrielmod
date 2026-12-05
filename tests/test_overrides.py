"""Runtime overrides (`umbriel config set`): finding, showing and dropping them.

The fake compositor below answers on a Unix socket of its own with the replies
Umbriel 0.1.0 gave (``tests/fixtures/overrides``, recorded from an isolated
headless instance). ``test_against_an_isolated_umbriel`` runs the installed
binary headless with its own runtime directory and config; it is skipped
without the binary. No test reaches the session's compositor (conftest.py
removes UMBRIEL_SOCKET and WAYLAND_DISPLAY).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from umbrielmod import restart, runtime_overrides, umbriel
from umbrielmod.config import Config
from umbrielmod.context import AppContext

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "overrides"
RECORDED = json.loads((FIXTURES / "config-get-replies.json").read_text())
OTHER = json.loads((FIXTURES / "other-replies.json").read_text())
# what was overridden in the instance the replies were recorded from
RECORDED_OVERRIDES = {
    ("layout", "gap"): 12,
    ("input", "touchpad", "enabled"): False,
    ("appearance", "title_bar", "font"): "Inter 10",
    ("output", "HEADLESS-1", "scale"): 1.5,
    ("window_rule",): [{"match": {"app_id": "foot"}, "opacity": 0.9}],
}


class FakeUmbriel:
    """A compositor IPC socket: one JSON request line per connection, one reply line."""

    def __init__(self, path: Path, answer):
        self.path, self.answer, self.requests = str(path), answer, []
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = json.loads(self.rfile.readline())
                fake.requests.append(request)
                reply = fake.answer(request)
                if reply is not None:
                    self.wfile.write(json.dumps(reply).encode() + b"\n")

        self.server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake_umbriel(tmp_path, monkeypatch):
    servers = []

    def start(answer):
        server = FakeUmbriel(tmp_path / f"umbriel-{len(servers)}.sock", answer)
        servers.append(server)
        monkeypatch.setenv("UMBRIEL_SOCKET", server.path)
        return server

    yield start
    for server in servers:
        server.close()


def recorded(request: dict) -> dict:
    return RECORDED["replies"][request["args"][0]]


# --------------------------------------------------------------------------- finding the socket


def test_socket_path_follows_the_cli(monkeypatch):
    assert umbriel.socket_path() is None  # conftest: no session variables
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/7")
    assert umbriel.socket_path() is None
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    assert umbriel.socket_path() == "/run/user/7/umbriel-wayland-1.sock"
    monkeypatch.setenv("UMBRIEL_SOCKET", "/tmp/elsewhere.sock")
    assert umbriel.socket_path() == "/tmp/elsewhere.sock"


@pytest.mark.parametrize(("path", "key"), [
    (("layout", "gap"), "layout.gap"),
    (("output", "HDMI-A-1", "scale"), "output.HDMI-A-1.scale"),
    (("output", "Dell Inc. U2720Q", "mode"), 'output."Dell Inc. U2720Q".mode'),
    (("environment", 'say "hi"'), 'environment."say \\"hi\\""'),
    (("keybinds", "Mod+Q"), 'keybinds."Mod+Q"'),
])
def test_config_key_quotes_what_is_no_bare_key(path, key):
    assert umbriel.config_key(path) == key


def test_parse_config_get():
    assert umbriel.parse_config_get({"ok": {"override": True, "value": 12}}) == (True, 12)
    assert umbriel.parse_config_get({"ok": {"override": False, "value": None}}) == (False, None)
    assert umbriel.parse_config_get(OTHER["get-unknown"]["reply"]) is None
    assert umbriel.parse_config_get({"ok": None}) is None
    assert umbriel.parse_config_get({"ok": {"value": 1}}) is None
    assert umbriel.parse_config_get([]) is None


# --------------------------------------------------------------------------- reading them


def test_overrides_from_recorded_replies(fake_umbriel):
    fake = fake_umbriel(recorded)
    assert umbriel.overrides(RECORDED["sections"]) == RECORDED_OVERRIDES
    asked = [r["args"][0] for r in fake.requests]
    assert all(r["cmd"] == "config-get" for r in fake.requests)
    # every section once, then only tables that hold an override
    assert asked[:len(RECORDED["sections"])] == RECORDED["sections"]
    assert "animation" in asked and not any(k.startswith("animation.") for k in asked)
    assert "input.touchpad.enabled" in asked and "input.keyboard" in asked and "input.keyboard.layout" not in asked
    assert len(asked) == len(RECORDED["replies"])


def test_no_overrides(fake_umbriel):
    fake = fake_umbriel(lambda request: {"ok": {"override": False, "value": {"gap": 4}}})
    assert umbriel.overrides(["layout", "input"]) == {}
    assert [r["args"] for r in fake.requests] == [["layout"], ["input"]]


def test_an_old_umbriel_without_config_get(fake_umbriel):
    fake_umbriel(lambda request: {"err": f"unknown command: {request['cmd']}"})
    assert umbriel.overrides(RECORDED["sections"]) == {}


def test_no_compositor(tmp_path, monkeypatch):
    assert umbriel.overrides(["layout"]) == {}  # no socket variables at all
    monkeypatch.setenv("UMBRIEL_SOCKET", str(tmp_path / "gone.sock"))
    assert umbriel.overrides(["layout"]) == {}
    assert umbriel.unset_override(("layout", "gap"))[0] is False
    assert umbriel.set_override(("layout", "gap"), "3")[0] is False


def test_a_stalled_compositor_gives_up(fake_umbriel):
    gate = threading.Event()
    fake_umbriel(lambda request: gate.wait(5) and None)
    start = time.monotonic()
    try:
        assert umbriel.overrides(["layout", "input"], timeout=0.3) == {}
    finally:
        gate.set()
    assert time.monotonic() - start < 2


def test_garbage_replies_count_as_none(fake_umbriel):
    fake_umbriel(lambda request: ["not", "a", "reply"])
    assert umbriel.overrides(["layout"]) == {}


# --------------------------------------------------------------------------- changing them


def test_set_and_unset_send_umbriels_commands(fake_umbriel):
    replies = {"config-set": OTHER["set-ok"]["reply"], "config-unset": OTHER["unset-ok"]["reply"]}
    fake = fake_umbriel(lambda request: replies[request["cmd"]])
    assert umbriel.set_override(("appearance", "title_bar", "font"), '"Inter 10"') == (True, "")
    assert umbriel.unset_override(("output", "Dell Inc. U2720Q", "mode")) == (True, "")
    assert umbriel.unset_all_overrides() == (True, "")
    assert fake.requests == [
        {"cmd": "config-set", "args": ["appearance.title_bar.font", '"Inter 10"']},
        {"cmd": "config-unset", "args": ['output."Dell Inc. U2720Q".mode']},
        {"cmd": "config-unset", "args": ["--all"]},
    ]


@pytest.mark.parametrize("name", ["set-out-of-range", "set-bad-toml", "set-include", "unset-missing",
                                  "unknown-command"])
def test_refusals_carry_umbriels_reason(fake_umbriel, name):
    fake_umbriel(lambda request: OTHER[name]["reply"])
    ok, message = umbriel.set_override(("layout", "gap"), "1")
    assert not ok and message == OTHER[name]["reply"]["err"]


# --------------------------------------------------------------------------- relating them to rows and saves


def test_override_for_a_row():
    found = RECORDED_OVERRIDES
    assert runtime_overrides.override_for(found, ("layout", "gap")) == (("layout", "gap"), 12)
    assert runtime_overrides.override_for(found, ("layout", "mode")) is None
    assert runtime_overrides.override_for(found, ("layout",)) is None  # a table above it is no row of its own
    # an overridden rule list covers the options of its entries
    key, _value = runtime_overrides.override_for(found, ("window_rule", 2, "opacity"))
    assert key == ("window_rule",)


def test_touched_by_a_save():
    found = RECORDED_OVERRIDES
    assert runtime_overrides.touched(found, {("layout", "gap"), ("layout", "mode")}) == [("layout", "gap")]
    assert runtime_overrides.touched(found, {("layout", "mode")}) == []
    assert runtime_overrides.touched(found, {("window_rule",)}) == [("window_rule",)]
    assert runtime_overrides.touched(found, {("input",)}) == [("input", "touchpad", "enabled")]  # a whole table


def test_display_value_and_summary():
    assert runtime_overrides.display_value("Inter 10") == "Inter 10"
    assert runtime_overrides.display_value(False) == "false"
    assert runtime_overrides.display_value(1.5) == "1.5"
    assert runtime_overrides.display_value(None) == "null"
    long = runtime_overrides.display_value(list(range(100)), limit=20)
    assert len(long) == 20 and long.endswith("…")
    assert runtime_overrides.summary(RECORDED_OVERRIDES, [("layout", "gap"), ("output", "HEADLESS-1", "scale")]) \
        == "layout.gap = 12\noutput.HEADLESS-1.scale = 1.5"


def test_can_try():
    assert runtime_overrides.can_try(("layout", "gap"))
    assert not runtime_overrides.can_try(("window_rule", 0, "opacity"))
    assert not runtime_overrides.can_try(("include", "files"))
    assert not runtime_overrides.can_try(())


def test_edits_are_the_paths_a_save_changes(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[layout]\ngap = 4\nmode = "scrolling"\n\n[[window_rule]]\nopacity = 0.5\n')
    cfg = Config(p)
    assert restart.edits(cfg) == set()
    cfg.main.set(("layout", "gap"), 8)
    cfg.main.set(("window_rule", 0, "opacity"), 0.7)
    cfg.main.set(("general", "xwayland"), False)
    assert restart.edits(cfg) == {("layout", "gap"), ("window_rule",), ("general", "xwayland")}
    assert restart.pending(cfg) == ["general.xwayland"]


# --------------------------------------------------------------------------- the shared state


def make_ctx(tmp_path) -> AppContext:
    p = tmp_path / "config.toml"
    p.write_text("[layout]\ngap = 4\n")
    ctx = AppContext(Config(p), SimpleNamespace(sections=lambda: ["layout", "input"]), None)
    ctx.toasts = []
    ctx.toast = ctx.toasts.append
    return ctx


def test_ctx_tells_listeners_only_about_changes(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    heard = []
    ctx.on_overrides(lambda: heard.append(dict(ctx.overrides)))
    found = {("layout", "gap"): 12}
    asked = []
    monkeypatch.setattr(umbriel, "overrides", lambda sections: asked.append(sections) or dict(found))
    assert ctx.refresh_overrides() and asked == [["layout", "input"]]
    assert not ctx.refresh_overrides()  # the same again: nobody is told
    assert heard == [{("layout", "gap"): 12}]
    assert ctx.override_for(("layout", "gap")) == (("layout", "gap"), 12)
    found.clear()
    assert ctx.refresh_overrides() and heard[-1] == {}


def test_ctx_unset_and_try(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    live = {("layout", "gap"): 12, ("input", "touchpad", "enabled"): False}
    calls = []

    def unset(key):
        calls.append(("unset", key))
        return (True, "") if live.pop(key, None) is not None else (False, "no runtime override at x")

    def unset_all():
        calls.append(("unset", "--all"))
        live.clear()
        return True, ""

    def set_override(key, literal):
        calls.append(("set", key, literal))
        if literal == "99999":
            return False, "layout.gap = 99999 out of range, clamped to 500"
        live[key] = literal
        return True, ""

    monkeypatch.setattr(umbriel, "overrides", lambda sections: dict(live))
    monkeypatch.setattr(umbriel, "unset_override", unset)
    monkeypatch.setattr(umbriel, "unset_all_overrides", unset_all)
    monkeypatch.setattr(umbriel, "set_override", set_override)
    ctx.refresh_overrides()

    assert ctx.unset_overrides([("layout", "gap")])
    assert ctx.overrides == {("input", "touchpad", "enabled"): False}
    assert ctx.toasts[-1] == "Temporary change removed"
    assert ctx.unset_overrides(None) and ctx.overrides == {} and calls[-1] == ("unset", "--all")
    assert ctx.unset_overrides([("layout", "gap")])  # gone already (unset elsewhere): no failure

    assert ctx.try_value(("appearance", "title_bar", "font"), "Inter 10")
    assert calls[-1] == ("set", ("appearance", "title_bar", "font"), '"Inter 10"')
    assert ctx.toasts[-1] == "Applied temporarily, not saved"
    assert ("appearance", "title_bar", "font") in ctx.overrides
    assert not ctx.try_value(("layout", "gap"), 99999)
    assert ctx.toasts[-1] == "Umbriel refused the value: layout.gap = 99999 out of range, clamped to 500"


@pytest.mark.gtk
def test_saving_an_overridden_key_offers_to_unset_it(tmp_path, monkeypatch):
    from tests.test_data_loss import fake_main_window
    from umbrielmod.window import MainWindow

    p = tmp_path / "u" / "config.toml"
    p.parent.mkdir()
    p.write_text("[layout]\ngap = 4\n")
    monkeypatch.setattr(umbriel, "check", lambda path: umbriel.Validation([]))
    cfg = Config(p)
    w = fake_main_window({}, "layout", cfg)
    unset = []
    w.ctx.overrides = {("layout", "gap"): 12, ("input", "touchpad", "enabled"): False}
    w.ctx.unset_overrides = unset.append

    cfg.main.set(("layout", "mode"), "dwindle")  # not overridden: no question
    assert MainWindow.save(w) and w.asked == []
    cfg.main.set(("layout", "gap"), 9)
    assert MainWindow.save(w)
    heading, responses, answer, details = w.asked[-1]
    assert heading == "Temporary value still applies" and responses == ["keep", "unset"]
    assert details == ""  # a short list goes into the text
    answer("keep")
    assert unset == []
    answer("unset")
    assert unset == [[("layout", "gap")]]


# --------------------------------------------------------------------------- the real thing, isolated


@pytest.fixture
def isolated_umbriel(tmp_path, monkeypatch):
    """The installed Umbriel, headless, with its own runtime directory, config and
    socket; nothing of the desktop session is passed on (as Umbriel's own tests do)."""
    binary = shutil.which("umbriel")
    if binary is None:
        pytest.skip("needs the umbriel binary")
    # short: the socket path must fit into sockaddr_un (108 bytes), pytest's tmp_path may not
    runtime = Path(tempfile.mkdtemp(prefix="umb-"))
    config = tmp_path / "config" / "umbriel" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[general]\nxwayland = false\nshow_cheatsheet = false\nautostart = []\n\n'
                      '[animation]\nenabled = false\n\n[layout]\ngap = 4\n')
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "XDG_RUNTIME_DIR": str(runtime), "XDG_CONFIG_HOME": str(tmp_path / "config"),
           "XDG_STATE_HOME": str(tmp_path / "state"), "XDG_CACHE_HOME": str(tmp_path / "cache"),
           "WLR_BACKENDS": "headless", "WLR_HEADLESS_OUTPUTS": "1", "WLR_RENDERER": "pixman",
           "LIBSEAT_BACKEND": "noop",
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/no-session-bus",
           "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={runtime}/no-system-bus"}
    log = tmp_path / "umbriel.log"
    with log.open("wb") as out:
        proc = subprocess.Popen([binary, "-c", str(config)], env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 15
        while not (socks := list(runtime.glob("umbriel-*.sock"))):
            assert proc.poll() is None and time.monotonic() < deadline, log.read_text(errors="replace")[-2000:]
            time.sleep(0.05)
        sock = str(socks[0])
        while True:  # listening, not only bound
            try:
                with socket.socket(socket.AF_UNIX) as s:
                    s.connect(sock)
                break
            except OSError:
                assert time.monotonic() < deadline, log.read_text(errors="replace")[-2000:]
                time.sleep(0.05)
        monkeypatch.setenv("UMBRIEL_SOCKET", sock)
        yield sock
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        shutil.rmtree(runtime, ignore_errors=True)


def test_against_an_isolated_umbriel(isolated_umbriel):
    sections = sorted({o["path"].split(".", 1)[0].removesuffix("[]") for o in umbriel.schema_json()["options"]})
    assert umbriel.overrides(sections) == {}

    assert umbriel.set_override(("layout", "gap"), "12") == (True, "")
    assert umbriel.set_override(("input", "touchpad", "enabled"), "false") == (True, "")
    assert umbriel.set_override(("appearance", "title_bar", "font"), '"Inter 10"') == (True, "")
    ok, message = umbriel.set_override(("layout", "gap"), "99999")
    assert not ok and "out of range" in message
    start = time.monotonic()
    found = umbriel.overrides(sections)
    took = time.monotonic() - start
    assert found == {("layout", "gap"): 12, ("input", "touchpad", "enabled"): False,
                     ("appearance", "title_bar", "font"): "Inter 10"}
    assert took < 1.0, took

    assert umbriel.unset_override(("layout", "gap")) == (True, "")
    ok, message = umbriel.unset_override(("layout", "gap"))
    assert not ok and message == "no runtime override at layout.gap"
    assert ("layout", "gap") not in umbriel.overrides(sections)
    assert umbriel.unset_all_overrides() == (True, "")
    assert umbriel.overrides(sections) == {}


def test_saved_value_is_what_the_file_holds(tmp_path):
    from umbrielmod.config import TomlFile

    p = tmp_path / "config.toml"
    p.write_text("[layout]\ngap = 4\n")
    tf = TomlFile(p)
    tf.set(("layout", "gap"), 9)
    assert tf.saved(("layout", "gap")) == 4 and tf.get(("layout", "gap")) == 9
    assert tf.saved(("layout", "mode"), "none") == "none"
    tf.text = tf.as_string()  # what saving does
    assert tf.saved(("layout", "gap")) == 9


def test_untried_edits():
    from umbrielmod.runtime_overrides import untried

    assert untried({}, ("layout", "gap"), 9, 4)  # edited, not applied
    assert not untried({}, ("layout", "gap"), 4, 4)  # what the file holds
    assert not untried({("layout", "gap"): 9}, ("layout", "gap"), 9, 4)  # applied already
    assert untried({("layout", "gap"): 7}, ("layout", "gap"), 9, 4)  # another value is applied
    assert untried({}, ("general", "autostart"), ["a", "b"], ["a"])
