# Changelog

All notable changes to UmbrielMod are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) – while the version is `0.x`, minor
releases may change behaviour.

Pull requests add their entry under **Unreleased**; `tools/release.sh` turns
that section into the next version.

## [Unreleased]

## [1.1.1] - 2026-12-28

### Fixed

- Clicking an output in the arrangement only selects it. Before, a click counted
  as a move: it wrote the positions into the configuration and reported
  *Positions updated – not saved yet*.
- The name of the selected output is readable again; since 1.1.0 it had the
  colour of the area behind it.
- *Transform* of an output and four other entries no longer show a description
  that belongs to something else in Umbriel's documentation. (Descriptions
  fetched before with *Update schema and descriptions* are corrected the next
  time you use it.)

## [1.1.0] - 2026-12-27

### Changed

- The options most people look for come first in their group, such as scale and
  position of an output, the keyboard layout or the layout mode; the others
  follow alphabetically as before.
- A number or switch that is not set and whose default Umbriel does not report no
  longer shows a made-up value (*Duration ms: 1*, *Natural scroll: off*). The row
  says it is not set, and *Set* gives it a value; before, the smallest number and
  *off* could not be set directly. Empty text fields say *Not set*, too.
- *Changed only* next to the search has a filter icon; the pencil means *Edit*
  everywhere else.
- The arrangement of the outputs is drawn in the accent colour of your palette.

### Fixed

- Effects included from outside the configuration directory, such as community
  effects in the Nix store, are no longer reported with *cannot read shader
  file '/tmp/umbrielmod-…'*, and the Test Drive finds their shaders. The same
  goes for colour profiles named relative to such a file.
- Windows tiled to less than about 870 pixels wide no longer cut off the right side
  with the window buttons: the sidebar folds away earlier, and a page with wide
  rows no longer widens all the others.
- Descriptions from Umbriel's documentation no longer show Markdown backticks,
  references that lead nowhere (*See Dialogs.*) or a sentence that breaks off
  before a list.
- The (?) buttons are round again, and *Save* and *Apply* have the same margins
  as the buttons next to them.

## [1.0.3] - 2026-12-25

### Fixed

- A text that another program saves in the moment between the backup and the
  replacement of a file is backed up too. (File systems that cannot exchange two
  files keep the gap.)
- Saving only a shader no longer rewrites the main file, and no longer asks
  whether to overwrite it when another program has changed it. It works with a
  read-only main file, too, such as a link to the Nix store.
- Profiles: when loading one fails halfway, files that another program has
  changed since are left as they are and named, not overwritten or deleted.
- A backup just made is no longer deleted when 50 others carry a later time
  because the clock was set back.
- An update that fails after the new dependencies were installed puts back those
  of the installed version, too.

## [1.0.2] - 2026-12-25

### Security

- Community effects whose `effect.toml` UmbrielMod cannot read are refused.
  Before, such a file passed the check for settings an effect must not have
  (autostart, key bindings), although Umbriel may still read it, for example
  when it starts with a byte order mark.

### Fixed

- `install.sh`: uninstalling, and installing over the data directory of a
  packaged UmbrielMod, deleted the saved profiles and the builds of the Test
  Drive. Both are kept now, like your own translations.
- Display settings: when nobody answers "Keep these display settings?", the
  previous settings are saved without showing the changes first. That dialog is
  on by default and waited for an answer on a screen that may be black.
- Installing, updating or uninstalling a community effect while editing for a
  test build changed the effects of the real configuration. A test build has its
  own now, next to its copy of the configuration.
- Updating a community effect keeps the preset settings you changed (padding,
  speed, palette, light …). An edited `effect.toml` is also kept as
  `effect.toml.local`.
- Renaming a key binding or environment variable removed it, and adding one
  failed, when the table is split over the file (`[keybinds]`, another section,
  then `[keybinds."Mod+P"]`) or written as `environment.NAME` at the top level.
- Undo no longer takes back what another program changed in a file meanwhile.
- Unsaved changes in an included file are kept when the file drops out of the
  include list, and come back when it is included again.
- Deleting or moving a rule takes the comment above it along, and leaves the
  comments of its neighbours alone.
- "Overwrite" counts only for the change it was asked about: if a file changes
  on disk again before it is written, UmbrielMod asks again.
- "Keep these display settings?" is also asked when saving while closing the
  window, after loading a profile, and after an undo made on another page.
  Closing the window without an answer restores the previous settings. An open
  effect preview ends first, as Umbriel does not use the saved settings during it.
- Output modes are written with their exact refresh rate (`1920x1080@59.94`).
  The rounded `@60` made Umbriel choose the 60 Hz mode if the output has both.
- Key bindings: recording keeps the submap a binding applies in, and records
  the modifier set as `general.mod_key` (not always Super) as `Mod`.
- Key bindings: a binding that only acts on release can be edited without
  giving it another action.
- Key bindings: conflicts are looked for within the submap a binding applies in
  (`submap[resize],Mod+H`), not by the submap it switches to.
- "Add option" adds the option that was picked: choosing `output` for a rule
  added `home_output`.
- Lists that are not set show their default, and adding an entry extends it
  instead of replacing it.
- Two messages failed with an error instead of being shown: an invalid name of
  an environment variable, and an output mode set in a locked file.
- Profiles: going back works when the profile loaded in between includes other
  files.
- Profiles: one that could not be loaded again (a file over 1 MiB or with a
  name not ending in `.toml`) is refused when saving, instead of replacing a
  good one.
- Updating the documentation keeps the descriptions that come from Umbriel's
  example configuration, and drops pages a version no longer has.
- Test Drive: a build whose source is still being fetched is no longer shown as
  failed, and cannot be removed meanwhile.
- Test Drive: "Cancel build" no longer marks a build that has just finished as
  failed.
- Test Drive: the session entry for NixOS starts only the chosen autostart
  programs, and UmbrielMod in that session edits the test build's configuration.
- Test Drive: saving no longer switches autostart programs back on that were
  switched off on the page.
- Effects: cancelling an update keeps other unsaved changes. An update while a
  shader or preset has unsaved changes is no longer undone by them: preset
  settings are taken over, shader text is kept as `shader.glsl.local`.
- Effect preview: when loading a shown preview again fails, its file stays, so
  Umbriel can be switched back to your configuration.
- Saving keeps the line ends (`\r\n`) and the byte order mark of a file, and a
  file with a byte order mark can be edited. New files get the usual
  permissions instead of being readable by you only.
- A file that another program saved in an encoding other than UTF-8 is reported
  as changed before it is overwritten.
- Profiles: a profile brings back an optional include that is missing, and one
  that cannot be read is listed as broken instead of causing an error.
- Updating: the update goes to the installation that is running, also when
  `XDG_DATA_HOME` has changed; one that fails puts the installed version back; a
  release refused for its signature can be installed once it is corrected.
- `install.sh` says when it cannot reach the server instead of ending silently.
- While the changes are shown before saving, undo, redo and reload no longer
  change what "Save" writes.
- "Discard" when switching to a test build that cannot be read keeps the edits
  instead of showing values that are gone.
- A colour or a list with a value of a wrong type in the configuration no longer
  breaks the page; it is shown as it is written.
- Test Drive: fetching the source can be cancelled; news about a pull request
  stay shown; "Build again" leaves the source you looked up alone.
- Uninstalling an effect names the installed effects that need it.
- A second UmbrielMod, or changing the language, no longer ends a live preview.

## [1.0.1] - 2026-12-24

### Fixed

- PKGBUILD: `makepkg` in a folder that had already built an earlier release
  stopped in `package()` with `FileExistsError: File already exists: …/usr/bin/umbrielmod`,
  because the earlier release's wheel was installed as well. Only the wheel of
  the version being built is installed now.

## [1.0.0] - 2026-12-21

### Highlights

**Umbriel Test Drive – try Umbriel pull requests before they are merged.**
Enter a pull request number, a branch or a commit of Umbriel, tick *I
understand the risk*, and UmbrielMod builds it next to your installed Umbriel
– with Nix, or from source on Arch Linux, Fedora and openSUSE and, new in
this release, on Debian and Ubuntu. The build runs on a copy of your
configuration in a session of its own: pick it on the login screen, or type
the short command the page shows, such as `~/umbriel-pr-947.sh`, on a text
console (Ctrl+Alt+F3). Your configuration, your session and the installed
Umbriel stay untouched, and *Remove* takes the build away again.

> [!WARNING]
> **Danger zone.** A test build is code nobody has checked for you, and it
> runs with your user rights. Builds are kept apart as well as possible, but
> that cannot rule out damage – only build what you trust.

![Test Drive: a pull request number is entered, the risk is confirmed, the build runs, and the page shows the start command ~/umbriel-pr-947.sh](https://raw.githubusercontent.com/dMopp/umbrielmod/main/media/test-drive.gif)

How it works, step by step: [Test Drive documentation](https://dmopp.github.io/umbrielmod/docs/test-drive/).

Also new:

- **Profiles** – save the configuration as named profiles and switch between
  them (diff first, validated, backed up), export and import them.
- **Environment variables** – `[environment]` gets its own editor on the
  *General* page.
- **Accessibility** – every icon button is named for screen readers, and the
  outputs can be arranged with the keyboard.

### Added

- **Umbriel Test Drive on Debian and Ubuntu** (phase 3): source builds on
  Debian 13 (Trixie) or newer and Ubuntu 26.04 or newer, with the same
  dependency check, private prefix, start script and login-screen entry as on
  Arch, Fedora and openSUSE. Missing build dependencies are mapped to their
  Debian packages and installed with `apt-get` through pkexec. Before
  installing, UmbrielMod asks apt which versions it would get: if one is too
  old for the commit (Debian 13 and Ubuntu 26.04 without the NickH APT
  repository from Umbriel's installation guide, which provides wlroots 0.20),
  nothing is installed and the dialog points to that guide. Where a
  `<codename>-backports` suite is configured, packages come from it
  (`apt-get install -t trixie-backports`). `tools/source-build-check.sh`
  covers Debian forky/sid/trixie and Ubuntu 26.04/26.10.
- **Short start command:** after a successful build its start script is
  linked into the home directory as `~/umbriel-pr-1234.sh`,
  `~/umbriel-<branch>.sh` or `~/umbriel-<sha7>.sh`, and the page shows that
  path to type on a TTY. The link is removed with the build; links whose
  build was deleted by hand are cleaned up at start; builds made before get
  their link where the name is free. A file of that name that UmbrielMod did
  not make is never replaced (the page shows the full path).
- **Profiles:** *Menu → Profiles…* keeps named states of the configuration –
  the main file and the included files you edit in UmbrielMod, as saved – to
  switch between. Loading a profile always shows the diff first (also with the
  review before saving turned off), asks about unsaved changes (save, discard
  or cancel), validates with `umbriel config validate` like saving, backs up
  every file it writes and writes atomically. The state before is kept as an
  automatic profile (the last 5), the way back. A profile only writes the
  main file and included files you edit in UmbrielMod, or creates new files in
  the configuration directory (which are then unlocked); locked files such as
  `noctalia.toml` and files the profile does not know are left alone. A
  read-only link (Home Manager, the Nix store) can be replaced by an own copy
  first, as when saving.
- **Profile import and export** as `.umbrielmod-profile.tar.gz` or a folder
  with `profile.toml`. Imports are checked before anything is stored: only
  regular TOML files below `files/`, no links, no absolute or `..` paths, at
  most 64 files and 8 MiB unpacked (counted while reading, headers included),
  matching SHA-256 checksums. Imported profiles are marked, and
  loading one says that a configuration can start programs.
- **Accessibility:** every icon-only button has a tooltip and a name screen
  readers announce (with what it acts on, e.g. *Delete entry 2*, *Uninstall
  glitch*); decorative icons are hidden from them, status icons (warning,
  conflict, installed, active) are named. The raw editor's ✓/✗ status is
  spoken as *Valid* or the error.
- **Outputs with the keyboard:** the arrangement can be focused; Tab and
  Shift+Tab select an output, the arrow keys move it by 10 pixels (with Shift
  by 100). The selected output is outlined, a focus ring shows keyboard focus,
  and its name and position are announced.
- **Environment variables:** `[environment]` has its own group on the
  *General* page – add, change and delete variables (values are text,
  names are checked; to rename one, delete it and add it anew); it says that
  changes take effect after restarting Umbriel.
- Dialogs with a single field focus it, *Enter* saves the keybind and global
  shortcut dialogs.

### Changed

- **README, website and screenshots:** the README is shorter – the live
  preview, a short tour and the Test Drive as GIFs instead of a table of
  screenshots, which moved to the website gallery; the Test Drive section
  explains what it is for, the steps, what happens on each distribution and
  how isolated it is. Every screenshot is new (dark, example configuration),
  with new ones of the Test Drive, profiles, environment variables and
  splitting into files; the live preview GIF is 2.6 MB instead of 6 MB.
- **Test Drive (Danger Zone):** the page, its sidebar entry and menu item
  are now called *Test Drive (Danger Zone)*, and the page opens with a red
  warning: code from pull requests, branches and commits is built and runs as
  your user, kept apart only as well as possible. The first build of each
  pull request, branch or commit needs the tick *I understand the risk*
  (remembered per source, `test_drive_risk_accepted` in `settings.json`);
  *Build…* stays locked until then.
- **Toasts no longer pile up:** the same message again restarts the one
  shown, a new message replaces the previous one; a message with a button
  (such as *Details* after saving) is not pushed out by plain messages.
- **Same order of row buttons everywhere:** in expandable rows (map entries,
  list options, rule entries) the buttons now follow the same order as in
  plain rows – hints and source first, the row's own action (reset, delete,
  move, duplicate) last.
- Dialogs with details, findings or lists (errors, confirmations, the rule
  match dialog, the shader overwrite question) are wider.

### Fixed

- `[environment]` was not shown anywhere: Umbriel's schema reports it as a
  table of `<name>` entries rather than as a map, so UmbrielMod skipped it.
- Rule regexes (`match.app_id`, `match.title`, …) showed doubled backslashes
  (`^org\\.gnome$` instead of `^org\.gnome$`); they are now shown and edited
  as typed and saved correctly escaped, as literal strings where possible.
- The mode and other choice lists cut long labels off (*5120×2160 @ 165 Hz
  (b…*); labels are shown in full.
- The GTK smoke tests gave their child processes no `XDG_DATA_HOME` of their
  own.
- Tests ran with the real `HOME`: every test, and the GTK smoke tests' child
  processes, now get a home directory of their own below the test's
  temporary directory.
- Three tests undid that isolation with `monkeypatch.undo()`: a Test Drive
  test cached a schema in the real `~/.cache/umbrielmod` on every run, and two
  validation tests ran without their own home directory and without the
  stand-ins for `pkexec` and `sudo`. They now put back only what they need.

## [0.9.2] - 2026-12-21

### Fixed

- **`makepkg` in `packaging/aur` failed** with "Repository
  'https://dmopp.github.io/umbrielmod/.git/' not found": since 0.9.0 the
  PKGBUILD's `url` is the website, and its `source` was built from `url`. The
  source is now the GitHub repository again; a test expands the PKGBUILD's
  `source` with bash as makepkg does (`.SRCINFO` was right all along).

## [0.9.1] - 2026-12-21

### Added

- **`cachix` branch for NixOS:** once a signed release is built and in
  umbrielmod.cachix.org, CI moves the branch `cachix` to it. A flake input on
  `github:dMopp/umbrielmod/cachix` only changes with releases and always finds
  its build in the cache; `main` (and its weekly `flake.lock` updates) is for
  testing. The README's NixOS example uses it.

### Changed

- **Nix installation docs:** README and website lead with the binary cache
  umbrielmod.cachix.org (`nix.settings` on NixOS, `nix.conf` or
  `cachix use umbrielmod` elsewhere) and explain why the flake's own cache
  prompt is not enough and why `inputs.nixpkgs.follows` turns the cache off.
- **Install with wget:** README and website show
  `wget -qO- https://github.com/dMopp/umbrielmod/releases/latest/download/install.sh | bash`
  for systems without curl.

### Fixed

- **Install command in fish:** the one-line installer kept the version in a
  shell variable (`v=…`), which fish does not set, so the URL lost its version
  and `bash` ran GitHub's "404: Not Found" page. The command is now
  `curl -fsSL https://github.com/dMopp/umbrielmod/releases/latest/download/install.sh | bash`:
  no version, any shell, and `curl -f` stops on HTTP errors. The release
  workflow attaches `install.sh` from the signed tag to every release, from
  this version on: releases are immutable once published, so it is part of
  creating the release and older releases cannot get it. The signature check
  needs no shell variable either and runs in every shell.

## [0.9.0] - 2026-12-16

### Added

- **Edit included files** ([#63](https://github.com/dMopp/umbrielmod/issues/63)):
  *Menu → Configuration files* (or *Unlock* on a locked row) turns on *Edit in
  UmbrielMod* for an included file. Every page then changes a value in the file
  Umbriel takes it from, with undo, the review of changes, backups and
  validation as for the main file. The choice is remembered per file; files that
  cannot be written (in the Nix store, read-only, not valid TOML) stay locked
  and say why. Included files are still read-only until you turn it on.
- **New entries go where their section is:** a new keybind, rule, output or
  map entry is written to the unlocked file that already has that section;
  *New entries in* on the page shows the file and changes it.
- **Split into files** moves sections of `config.toml` into files of their own
  (`keybinds.toml`, `outputs.toml`, `rules.toml`, `appearance.toml`, …, names
  editable) and adds them to `include.files`, keeping comments and formatting.
  It shows the diff first, leaves the configuration Umbriel reads unchanged and
  can be undone.

### Fixed

- A rule from the main file could be shown as locked because an included file
  had a rule at the same position.

## [0.8.1] - 2026-12-15

### Added

- **Project website** at [dmopp.github.io/umbrielmod](https://dmopp.github.io/umbrielmod/):
  an overview with the screenshots, installation and downloads, and
  documentation for using UmbrielMod, the Umbriel Test Drive, Umbriel 1.0 and
  updates with signature checks. It is built with Hugo from `website/`, reuses
  the pictures in `media/` and reads the version from the package. A new
  *Pages* workflow builds and checks it on every pull request that touches it
  (links under the `/umbrielmod/` prefix, Content-Security-Policy rules, the
  W3C HTML checker) and publishes it from `main`; locally,
  `nix develop .#website -c tools/website.py check` does the same and `serve`
  shows it. The README, `pyproject.toml`, the AppStream metadata, the About
  dialog, the flake and the PKGBUILD link to it.

### Changed

- The Nix flake builds with nixpkgs of 2026-12-09 (was 2026-12-01); ruff
  0.17.7 for the lint check (a loop variable in `config.py` no longer shadows
  the `copy` module, F402).
- The list of options that need a restart (`umbrielmod/restart.py`) cites the
  places in Umbriel's code that read them only at startup, instead of
  Umbriel's maintainer notes under `docs/design/`, which Umbriel removed
  (noctalia-dev/umbriel#1199). The list itself is unchanged.

## [0.8.0] - 2026-12-09

### Added

- **Umbriel 1.0: settings older versions spelled differently are switched.**
  Umbriel 1.0 renamed, moved or removed several settings and ignores the old
  spellings. Each such finding gets *Switch to …* at its row or under
  *Problems Umbriel reports* (one undo step, comments and order kept, written
  when saving), and a banner *N settings use names from older Umbriel
  versions – Switch all* shows the diff of every file first. The table
  (`umbrielmod/migrate.py`) names the Umbriel commit of each change:
  `input.mouse.scroll_wheel_step` → `layout.scrolling.scroll_step`,
  `follows_mouse` true/false → `"sloppy"`/`"off"`, `button_icons` and
  `button_icons_on_hover` → `button_glyph`, title bar mode `"auto"` → `"on"`,
  layout `"floating"` → `"stacking"`, `input.window_snapping` →
  `layout.stacking.drop_zones`, the removed `wait_for_redraw`,
  `animation.scratchpad.{scale,maximize,fullscreen}` and
  `general.scratchpad_modal`, and keybind and hot-corner actions written
  `name:arg` (`workspace-switch:2` → `workspace-switch --index 2`,
  `window-snap` → `window-set-region`, …). Only what the running Umbriel's
  schema and actions confirm is offered; files UmbrielMod cannot write are
  only shown. A rule whose match has an unknown key says that Umbriel drops
  the whole rule, and options whose default changed in 1.0 (dimming of
  unfocused windows, blur passes) say so while the configuration leaves them
  unset.
- **Global shortcuts page.** `[global_shortcuts."<application>"]` has a page
  of its own (shown when Umbriel's schema has the section): one group per
  application with what the running Umbriel reports (`umbriel
  global-shortcuts --json`: running or remembered, the chord, conflicts,
  pending approval) and the overrides of the configuration. A chord is set,
  disabled or removed in a dialog with the key recorder of the Keybinds page;
  it warns about chords Umbriel refuses (mouse, wheel, modifiers alone,
  submaps) and about clashes with keybinds of the default submap and with
  Umbriel's reserved chords (they win), with other overrides and with
  shortcuts other applications hold. *Application editor…* opens the portal's
  editor (`umbriel global-shortcuts-configure`).
- **Permissions page.** Lists the applications whose global shortcuts were
  approved and the remembered input-capture permissions (keyboard, pointer,
  how long they last) of the running Umbriel and revokes one or all after a
  question (`global-shortcuts-revoke`, `input-capture-revoke`). An Umbriel
  without these commands gets a note instead.
- **Binary cache for Nix.** Builds of `main` and of every release are pushed
  to [umbrielmod.cachix.org](https://umbrielmod.cachix.org); the flake names
  the cache (`nixConfig`) and the README shows how to add it to NixOS. A new
  workflow builds the flake package on every pull request, so a change that
  breaks the Nix build (and its sandboxed test run) is caught before it is
  merged.
- **Umbriel Test Drive, phase 1 (Nix).** A new page, hidden until *Menu →
  Show Umbriel Test Drive* is turned on, builds an upstream pull request,
  branch or commit of Umbriel: the ref is pinned to its full commit SHA (with
  title, author, state and a diff link from GitHub when it can be reached),
  built with `nix build --out-link` in the background with a log and *Cancel*,
  and kept as a garbage-collector root until it is removed. Each build gets a
  writable copy of the whole configuration, includes included (in a thread,
  never into itself, refused for a directory far larger than a configuration).
  Each build
  gets a start script, so a TTY only needs its short path
  (`~/.local/share/umbrielmod/builds/<id>/start`); it starts the build on
  that copy with its own state, log and D-Bus session (nothing is ever started
  by UmbrielMod). The programs the configuration autostarts each get a switch
  (all off at first, kept in `build.json`); the test session loads a small
  session file that includes the copy and sets only the chosen ones, so the
  copy keeps its full list. The session also opens UmbrielMod, always the one
  that wrote the start script (by its absolute path, set by the Nix wrapper
  and install.sh as `UMBRIELMOD_EXE`, and first on the session's `PATH` for
  launchers; the script starts nothing when it is gone), and brings its
  window to the front once it is mapped (`msg window-focus`, one more look a
  few seconds later in case an autostart program took the focus), which then
  edits the copy with the build's schema and treats the build as the running
  compositor: previews, *Try*, temporary changes and *Keep these display
  settings?* act on it, and switching back is only possible by logging out.
  UmbrielMod started in the session without its variable still recognises the
  session by the compositor on its own display.
  The page validates exactly what the session starts with the build, offers a
  NixOS snippet for a pinned session entry and says when a pull request got
  new commits (*Build new state…* looks it up, shows it and asks right away),
  was merged (into which branch, with *Build main…*) or was closed. Once a new
  state is built, a toast offers to remove the older builds of it.
- **Umbriel Test Drive, phase 2 (source builds).** On Arch Linux, Fedora
  and openSUSE Tumbleweed/Slowroll without Nix, builds are made from source;
  where Nix is there too, the page offers the choice (remembered). The commit
  is fetched into one shared clone without file contents and unpacked with
  `git archive`. Its build dependencies and their versions are read from its
  own `meson.build` files (following `subdir()`, leaving out optional and
  test-only ones) and checked with `pkg-config` before anything is compiled;
  what is missing or too old is listed with the packages for pacman, dnf
  (`pkgconfig(…)`) or zypper and the command to copy, and *Install and
  build* installs them with pkexec only when chosen. `build.sh` runs `meson
  setup/compile/install` without root into the build's private prefix and
  removes the object directory after success; log, *Cancel*, picking up a
  build after a restart, the config copy and removing work as for Nix builds.
  Outside NixOS a build can be added to the login screen: pkexec writes
  `umbriel-test-<uid>-<id>.desktop` to `/usr/share/wayland-sessions`, which runs the
  build's start script; removing the build removes it, and entries whose build
  is gone are listed for removal. The default session and `umbriel.desktop`
  are never touched. `tools/source-build-check.sh` builds an upstream state in
  podman containers of the three distributions.
- **Edit for a test build.** *Edit for* switches schema, validation and the
  edited file to a build and its config copy, and back to the system Umbriel.
  The schema cache now tells binaries apart, not only versions. Live previews,
  temporary changes (`umbriel config set`) and *Keep these display settings?*
  are off while editing for a build: they act on the running Umbriel.

### Changed

- The README is up to date with 0.7.0: shorter, one section on updates for
  every kind of installation, current screenshots taken with an example
  configuration, and new ones of the search and of *Review changes* (also in
  the AppStream metadata).
- The bundled option descriptions come from Umbriel 1.0.0 (7bf60c58): 400
  options are described instead of 268.
- `[global_shortcuts]` is no longer shown on the General page; the key
  recorder of the keybind dialog is shared with the global shortcut dialog.

### Fixed

- `python -m umbrielmod.docs <checkout> -v`, as CONTRIBUTING documents it,
  wrote the descriptions to a file named `-v` instead of
  `umbrielmod/data/docs.json`. Descriptions taken from Umbriel's example
  configuration no longer run into each other when commented-out keys follow
  one another (the `[[scratchpad]]` keys of Umbriel 1.0 got the text of all
  keys before them).
- **How to update?** for an installation built with the PKGBUILD no longer
  suggests `paru -Syu umbrielmod` / `yay -Syu umbrielmod`: the package is not
  in the AUR (yet). It now says what the README says – `git pull` in the clone,
  then `makepkg -si` in `packaging/aur` – and names the installation
  "makepkg (PKGBUILD)" instead of "pacman (AUR)".
- Validating before saving now also checks unsaved edits of a file that is
  included by another file outside the config directory; that include
  pointed at the file on disk instead of the edited copy.
- The scratch copy for validating before saving no longer copies version
  control, caches, backups, `nix build` out-links or UmbrielMod's own data
  directories when they lie in the config directory, and follows no link back
  up the tree. A config directory holding far more than a configuration (over
  5,000 files or 100 MB, e.g. `umbrielmod -c ~/config.toml`) is no longer
  copied whole: saving warns that it could not validate and asks.
- **Rule lists split by other tables keep their place.** A configuration with
  a `[[window_rule]]` (or any other `[[…]]` list) after other tables counted
  as unsaved right after loading, and saving an edit moved those entries up to
  the first entry of the list, away from their comments. tomlkit renders such
  a list as one block; UmbrielMod now makes the edit on the file's own text
  instead, so only the changed lines differ, and falls back to tomlkit's text
  only when that would give a different configuration.
- **Every finding a page's badge counts can be found on that page.** Umbriel
  also reports keys the bundled schema does not know (`unknown key
  output.HDMI-A-1.render_scale`, keys only a newer or patched Umbriel reads).
  Such keys have no row, so on the Outputs, Window rules, Layer rules,
  Keybinds and Effects pages the badge counted a finding the page did not
  show. Each page now lists findings without a row of their own at the top,
  under *Problems Umbriel reports*, with severity, key and file:line, *Edit*
  (the line in the raw editor) and, for a plain key Umbriel calls unknown,
  *Remove key* (one undo step, written when saving). A rule with such a key
  also carries the warning marker, and so do read-only entries from included
  files.

## [0.7.1] - 2026-12-09

### Fixed

- UmbrielMod no longer crashes at startup when Umbriel's schema reports no
  revision: `"revision": null`, as packaged Umbriel builds built without git
  metadata report, was passed on as `None` instead of the empty string and
  crashed the loading of the option descriptions with a `TypeError`.

## [0.7.0] - 2026-12-05

### Added

- AppStream metadata (`io.github.umbrielmod.metainfo.xml`), so software
  centres show UmbrielMod with its description, screenshots and releases. The
  installer and the Nix package install it next to the desktop entry.
- An Arch Linux PKGBUILD in `packaging/aur`. It builds the release tag and
  verifies the tag's SSH signature against the release key before building.
  `tools/release.sh` adds each release to the metadata and the PKGBUILD.
- Options that Umbriel only reads when it starts – `autostart`, the Xwayland
  options, `show_cheatsheet`, `[drm]`, `[environment]` and an output's
  `focus_at_startup` – say "Takes effect after restarting Umbriel" in their
  row. A test compares the list with Umbriel's documentation, so options a new
  Umbriel version documents as restart-only are noticed.
- **Keep or revert display settings.** After saving a change to how an output
  is driven (mode, scale, position, transform, enabled, render scale, bit
  depth, HDR, variable refresh), the Outputs page asks "Keep these display
  settings?" with a 15-second countdown. Without an answer, or with *Revert*,
  the previous settings of the affected files are put back and saved, so a
  black or unusable screen repairs itself. Other changes saved at the same
  time stay; the revert is an undo step of its own.
- The mode menu of each output also offers *Highest refresh rate* and *Highest
  resolution* (`highest_refresh`, `highest_resolution`) when the installed
  Umbriel accepts them.
- Outputs are read with `umbriel outputs --json`; the text output is still
  read for Umbriel versions without it.
- **Layer rule from an open layer.** Layer rules have a page of their own with
  *From open layer*: it lists the open layer surfaces (bars, docks, launchers,
  wallpapers) by namespace with their layer and outputs, read with `umbriel
  layers --json`, and creates a rule matching that namespace.
- **Window rules by title.** *From open window* now asks whether the new rule
  matches the window's app ID, its title or both, and shows the regex of each.
  Two windows of the same app are listed separately; a window with only an app
  ID or only a title gets its rule at once.
- **Update hint for package installations.** Installations from Nix, an AUR
  package or pip/pipx/uv now hear about new releases too: *Update vX.Y.Z
  available* with *How to update?*, which shows the commands for that package
  manager to copy (`nix flake update umbrielmod` and a rebuild, `paru -Syu
  umbrielmod`, `pipx install --force …`). They are never updated by UmbrielMod
  itself. The check runs on start and every six hours like the self-update of
  `install.sh` installations and is switched off the same way. The PKGBUILD
  marks its package so the app recognises it.
- **Umbriel's findings where they belong.** UmbrielMod validates the
  configuration in the background – after loading, after saving and shortly
  after the last edit (never per keystroke, the window does not wait for it).
  Each warning or error of `umbriel config validate` appears at its option row
  (the file and line are named when it comes from an included file), on a
  collapsed window rule, map entry or keybind, and as a count next to the page
  in the sidebar. Keys without a field of their own (unknown keys, say) are
  listed at the top of their page. The raw editor marks the affected lines,
  validates typed text before it is applied, lists all findings and jumps to
  one on click; TOML parse errors put the cursor on their line and column.
  When saving reports warnings or errors, the dialog lists them as
  "file:line" with a *Show* button that goes to the option or line.
- **Syntax highlighting in the raw editor.** When GtkSourceView 5 is
  installed, the raw editor highlights TOML and shows line numbers, marks the
  current line and matching brackets, keeps the indentation of the previous
  line and inserts spaces for Tab. Its colours follow light and dark mode
  (Adwaita schemes), also when the Noctalia palette switches. Search, undo and
  the marked findings work as before. GtkSourceView is optional: without it
  the editor stays a plain text field. The installer offers it, the Nix package
  and the PKGBUILD (as optional dependency) include it.
- **Runtime overrides.** Values set with `umbriel config set` win over the
  file until Umbriel exits. Their option row shows "Temporary: 12" with
  *Unset*, a banner counts them with *Unset all*, and saving such a key offers
  to unset it. An option changed but not saved yet shows *Try*, which
  applies the value to the running Umbriel at once without saving it (also
  *Try temporarily* on right click or Shift+F10). They are read over Umbriel's socket in a
  few milliseconds on start, after saving, when the window becomes active and
  from the menu – never by polling.
- **Review changes before saving.** Saving shows what will be written, as a
  diff per file with "+n −m", new files, included files and files skipped
  because they are not valid TOML. It is the last question before writing:
  after a conflict with changes on disk, Umbriel's warnings and the offer to
  make an own copy of a read-only link, so it only appears when the save can
  go through. *Don't show this before saving again* in the dialog, or *Show
  changes before saving* in the menu, turns it off. *Show changes* in the menu
  (Ctrl+Shift+D) shows the same diff without saving. Restoring a backup first
  shows what it changes in the editor, with *Restore* and *Cancel*. The diff
  is highlighted with GtkSourceView when installed; the "+" and "−" at the
  start of each line stay, so colour is never the only hint.
- **Search all options.** A search field above the page list (Ctrl+F) finds
  any option by its key (`layout.gap`, also `window_rule.opacity`), its title,
  its section or its description, in the chosen language and in Umbriel's
  English wording, plus pages, keybinds and window and layer rules. Results
  name the page and section; an exact key comes first, then keys starting
  with the text, then titles, then descriptions. Up and Down choose a result,
  Enter goes there and highlights the option, Escape ends the search.
- **Changed options only.** A toggle next to the search field (and in the
  menu) shows only the options that differ from Umbriel's default on the
  option pages – set in the main file or an include, changed and not saved
  yet, or set temporarily with `umbriel config set` – with the number of such
  options next to each page. A page without any says so.
- **Where a locked option is set.** An option set in an included file now says
  "Set in noctalia.toml" in its row, with the full path and why it cannot be
  edited here in the tooltip. *Edit* goes to the line in the raw editor;
  *Set here* copies the value into the main file, which then wins and can be
  edited. Read-only list and map entries from included files have *Edit* too,
  and an option of an included file that a later file sets again says
  "Overridden by …".

### Fixed

- **Included files are applied in the order Umbriel applies them.** Umbriel
  applies each file's includes first and the including file last, so the main
  file wins. UmbrielMod did it the other way round: a value set both in the
  main file and in an include was shown with the include's value (shader
  palettes, for example), the include of an include won over the file
  including it, and entries of window and layer rules from includes were
  listed after the main file's although they come first. Now values, the
  locked rows, rule lists (an empty list drops entries collected before it),
  map entries, keybind conflicts (the same key in a later file replaces the
  bind, it is no conflict) and the restart hint all follow Umbriel's order. A
  test checks the order against `umbriel config validate`.

- The General page no longer repeats the options of nearly every other page
  (Input, Layout, Animations …) below its own; it only takes sections that no
  page shows.
- Saving no longer claims "Umbriel applies the changes automatically" when one
  of those options changed: the message then says that some changes take
  effect only after restarting Umbriel, and *Details* lists them.

## [0.6.1] - 2026-12-05

### Changed

- **Updates are no longer installed automatically.** UmbrielMod still looks for
  a new release on start and every six hours, but only shows "Update vX.Y.Z
  available" with an *Install* button; nothing is installed before you click
  it. The menu entry is now *Check for updates automatically* (the old setting
  is kept). Development builds (`install.sh --branch …`) are unsigned and are
  only installed after an explicit warning.
- Releases are tagged by the maintainer with a signed tag
  (`tools/release.sh --tag X.Y.Z`); the Release workflow no longer creates
  tags and only publishes a release whose tag signature verifies.
- `install.sh --install` (and any run without a terminal) no longer answers
  "yes" by itself: installing system packages with sudo or uv from astral.sh
  needs `--yes` or a typed answer. Without it the installer stops with a hint,
  or for uv suggests the distribution's package and falls back to
  `python3 -m venv`. Updates from within UmbrielMod need neither.
- UmbrielMod checks at start that GTK is 4.12 or newer and libadwaita 1.7 or
  newer, and explains what to update instead of failing later with an error
  about a missing function.
- Dependencies: tomlkit `>=0.13,<0.16` (locked at 0.15.3), pytest `>=9.0.3`
  (CVE-2025-71176), hatchling `>=1.27,<2`; `uv.lock` and `flake.lock` updated.
- New keys are placed with a tomlkit function that exists in every version
  from 0.13 to 0.15.3, so with tomlkit 0.15.3 they again go before the comment
  that introduces the next section instead of after it. If a tomlkit version
  lacks one of the two internal functions UmbrielMod needs, it says so on
  stderr instead of silently putting keys at the end of their table, and a
  test fails.
- Development: ruff checks the code; tests that need GTK are skipped when
  PyGObject is not installed; CI tests on Debian 13 (libadwaita 1.7), installs
  with `uv sync --locked`, audits dependencies (pip-audit) and workflows
  (zizmor), and `flake.lock` is updated weekly.

### Fixed

- Pages no longer show outdated values after a change on another page. The raw
  editor showed the old text, and "Apply" there silently undid changes made
  elsewhere; after deleting a rule in the raw editor the rule page edited the
  wrong rules.
- Text typed in the raw editor but not applied yet counts as unsaved: saving
  applies it first (and saves nothing if it is not valid TOML), and switching
  the page, the file or the language, closing the window or a reload on an
  outside change asks first instead of dropping it.
- Editing a keybind keeps options the dialog does not show, such as the
  `release` action; they were removed on "Apply". The list now shows the
  release action.
- The live preview closes with the main window and switches Umbriel back to
  the real configuration; before, the app could quit while Umbriel stayed on
  `.umbrielmod-preview.toml`. Its timers stop when it closes, so an effect is
  no longer switched on again afterwards.
- If Umbriel cannot switch back from the preview, UmbrielMod says so and keeps
  the preview file instead of deleting the file Umbriel still uses.
- An edit right after undo or redo is its own undo step again; editing the same
  field within a second and a half was merged into the step before.
- Raw text or a backup that is not valid TOML no longer leaves an empty undo
  step behind or clears redo.
- A configuration with only warnings can be saved again. Umbriel fails
  `config validate` on warnings too; UmbrielMod now reads its `--json` output
  (plain text on older Umbriel versions), blocks saving only on errors, asks
  "Save anyway" on warnings and lists every finding with file, line and column.
- Saving checks whether the files it writes changed on disk since they were
  loaded and asks whether to overwrite them, reload or cancel; before, the
  outside change was silently overwritten. Included files without unsaved edits
  (a colour file rewritten on every wallpaper change, say) are taken over
  instead, keeping your edits. A change by another program right after saving
  is checked a moment later instead of being ignored.
- A configuration that is a link to a read-only file (for example
  `~/.config/umbriel/config.toml` → `/etc/xdg/umbriel/config.toml`) could never
  be saved. UmbrielMod now offers to replace the link with a writable copy of
  its own (after a backup; the linked file is never changed). The same works
  for included files linked that way.
- Includes written as absolute or `~` paths into the config folder are
  validated with the unsaved changes; the old file was validated instead.
- Inline arrays such as `window_rule = [{ … }]`: deleting and moving entries
  works, and adding one no longer writes invalid TOML.
- Changing the key of a keybind written as a sub-table
  (`[keybinds."Mod+X"]`) failed with an error; it keeps its position and
  comments now.
- A key added to a table could not be removed again before saving (error).
- Keybind conflicts are found across all included files, and the list says
  which file the other bind is in.
- Adding a named entry (for example a bezier curve) with a name that already
  exists is refused instead of replacing the existing one.
- Two saves within the same second no longer overwrite each other's backup.
- Unsaved changes to shader files are validated before saving, and undoing to
  a step that is not valid TOML no longer breaks undo and redo.
- The output page hid the `layout.mode` option of each connected output along
  with its mode.
- A main configuration that is not valid TOML no longer stops UmbrielMod at
  start: it opens in the raw editor with the parse error, so it can be fixed
  and saved there.
- Installing an effect into a configuration opened with `-c` from another
  folder wrote an include that pointed nowhere, and every further click added
  it again. The include now points at the installed effect.
- Development: CI runs the tests as an ordinary user, so the tests for
  read-only files are no longer skipped there.
- A preview left behind by a crash is only deleted once Umbriel has switched
  back to the real configuration; if that fails, UmbrielMod says so and tries
  again on the next start.

### Security

- **Signed releases.** An update is installed only if its release tag carries a
  valid SSH signature by a key in `data/allowed_signers`, and that list comes
  from the *installed* version, never from the new one. The signed tag must
  have the name of the release, a tag that already exists locally is never
  replaced, and the installer checks the signature again before switching to
  the new version. Unsigned, foreign-signed or altered tags are refused with a
  message.
  **Upgrade path:** 0.6.1 is the first signed release. Installations of 0.6.0
  and older still fetch it with their old updater (which does not check
  signatures); from 0.6.1 on every update is verified. If you want to check
  0.6.1 yourself, verify its tag as described in the README before updating.
- The installer's pip fallback (used when uv is missing) installs the
  dependencies pinned with their hashes from `uv.lock`
  (`pip install --require-hashes`) and no longer builds the project, which
  fetched the build backend unverified.
- The live preview writes its copy of the configuration atomically with the
  permissions of the original instead of a world-readable file, and replaces a
  symlink at that path instead of writing through it.
- Catalogue effects: symlinked READMEs, preview images, shaders, activation
  examples and effect directories are no longer read or copied (also not into
  the palette preview), and the activation example may only set the effect
  slots and the animation keys `effect`, `enabled`, `duration_ms`, `curve` and
  `style`.
- Texts shown in status pages (start-up errors, the shader download hint) are
  escaped, so a path or message with `<` or `&` cannot inject markup.
- `install.sh` ignores a relative `XDG_DATA_HOME` (as the XDG spec and
  UmbrielMod itself do) and refuses a relative `HOME`, so `--uninstall` can no
  longer delete a directory relative to the current one; the desktop entry is
  written without passing the install path through `sed`.

## [0.6.0] - 2026-11-09

### Added

- Search in the raw editor: <kbd>Ctrl</kbd>+<kbd>F</kbd> opens a search bar that
  highlights every match and shows "n of m"; <kbd>Enter</kbd> /
  <kbd>Shift</kbd>+<kbd>Enter</kbd> (or the arrow buttons) jump between matches,
  "Aa" matches case, <kbd>Esc</kbd> closes it.

### Fixed

- Decimal options and shader constants keep up to six decimal places. The
  number fields had a fixed 1–3 digits, so a value such as `0.125` was shown as
  `0.13`, rounded to that when the field lost focus, and more decimals could not
  be typed at all.
- Closing the window with unsaved changes asks again instead of closing without
  the dialog, and the raw editor shows "Edited" again after a change (both
  handlers shadowed the translation function and failed).

## [0.5.2] - 2026-11-09

### Security

- Catalogue effects are checked including everything they include. An effect
  that passed the check could include another effect's `effect.toml` or any other
  file of the collection that sets `keybinds` or `general.autostart`; the live
  preview then loaded those while it was open. Includes now have to be another
  safe effect of the collection.
- The GitHub Actions in the workflows are pinned to commit SHAs (Dependabot keeps
  them current).

### Fixed

- Installing or uninstalling an effect no longer saves other unsaved changes
  without asking, and a failed installation leaves no files behind.
- The live preview only runs for the configuration Umbriel is using and switches
  back to exactly that file. With `umbrielmod -c other.toml` it used to leave the
  compositor on `other.toml`.
- Edited includes outside the config directory (`../noctalia/x.toml`) are
  validated with their changes before saving, not in the version on disk.
- After switching the interface language, update checks and the update banner
  work in the new window.
- Shader constants never get `nan` or `inf`, which GLSL cannot read.
- Unvalidated values such as `position = [0]`, `scale = 0` or `include = "x"`
  no longer crash the outputs page or saving.
- `install.sh --branch` and `--version` without a value print an error instead
  of "unbound variable".

## [0.5.1] - 2026-10-30

### Fixed

- Live preview, the action list and the keybind editor work with current Umbriel,
  where action arguments are separate words (`workspace-switch 1` instead of
  `workspace-switch:1`). The action list was missing every action with arguments,
  and new keybinds with arguments were rejected as invalid. Binds in the old form
  are still shown and are rewritten when edited.
- A `config.toml` linked from somewhere else, such as the Nix store, is treated as
  living where it is linked in, as Umbriel does: live preview no longer tries to
  write next to the link's target, validation no longer copies that directory
  (with the Nix store, all of it), and its relative includes are found.

## [0.5.0] - 2026-10-30

### Added

- Progress bar while downloading or updating the shader catalogue.

### Changed

- The NixOS instructions use `nix profile add`; `install` is a deprecated alias.

### Fixed

- Clicking *Download* twice no longer starts a second download of the catalogue.
- A slow connection no longer aborts the catalogue download after five minutes;
  only five minutes without any progress do.

## [0.4.0] - 2026-10-30

### Security

- Catalogue effects can no longer change anything but effects. An `effect.toml`
  with other tables (`keybinds`, `general.autostart`, …), or includes and shaders
  pointing outside the collection, is skipped; activation examples only apply
  `effects` and `animation`.
- Installing an effect no longer copies files from outside the collection through
  licence links or symlinks.
- The updater only accepts plain `vX.Y.Z` tags and never runs twice at the same time.

### Fixed

- Saving after a TOML syntax error no longer empties the file. A file that cannot
  be parsed is never written, and the raw editor shows its text so it can be fixed.
- Without a user configuration the first save keeps the defaults Umbriel was
  using (`$XDG_CONFIG_DIRS` or the packaged file) instead of replacing them, and
  no longer fails when `~/.config/umbriel` does not exist.
- Backups restore to the right file: files outside the config directory (`-c`)
  and names containing `__` went to the wrong path, and cleaning up old backups
  could delete those of another file.
- Saving reports read-only files (e.g. links into the Nix store), a missing
  `umbriel` and full disks instead of doing nothing. Writes are flushed to disk.
- Relative includes outside the config directory and symlink loops in it no
  longer break validation.
- Unreadable or non-UTF-8 files, malformed effects and unexpected output from
  `umbriel` no longer crash the start or the catalogue. Text is always UTF-8,
  whatever the locale, and empty `XDG_*` variables are ignored.
- A previous preview is switched back even when the compositor does not answer;
  *Update schema and descriptions* now also takes effect for `-g` style revisions.
- An interrupted first download of the shader catalogue no longer blocks later ones.
- Installer: checks everything the app needs (Python 3.12, pycairo, GTK 4.12,
  libadwaita 1.7), finds `uv` outside the session's `PATH`, keeps your own
  translations, works as root and with `doas`, verifies the lock file, and
  self-updates also work without `uv`.

## [0.3.1] - 2026-10-21

### Changed

- Releases go through a pull request: `tools/release.sh` prepares a
  `release-X.Y.Z` branch, and merging it tags and publishes the release.

### Fixed

- The (?) button of an output's `scale` opens the *Position and scale* section
  of the Umbriel docs instead of the settings table.

## [0.3.0] - 2026-10-21

### Added

- NixOS support: a flake with package, overlay and development shell; the
  installer points NixOS users to it.

### Changed

- Noctalia's Tabler icon font is looked up in `$XDG_DATA_DIRS` (Nix profiles)
  before `/usr/share`.

- CI runs for branches and pull requests, no longer again for release tags.

## [0.2.0] - 2026-10-18

### Added

- English and German interface. Translations are gettext `.po` files read at
  runtime; extra languages or fixes can be dropped into
  `~/.local/share/umbrielmod/locale/` ([guide](docs/TRANSLATING.md)).
- Language menu with live switching.
- Noctalia look: live palette from Noctalia's GTK stylesheet, Noctalia radii and
  spacing, Tabler icons from the Noctalia install.
- A round (?) button on every option, group and page that opens the most
  specific section of the Umbriel documentation.
- Self-update: installer-managed installations check for a new release on
  start (and every six hours), run its installer and offer a restart.
- Live preview window for effects, rendered by Umbriel itself: border and
  window effects on the preview window only, screen and cursor effects while it
  is open, animations played on demand with timing taken from the effect.
  Effects that are not installed are loaded through a temporary copy of the
  saved configuration.
- Animated GIF previews from the shader collection play in the app.
- Palette effects: the preset page shows the four theme colours the shader
  uses, and the live preview can compare theme colours with the original ones.
- Versioned releases with this changelog; installer and updater follow the
  latest release by default (`--branch main` for development builds).
- README screenshots, live-preview video and translation guide.

### Changed

- Shader detail pages have a back button; the live-preview button sits on the
  preview image and next to Install.
- The installer reuses a working Python environment instead of rebuilding it.

### Fixed

- Installer passes shellcheck 0.9 and newer.

## [0.1.0] - 2026-10-18

### Added

- First release: GTK4/libadwaita configuration editor for Umbriel.
- Settings pages generated from `umbriel config schema --json`, so every
  option of the installed Umbriel build is editable; descriptions extracted
  from Umbriel's documentation.
- Comment-preserving TOML editing, validation with `umbriel config validate`
  before every save, atomic writes and backups, undo/redo, raw editor.
- Outputs with drag-and-drop arrangement, keybind editor with conflict
  detection and key capture, rule editors for windows, layers, workspaces,
  scratchpads and devices.
- Community shader catalogue: install, activate, tune presets and GLSL
  constants.
- `curl … | bash` installer.

[Unreleased]: https://github.com/dMopp/umbrielmod/compare/v1.1.1...HEAD
[1.1.1]: https://github.com/dMopp/umbrielmod/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/dMopp/umbrielmod/compare/v1.0.3...v1.1.0
[1.0.3]: https://github.com/dMopp/umbrielmod/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/dMopp/umbrielmod/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/dMopp/umbrielmod/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/dMopp/umbrielmod/compare/v0.9.2...v1.0.0
[0.9.2]: https://github.com/dMopp/umbrielmod/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/dMopp/umbrielmod/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/dMopp/umbrielmod/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/dMopp/umbrielmod/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/dMopp/umbrielmod/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/dMopp/umbrielmod/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/dMopp/umbrielmod/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/dMopp/umbrielmod/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/dMopp/umbrielmod/compare/v0.5.2...v0.6.0
[0.5.2]: https://github.com/dMopp/umbrielmod/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/dMopp/umbrielmod/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/dMopp/umbrielmod/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/dMopp/umbrielmod/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/dMopp/umbrielmod/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/dMopp/umbrielmod/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/dMopp/umbrielmod/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/dMopp/umbrielmod/releases/tag/v0.1.0
