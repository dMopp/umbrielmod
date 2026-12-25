"""Entry point: `umbrielmod [-c config.toml]`."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__, i18n, settings, testdrive, umbriel  # noqa: E402
from .config import Config, default_config_path  # noqa: E402
from .context import AppContext  # noqa: E402
from .docs import Docs  # noqa: E402
from .i18n import _  # noqa: E402
from .schema import Schema  # noqa: E402

APP_ID = "io.github.umbrielmod"

# Oldest supported runtime: Adw.InlineViewSwitcher needs libadwaita 1.7,
# Gtk.CssProvider.load_from_string GTK 4.12 (Debian 13 ships both).
MIN_GTK = (4, 12)
MIN_ADW = (1, 7)


def _dotted(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def runtime_versions() -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """The GTK and libadwaita versions loaded at runtime."""
    gtk = (Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version())
    adw = (Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version())
    return gtk, adw


def version_problem(gtk: tuple[int, ...] | None = None, adw: tuple[int, ...] | None = None) -> str | None:
    """Explain why GTK or libadwaita is too old, or return None if both are new enough."""
    if gtk is None or adw is None:
        found_gtk, found_adw = runtime_versions()
        gtk = gtk or found_gtk
        adw = adw or found_adw
    problems = []
    if tuple(gtk[:2]) < MIN_GTK:
        problems.append(_("UmbrielMod needs GTK {required} or newer, but GTK {found} is installed.").format(
            required=_dotted(MIN_GTK), found=_dotted(gtk)))
    if tuple(adw[:2]) < MIN_ADW:
        problems.append(_("UmbrielMod needs libadwaita {required} or newer, but libadwaita {found} is installed.").format(
            required=_dotted(MIN_ADW), found=_dotted(adw)))
    if not problems:
        return None
    problems.append(_("Please update GTK 4 and libadwaita with your system's package manager."))
    return "\n".join(problems)


class App(Adw.Application):
    def __init__(self, config_path: Path, version_problem: str | None = None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.config_path = config_path
        self.version_problem = version_problem

    def do_activate(self):
        if i18n.current_language() == i18n.SOURCE_LANG and not getattr(self, "_lang_set", False):
            i18n.load(settings.get("language") or None)
        Gtk.Window.set_default_icon_name(APP_ID)
        # started by the test session itself (`umbriel -s`): only this first window, never inherited
        autostarted = os.environ.pop(testdrive.AUTOSTART_ENV, None) == "1"
        if self.version_problem:  # before anything that needs the newer API
            self._fatal(self.version_problem)
            return
        from .theme import Theme

        self.theme = Theme(Gdk.Display.get_default())
        try:  # started by a build's start script: its test session, edited for that build
            build = testdrive.session_build()
        except testdrive.TestDriveError as exc:
            self._fatal(str(exc))
            return
        # Test Drive: links in the home directory to start scripts of builds removed by hand
        testdrive.prune_home_links()
        config_path = self.config_path
        if build is not None:
            umbriel.enter_test_session(str(build.binary), str(build.session_config))
            config_path = build.config
        try:
            schema = Schema.load()
        except umbriel.UmbrielError as exc:
            self._fatal(_("Could not read the Umbriel schema:\n{error}\n\nIs `umbriel` installed and on PATH?").format(error=exc))
            return
        cfg = Config(config_path, test_build=build is not None)
        ctx = AppContext(cfg, schema, Docs.load(schema.revision))
        if build is not None:
            ctx.build = build
            # only read, as the configuration a new build gets a copy of; going back
            # to the system Umbriel is not possible from a test session
            ctx.system_config = self.config_path
        from .window import MainWindow

        try:
            win = MainWindow(self, ctx)
            win.present()
        except Exception as exc:  # a window that cannot be built must not vanish silently
            traceback.print_exc()
            self._fatal(str(exc))
            return
        if autostarted and build is not None:  # in front, even if an autostart program maps first
            threading.Thread(target=testdrive.focus_after_autostart, args=(APP_ID, os.getpid()),
                             name="focus-after-autostart", daemon=True).start()
        broken = next((f for f in cfg.files if f.error), None)
        if broken is not None:  # start anyway: the raw editor is where it gets fixed
            win.show_broken(broken)

    def _fatal(self, message: str):
        win = Adw.ApplicationWindow(application=self, title="UmbrielMod", default_width=520, default_height=260)
        status = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("UmbrielMod cannot start"),
                                description=GLib.markup_escape_text(message))
        win.set_content(status)
        win.present()


def main(argv: list[str] | None = None) -> int:
    i18n.load(settings.get("language") or None)
    parser = argparse.ArgumentParser(prog="umbrielmod", description=_("GTK4 configuration editor for Umbriel"))
    parser.add_argument("-c", "--config", type=Path, default=default_config_path(), help=_("path to config.toml"))
    parser.add_argument("--lang", help=_("interface language, e.g. en or de"))
    parser.add_argument("--version", action="version", version=f"umbrielmod {__version__}")
    args = parser.parse_args(argv)
    if args.lang:
        i18n.load(args.lang)
    problem = version_problem()
    if problem:
        print(f"umbrielmod: {problem}", file=sys.stderr)
    app = App(args.config, problem)
    app._lang_set = bool(args.lang)
    if not umbriel.available():
        print(_("umbrielmod: `umbriel` was not found on PATH"), file=sys.stderr)
    status = app.run([sys.argv[0]])
    return 1 if problem else status


if __name__ == "__main__":
    sys.exit(main())
