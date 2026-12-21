<div align="center">
  <img src="data/io.github.umbrielmod.svg" width="96" alt="">
  <h1>UmbrielMod</h1>

  **GTK4/libadwaita configuration editor for the [Umbriel](https://github.com/noctalia-dev/umbriel) Wayland compositor.**

  **[Website](https://dmopp.github.io/umbrielmod/) · [Installation](https://dmopp.github.io/umbrielmod/install/) · [Documentation](https://dmopp.github.io/umbrielmod/docs/)**

  [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
  [![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue?logo=python&logoColor=white)](https://python.org)
  [![GTK4](https://img.shields.io/badge/GTK-4%20%2B%20libadwaita-4A90D9?logo=gnome&logoColor=white)](https://gtk.org)
  [![Release](https://img.shields.io/github/v/release/dMopp/umbrielmod)](https://github.com/dMopp/umbrielmod/releases)
  [![CI](https://github.com/dMopp/umbrielmod/actions/workflows/ci.yml/badge.svg)](https://github.com/dMopp/umbrielmod/actions/workflows/ci.yml)
  [![Nix](https://github.com/dMopp/umbrielmod/actions/workflows/nix.yml/badge.svg)](https://github.com/dMopp/umbrielmod/actions/workflows/nix.yml)
  [![Discord](https://img.shields.io/badge/Discord-Join-5865F2?logo=discord&logoColor=white)](https://discord.gg/zHqg7uDzJZ)
</div>

Umbriel is configured with a single TOML file. UmbrielMod puts a native
interface on top of it — inspired by [NiriMod](https://github.com/srinivasr/nirimod) —
without taking the file away from you: comments, ordering and formatting survive
every edit.

Available in **English** and **German**; more languages can be added without
touching the code (see [Translations](#translations)).

<p align="center">
  <img src="media/live-preview.gif" width="680" alt="Live preview: Umbriel renders a border effect, a window effect and a window animation on a preview window">
  <br>
  <sub><b>Live preview</b> – the effect is rendered by Umbriel itself on a preview window, nothing in your config changes
  (<a href="media/live-preview.webm">WebM</a>)</sub>
</p>

## Screenshots

| | |
| --- | --- |
| ![Search](media/search.png) | ![Review changes](media/review-changes.png) |
| **Search** – every option by key, title or description, plus pages, keybinds and rules | **Review changes** – the diff of every file before it is written |
| ![Outputs](media/outputs.png) | ![Keybind editor](media/keybind-dialog.png) |
| **Outputs** – arrangement, modes and every output option, each with a (?) link to the docs | **Keybinds** – key capture, action picker from `umbriel msg --help`, conflict detection |
| ![Window rules](media/window-rules.png) | ![Shader catalogue](media/shader-catalog.png) |
| **Window rules** – only the keys a rule sets, more from a searchable list | **Shader catalogue** – community effects with previews, install with one click |
| ![Shader tuning](media/shader-tuning.png) | ![Shader constants](media/shader-tuning-constants.png) |
| **Tune a preset** – only the keys Umbriel supports, plus live preview | **Shader controls** – the GLSL constants the collection documents for fine-tuning |
| ![Global shortcuts](media/global-shortcuts.png) | ![Permissions](media/permissions.png) |
| **Global shortcuts** – chords for the shortcuts applications register, per application, with conflict check | **Permissions** – approved global shortcuts and input capture, revoked after a confirmation |

## Every option, straight from Umbriel

UmbrielMod does not hard-code a list of settings. At start-up it asks the
installed compositor for its schema (`umbriel config schema --json`) and builds
the pages from it, so **every option your Umbriel build accepts is editable** —
with the right control for its type, range, allowed values and default — and
options added in future Umbriel versions show up automatically.

Descriptions come from Umbriel's own documentation; a copy is bundled, and
*Menu → Update schema and descriptions* fetches the docs for the exact revision
you have installed. The round **(?)** button next to every option, group and
page opens the matching section of the
[Umbriel documentation](https://docs.noctalia.dev/umbriel/).

## Features

- **Search** (Ctrl+F) – finds any option by its key (`layout.gap`), title,
  section or description, plus pages, keybinds and window and layer rules, and
  jumps there. *Changed options only* shows just what differs from Umbriel's
  default, with a count per page.
- **Umbriel's findings in place** – the configuration is validated in the
  background; each warning or error of `umbriel config validate` appears at its
  option, rule or keybind, as a count in the sidebar and as a marked line in
  the raw editor. Options Umbriel only reads at start say *Takes effect after
  restarting Umbriel*.
- **Outputs** – drag-and-drop arrangement with edge snapping, modes from
  `umbriel outputs` (including *Highest refresh rate* and *Highest
  resolution*), scale, VRR, HDR and every other output key; with the
  keyboard, Tab selects an output and the arrow keys move it. After saving a
  change to how an output is driven (mode, scale, position, HDR, …), *Keep
  these display settings?* puts the old ones back after 15 seconds unless you
  confirm, so a black screen repairs itself.
- **Keybinds** – grouped by action category, search, conflict detection
  (modifier order and spelling are normalised, submaps respected), key capture
  that temporarily inhibits compositor shortcuts, action picker built from
  `umbriel msg --help` including argument hints.
- **Window rules, layer rules, workspaces, scratchpads, devices** – each entry
  shows only the keys it sets; add more from a searchable list, reorder or
  duplicate. *From open window* creates a rule for a running app (by app ID,
  title or both, with a preview of the regex), *From open layer* one for a
  bar, dock or launcher.
- **Effects & shaders** – browse the
  [community shader collection](https://github.com/noctalia-dev/community-umbriel-shaders)
  with previews, install effects (with their companion overlays and licence
  files), apply their activation examples and tune them: the preset keys
  Umbriel supports for that kind, the GLSL constants the collection documents,
  colour pickers for colour vectors, and a **live preview** rendered by Umbriel
  on a preview window. Catalogue entries that set anything besides effects
  (keybinds, autostart, …) or point outside the collection are not offered.
- **Global shortcuts and permissions** – chords for the shortcuts
  applications register through Umbriel 1.0, per application, with the
  keybind recorder and a check against keybinds, reserved chords and other
  shortcuts; the *Permissions* page lists and revokes approved global
  shortcuts and input-capture permissions of the running Umbriel.
- **Ready for Umbriel 1.0** – settings written as older Umbriel versions
  wrote them (`scroll_wheel_step`, `follows_mouse = true`, `button_icons`,
  `workspace-switch:2`, …) are found by Umbriel's validation and switched to
  the new names one by one or all at once, after showing the diff. Older
  Umbriel versions keep working: everything follows the schema the installed
  Umbriel reports.
- **Try before you save** – an option changed but not saved yet has *Try*,
  which applies the value to the running Umbriel without writing it. Values
  set at runtime (`umbriel config set`) show at their option with *Unset*.
- **Environment variables** – add, change and delete the variables of
  `[environment]` (they take effect after restarting Umbriel).
- **Accessible** – every icon button has a tooltip and a name for screen
  readers, status icons are named, and the outputs can be arranged with the
  keyboard.
- **Profiles** – save the configuration as a named profile, switch between
  profiles (diff first, validated, backed up, the state before kept as a
  profile), and export or import them as `.tar.gz`.
- **Raw editor** for every loaded file with search, undo/redo and a backup
  browser; with GtkSourceView 5 installed it highlights TOML and shows line
  numbers.
- **Test Drive (Danger Zone)** – build an upstream pull request, branch or commit
  of Umbriel with Nix or from source and try it on a copy of your
  configuration (hidden
  until turned on in the menu; see [below](#test-drive-danger-zone)).

## Configuration safety

- **Validated first.** The complete configuration – all `include`d files, with
  your pending changes applied – is checked with `umbriel config validate` on
  a scratch copy. Errors stop the save; warnings ask first.
- **Shown first.** Saving shows the diff of every file it will write (can be
  turned off; *Menu → Show changes*, Ctrl+Shift+D, shows it any time). Restoring
  a backup shows what it changes, too.
- **Backed up.** Files are replaced atomically; the previous version goes to
  `~/.local/state/umbrielmod/backups/` (50 per file).
- **Nothing lost.** Without a `~/.config/umbriel/config.toml`, UmbrielMod
  starts from the file Umbriel falls back to (`/etc/xdg`, then the packaged
  one), so the first save keeps those defaults. A file with a TOML syntax error
  is never overwritten, and edits made elsewhere (scripts, your editor) are
  detected and reloaded.
- **Includes respected.** Values from included files (colours Noctalia manages
  in `noctalia.toml`, say) are shown read-only with *Set in noctalia.toml*:
  *Edit* opens the line in the raw editor, *Set here* copies the value into the
  main file. As in Umbriel, the main file wins.
- **Or edited in place.** *Unlock* (or *Menu → Configuration files*) turns on
  *Edit in UmbrielMod* for an included file, such as your own `keybinds.toml`:
  its values are then changed in that file, and new keybinds, rules and outputs
  go to the file that already has them (*New entries in* changes that). *Split
  into files* moves sections of `config.toml` into such files without changing
  what Umbriel reads.

Umbriel watches its config, so saved changes apply at once – except the few
options marked as needing a restart.

## Test Drive (Danger Zone)

Try an unreleased Umbriel – a pull request, branch or commit – next to your
installed one. Turn the page on with *Menu → Show Test Drive (Danger Zone)*. It
builds with Nix with flakes where Nix is installed, and from source on Arch
Linux, Fedora, openSUSE Tumbleweed/Slowroll, Debian 13 (Trixie) or newer and
Ubuntu 26.04 or newer; where both work, you choose.

- **Danger zone.** The page says so in red at the top: it builds code that
  nobody has checked for you and runs it as your user; builds, copies and
  sessions are kept apart as well as possible, but that cannot rule out
  damage. The first build of each pull request, branch or commit needs the
  tick *I understand the risk* (remembered per source); until then *Build…*
  stays locked.
- **Pinned and built.** The ref is pinned to its full commit SHA and built
  in the background, with its log and *Cancel*. With Nix, `nix build
  --out-link` keeps the build from garbage collection until you remove it.
  Building and starting it runs that author's code with your user rights.
- **From source, without root.** UmbrielMod fetches exactly that commit (one
  shared clone without file contents, `git archive` per build), reads the
  build dependencies and their versions from its `meson.build` and checks
  them with `pkg-config` before anything is compiled. What is missing is
  listed with the command for pacman, dnf, zypper or apt; *Install and build*
  installs it with pkexec, only when you choose it. Meson then builds and
  installs Umbriel into the build's own prefix in your home directory (about
  10 MB); the object directory is removed afterwards, the log is kept.
- **Debian and Ubuntu.** Debian testing/unstable and Ubuntu 26.10 have
  everything in their own repositories. Debian 13 and Ubuntu 26.04 lack
  wlroots 0.20 (Debian 13 also newer libinput, libdrm and more): there the
  packages come from the NickH APT repository that
  [Umbriel's installation guide](https://docs.noctalia.dev/umbriel/installation/)
  sets up, and UmbrielMod installs from its backports suite
  (`apt-get install -t trixie-backports …`). UmbrielMod never adds a
  repository itself: before installing it asks apt which versions it would
  get, and if one is too old for the commit, it installs nothing and points
  to that guide.
- **Kept up to date.** A build says when its pull request or branch got new
  commits, was merged (and into which branch) or was closed. *Build new
  state…* asks to build the new head right away; afterwards UmbrielMod offers
  to remove the older build.
- **On a copy.** Each build gets a writable copy of your whole configuration
  directory, without what is never configuration (version control, caches,
  backups, `nix build` out-links, UmbrielMod's own data). A directory holding
  far more than a configuration (over 5,000 files or 100 MB, such as your home
  directory) is refused. *Check configuration* validates the copy with the
  build; *Edit for this build* edits it with the build's options (*Try* and
  live previews are off meanwhile).
- **Started by you.** UmbrielMod never starts a build. Each build has a
  start script, linked into your home directory after a successful build as
  `~/umbriel-pr-947.sh` (`~/umbriel-<branch>.sh`, `~/umbriel-<sha7>.sh`); from
  a free text console (e.g. Ctrl+Alt+F3) run the path the page shows. The
  link goes when the build is removed (a newer build of the same pull request
  takes it over), and links whose build was deleted by hand are cleaned up
  when UmbrielMod starts. A file of that name that UmbrielMod did not make is
  never replaced; the page then shows the full path, such as
  `~/.local/share/umbrielmod/builds/pr-947-8288835/start`. It starts the
  build's `umbriel` on the copy with its own state, log and D-Bus session.
  `start-umbriel` is not used: on systemd it starts the installed
  `umbriel.service` and ignores `-c`.
- **On the login screen.** Outside NixOS, *Add to the login screen…* writes
  `/usr/share/wayland-sessions/umbriel-test-<uid>-<id>.desktop` with pkexec, named
  e.g. “Umbriel (test: PR #753 1a2b3c4)”. It runs the same start script, so
  the copy, the autostart choice and UmbrielMod come along. Your default
  session and Umbriel's own `umbriel.desktop` are never touched. Removing the
  build removes its entry; entries whose build is gone are listed with
  *Remove…*. On NixOS the page shows a snippet for your configuration
  instead.
- **Quiet autostart.** The programs your configuration autostarts each get a
  switch on the build, all off at first, so the session you left keeps running
  undisturbed. The copy keeps the full list; the choice only changes what the
  test session starts.
- **UmbrielMod comes along.** The test session opens UmbrielMod on the copy
  with the build's options, focused and in front. There, previews, *Try* and
  the display-settings check act on the build itself; log out to get back.
  It is always the UmbrielMod that wrote the start script, also when you open
  it from a launcher in the session, never an older one on `PATH`. If that
  one is gone (a `nix run` collected by the garbage collector), the script
  says so and starts nothing.
- **Removed cleanly.** *Remove* deletes the build and its login-screen
  entry; with Nix, the next garbage collection frees it. Builds live in
  `~/.local/share/umbrielmod/builds/` (the shared clone in `builds/src`).

## Looks like Noctalia

UmbrielMod follows the [Noctalia](https://github.com/noctalia-dev/noctalia)
shell: colours come from the active Noctalia palette
(`~/.config/gtk-4.0/noctalia.css`) and follow wallpaper changes live, radii and
spacing follow Noctalia's style tokens, and sidebar icons use its bundled
Tabler icon font. Without Noctalia the regular libadwaita look is used.

## Installation

### Installer

```bash
curl -fsSL https://github.com/dMopp/umbrielmod/releases/latest/download/install.sh | bash
```

Without curl, `wget -qO- https://github.com/dMopp/umbrielmod/releases/latest/download/install.sh | bash`
does the same. Both always fetch the newest release: its installer is attached to every
[release](https://github.com/dMopp/umbrielmod/releases/latest) from the signed
tag. A specific version: `… | bash -s -- --version X.Y.Z`.

The installer is loaded from a release tag, not from the development branch.
It checks for Python, PyGObject, pycairo, GTK 4, libadwaita and git, offers to
install missing ones (and the optional GtkSourceView 5) with apt, pacman, dnf,
zypper, emerge or xbps – only after you agree – and installs the release into
an isolated [uv](https://docs.astral.sh/uv/) environment in
`~/.local/share/umbrielmod`, with `umbrielmod` in `~/.local/bin`, a desktop
entry and AppStream metadata.

Options: `--install` (non-interactive, answers "no"), `--yes` (agree to
installing system packages with sudo and uv from astral.sh), `--version X.Y.Z`,
`--skip-deps`, `--uninstall`, and `--branch main` to follow the development
branch instead of releases (**unsigned** builds; each update asks after a
warning).

#### Checking the release first

Every release tag from 0.6.1 on is signed with the maintainer's SSH key
(fingerprint `SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY`, also listed
as signing key on [GitHub](https://api.github.com/users/dMopp/ssh_signing_keys),
which shows the tags as *Verified*). To check a tag before running anything
from it:

```bash
git clone --quiet --depth 1 --branch v0.9.2 https://github.com/dMopp/umbrielmod.git umbrielmod-v0.9.2   # the newest release
cd umbrielmod-v0.9.2
git -c gpg.ssh.allowedSignersFile=data/allowed_signers verify-tag v0.9.2
# → Good "git" signature for … with ED25519 key SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY
bash install.sh --version 0.9.2
```

Compare the fingerprint in the output with the one above – `data/allowed_signers`
comes from the tag itself, so only the fingerprint tells you who signed it.

### NixOS

The installer does not apply to NixOS; use the flake.

**Binary cache (recommended).** Builds of `main` and of every release for x86_64-linux are in
[umbrielmod.cachix.org](https://umbrielmod.cachix.org), so nothing has to be
compiled or tested locally. On NixOS, add it to your system configuration:

```nix
nix.settings = {
  extra-substituters = [ "https://umbrielmod.cachix.org" ];
  extra-trusted-public-keys = [ "umbrielmod.cachix.org-1:WMTTmNJ7smWSSSuYC3l/J760gSsqRrAzBpF+BenWFJU=" ];
};
```

Switch once with this before adding the package – settings from the same
switch only apply to the next build. With Nix on another distribution, put
the same two settings into `/etc/nix/nix.conf` or run `cachix use umbrielmod`.
The flake's own cache prompt in `nix run` only works for trusted users (on
NixOS by default only root), and a system flake ignores the `nixConfig` of its
inputs, so set the cache up once as above.

The flake builds a wrapped package with GTK 4, libadwaita, GtkSourceView 5
and git, plus desktop entry, icon and AppStream metadata:

```bash
nix run github:dMopp/umbrielmod            # try it
nix profile add github:dMopp/umbrielmod
```

or in a flake-based configuration:

```nix
inputs.umbrielmod.url = "github:dMopp/umbrielmod/cachix";
# no inputs.umbrielmod.inputs.nixpkgs.follows: the cache holds builds
# against the flake's own locked nixpkgs, with yours it builds locally
# …
environment.systemPackages = [ inputs.umbrielmod.packages.${pkgs.stdenv.hostPlatform.system}.default ];
```

The `cachix` branch points at the newest release once its build is in the
cache, so this input only moves on releases, never on every commit to `main`
(`github:dMopp/umbrielmod` follows `main`, for testing).

An overlay is available as `umbrielmod.overlays.default`. `umbriel` still has
to be on `PATH`, and Noctalia's icon font is found through `XDG_DATA_DIRS` or
next to the `noctalia` binary.

A `config.toml` generated by Home Manager or hjem (`programs.umbriel.settings`)
is a read-only link into the Nix store. On saving, UmbrielMod offers to replace
the link with a writable copy (after a backup; the Nix store is not touched).
Home Manager or hjem may then complain about the copy or put the link back on
the next switch, dropping your edits – carry the settings you want to keep over
to your Nix configuration.

### Arch Linux

A PKGBUILD lies in [`packaging/aur`](packaging/aur); the package is not in the
AUR yet. It builds the newest release tag and checks the tag's SSH signature
first (makepkg itself only verifies GnuPG signatures). `umbriel` comes from the
AUR (`umbriel-git`); install it first.

```bash
git clone https://github.com/dMopp/umbrielmod
cd umbrielmod/packaging/aur
makepkg -si
```

Other distribution packages can use the AppStream metadata
[`data/io.github.umbrielmod.metainfo.xml`](data/io.github.umbrielmod.metainfo.xml)
(install it to `/usr/share/metainfo`) next to the desktop entry and the icon.

### From source

```bash
git clone https://github.com/dMopp/umbrielmod
cd umbrielmod
uv venv --system-site-packages   # PyGObject/GTK come from the system
uv sync
uv run umbrielmod                # or: uv run umbrielmod -c /path/to/config.toml
```

Tests, the Nix dev shell and how releases are made:
[CONTRIBUTING.md](CONTRIBUTING.md).

### Requirements

- Umbriel on `PATH` (for the schema, validation and live preview)
- Umbriel 1.0 is supported, and older versions keep working: pages, options
  and checks follow the schema of the installed Umbriel
- Any distribution Umbriel is packaged for works: Arch, Fedora, openSUSE
  Tumbleweed/Slowroll, Debian Trixie or newer, Ubuntu 26.04 or newer, NixOS
- Python 3.12+, PyGObject with pycairo, GTK ≥ 4.12, libadwaita ≥ 1.7
  (UmbrielMod checks this at start and explains what is missing)
- git (for the shader catalogue, the docs update and the update check)
- Optional: GtkSourceView 5 with its GObject introspection data, for syntax
  highlighting and line numbers in the raw editor (Debian/Ubuntu
  `gir1.2-gtksource-5`, Arch, Fedora and Void `gtksourceview5`, openSUSE
  `typelib-1_0-GtkSource-5`, Gentoo `gui-libs/gtksourceview:5`)

## Updates

UmbrielMod looks for a newer [release](https://github.com/dMopp/umbrielmod/releases)
on start and every six hours – one `git ls-remote`, no start-up delay, release
tags only – and shows *Update vX.Y.Z available*. Nothing is installed until you
click:

| Installed with | Update |
| --- | --- |
| the installer | **Install** in the app: it checks the tag's signature against the keys of the installed version, refuses unsigned or foreign-signed releases, runs the new installer and offers a restart |
| Nix flake (NixOS) | in the folder of your system flake: `nix flake update umbrielmod`, then `sudo nixos-rebuild switch --flake .` |
| Nix flake (Home Manager on its own) | `nix flake update umbrielmod`, then `home-manager switch --flake .` |
| `nix profile` | `nix profile upgrade umbrielmod` |
| the PKGBUILD | `git pull` in your clone, then `makepkg -si` in `packaging/aur` |
| pipx / uv / pip | `pipx install --force "git+https://github.com/dMopp/umbrielmod.git@vX.Y.Z"` (or `uv tool install --force …`, `pip install --upgrade …`) |
| a source checkout | `git pull` – no hint |

For package installations, **How to update?** in the app lists these commands
to copy. Turn the checks off under *Menu → Check for updates automatically*,
check by hand with *Menu → Check for updates*, or set `UMBRIELMOD_NO_UPDATE=1`.
The flake follows `main`, so a build made between two releases already carries
the next version number and is only told about a newer release.

What changed between versions: [CHANGELOG.md](CHANGELOG.md).

## Translations

Translations are plain gettext `.po` files, read at runtime without a compile
step, so they can be edited with Poedit, Weblate or any text editor. Your own
files go to `~/.local/share/umbrielmod/locale/` and override the shipped ones
entry by entry, so a single corrected string is enough. The language follows
*Menu → Language*, `--lang`, `$UMBRIELMOD_LANG` or the usual
`LANGUAGE`/`LC_ALL`/`LANG` variables. **[docs/TRANSLATING.md](docs/TRANSLATING.md)** walks through adding
a language step by step.

## Contributing

Pull requests target `main`; see [CONTRIBUTING.md](CONTRIBUTING.md) for the
development setup, the changelog convention and how releases are made.

## Licence

MIT. Shaders installed from the community collection keep their own licences;
UmbrielMod copies each effect's licence file next to it.

*UmbrielMod is an independent project and not affiliated with the Umbriel or Noctalia teams.*

<sub>Developed with the help of Claude (Anthropic).</sub>
