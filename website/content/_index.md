---
title: UmbrielMod
description: >-
  UmbrielMod is a GTK 4/libadwaita configuration editor for the Umbriel Wayland
  compositor: every option, keybind and rule in a native interface, while
  comments, ordering and formatting of your TOML file survive every edit.
lede: >-
  A native GTK 4 and libadwaita editor for the configuration of the
  Umbriel Wayland compositor.
showcase: >-
  **Try effects live** – pick a shader from the community collection and
  Umbriel itself renders it on a preview window: here two border effects and a
  window animation. Nothing in your configuration changes.

testdrive:
  title: "New: Umbriel Test Drive"
  text: >-
    Try an Umbriel pull request, branch or commit **before it is merged** –
    on your own hardware, with your own configuration. Enter `#947`, tick
    *I understand the risk*, and UmbrielMod builds it next to your installed
    Umbriel: with Nix, or from source on Arch Linux, Fedora, openSUSE, Debian
    and Ubuntu. Start it from the login screen or type the short command the
    page shows, such as `~/umbriel-pr-947.sh`, on a text console. It runs on a
    copy of your configuration; *Remove* takes it away again.


    **Danger zone:** a test build is code nobody has checked for you, and it
    runs with your user rights. Only build what you trust.
  caption: >-
    A pull request is looked up, the risk confirmed and the build started; the
    page then shows the command to type on a text console. (The build in this
    recording is shortened.)

features:
  - title: Effects and shaders
    text: >-
      Browse the community shader collection with previews, install effects,
      tune their presets and GLSL constants, and watch a live preview rendered
      by Umbriel.
  - title: "New: Test Drive (Danger Zone)"
    text: >-
      Try an Umbriel pull request, branch or commit before it is merged: built
      with Nix or from source, started in a session of its own on a copy of
      your configuration.
  - title: Search everything
    text: >-
      `Ctrl+F` finds any option by its key (`layout.gap`), title, section or
      description, plus pages, keybinds and window and layer rules, and jumps
      there. *Changed options only* shows just what differs from Umbriel's
      default.
  - title: Umbriel's findings in place
    text: >-
      The configuration is validated in the background. Each warning or error
      of `umbriel config validate` appears at its option, rule or keybind, as a
      count in the sidebar and as a marked line in the raw editor.
  - title: Outputs
    text: >-
      Drag-and-drop or keyboard arrangement with edge snapping, modes, scale,
      VRR and HDR.
      After a change to how an output is driven, *Keep these display
      settings?* puts the old ones back after 15 seconds unless you confirm.
  - title: Keybinds
    text: >-
      Grouped by action category, with key capture, an action picker built
      from `umbriel msg --help` and conflict detection that respects submaps.
  - title: Rules, workspaces, devices
    text: >-
      Window and layer rules, workspaces, scratchpads and devices show only the
      keys they set. *From open window* and *From open layer* create a rule for
      something already running.
  - title: Global shortcuts and permissions
    text: >-
      Chords for the shortcuts applications register through Umbriel 1.0, with
      a conflict check, and a page that revokes approved global shortcuts and
      input capture.
  - title: Ready for Umbriel 1.0
    text: >-
      Settings written as older Umbriel versions spelled them are found and
      switched to the new names, one by one or all at once, after showing the
      diff. Older Umbriel versions keep working.
  - title: Try before you save
    text: >-
      *Try* applies a changed value to the running Umbriel without writing it.
      Values set at runtime with `umbriel config set` show at their option
      with *Unset*.
  - title: Profiles
    text: >-
      Save the configuration as named profiles and switch between them – diff
      first, validated and backed up – or export and import them.
  - title: Environment variables
    text: >-
      Add, change and delete the variables of `[environment]` on the
      *General* page.
  - title: Raw editor and backups
    text: >-
      A raw editor for every loaded file with search, undo and redo, and a
      backup browser; with GtkSourceView 5 it highlights TOML and shows line
      numbers.
  - title: Looks like Noctalia
    text: >-
      Colours follow the active [Noctalia](https://github.com/noctalia-dev/noctalia)
      palette and wallpaper changes live; without Noctalia the regular
      libadwaita look is used. In English and German.

gallery:
  - image: search.png
    title: Search
    caption: every option by key, title or description, plus pages, keybinds and rules
    alt: >-
      UmbrielMod with "blur" typed into the search field: the sidebar lists
      matching options such as Blur, Noise and Passes with their sections and
      keys, next to the Appearance page.
  - image: review-changes.png
    title: Review changes
    caption: the diff of every file before it is written
    alt: >-
      The Unsaved changes dialog: a diff of config.toml with five lines added
      and one removed – autostart, border width and gap – each with a few
      lines of context.
  - image: outputs.png
    title: Outputs
    caption: arrangement, modes and every output option, each with a (?) link to the docs
    alt: >-
      The Outputs page: two monitors, DP-1 and HDMI-A-1, side by side in the
      arrangement area, and below it the options of DP-1 such as mode, bit
      depth and colour profile.
  - image: keybind-dialog.png
    title: Keybinds
    caption: key capture, action picker from `umbriel msg --help`, conflict detection
    alt: >-
      The Edit keybind dialog for Mod+Return with the action spawn and the
      argument kitty, and switches for repeat, lock screen and inhibited
      shortcuts.
  - image: window-rules.png
    title: Window rules
    caption: only the keys a rule sets, more from a searchable list
    alt: >-
      The Window rules page with four rules, matched by app ID or title; the
      fourth is expanded and shows only the keys it sets, such as default
      floating and default position.
  - image: shader-catalog.png
    title: Shader catalogue
    caption: community effects with previews, install with one click
    alt: >-
      The catalogue of the Effects and shaders page: a grid of border effects
      with preview pictures, such as Accent Pulse, Hextech Filament and Candy
      Cane.
  - image: shader-tuning.png
    title: Tune a preset
    caption: only the keys Umbriel supports, plus live preview
    alt: >-
      The settings of the flowering-vine effect: use as default border effect,
      a live preview button, and preset keys such as palette, theme colours
      and padding.
  - image: shader-tuning-constants.png
    title: Shader controls
    caption: the GLSL constants the collection documents for fine-tuning
    alt: >-
      Shader controls of the flowering-vine effect: numeric constants from the
      GLSL code such as VINE_SPEED and GROWTH_SECONDS, each with minus and
      plus buttons.
  - image: global-shortcuts.png
    title: Global shortcuts
    caption: chords for the shortcuts applications register, per application, with conflict check
    alt: >-
      The Global shortcuts page with example applications and their
      shortcuts, such as Super+Shift+T for talk while held; one shortcut is
      marked as in use by another shortcut.
  - image: permissions.png
    title: Permissions
    caption: approved global shortcuts and input capture, revoked after a confirmation
    alt: >-
      The Permissions page: applications with approved global shortcuts and
      with input capture for keyboard and pointer, each with a Revoke button.
  - image: profiles.png
    title: Profiles
    caption: named profiles of the configuration – load shows the diff first, export and import
    alt: >-
      The Profiles dialog with the buttons Save current configuration as
      profile, Import file and Import folder, and three profiles – Everyday,
      Gaming and Presentation – each with Load, rename, export and delete.
  - image: environment.png
    title: Environment variables
    caption: "`[environment]` on the General page: add, change, reset, delete"
    alt: >-
      The General page with the group Environment variables: QT_QPA_PLATFORM,
      MOZ_ENABLE_WAYLAND, XCURSOR_THEME and XCURSOR_SIZE with their values,
      each with reset and delete buttons, and an Add button.
  - image: split-files.png
    title: Split into files
    caption: move sections of config.toml into included files of their own
    alt: >-
      The Split into files dialog: a list of config.toml sections with check
      boxes – appearance, keybinds, window rules, layer rules and output are
      ticked – each with the name of the file it goes to, such as
      appearance.toml.
  - image: test-drive.png
    title: Test Drive (Danger Zone)
    caption: build an Umbriel pull request, branch or commit and try it in a session of its own
    alt: >-
      The Test Drive page: a red danger zone warning at the top, the build
      method With Nix, pull request #947 entered, and its details – title,
      author, state and the pinned commit.

safety:
  - title: Validated first
    text: >-
      The complete configuration – every included file, with your pending
      changes – is checked with `umbriel config validate` on a scratch copy.
      Errors stop the save; warnings ask first.
  - title: Shown first
    text: >-
      Saving shows the diff of every file it will write. Restoring a backup
      shows what it changes, too.
  - title: Backed up
    text: >-
      Files are replaced atomically; the previous version goes to
      `~/.local/state/umbrielmod/backups/` (50 per file).
  - title: Nothing lost
    text: >-
      Comments, ordering and formatting survive every edit. A file with a TOML
      syntax error is never overwritten, and edits made elsewhere are detected
      and reloaded.

closing: >-
  An installer for most distributions, a Nix flake with a binary cache and a
  PKGBUILD for Arch Linux. Release tags are signed, and installations made
  with the installer check that signature before they update.
---

## Every option, straight from Umbriel

Umbriel is configured with a single TOML file. UmbrielMod puts a native
interface on top of it – inspired by [NiriMod](https://github.com/srinivasr/nirimod) –
without taking the file away from you.

It does not hard-code a list of settings. At start-up it asks the installed
compositor for its schema (`umbriel config schema --json`) and builds the pages
from it, so **every option your Umbriel build accepts is editable** – with the
right control for its type, range, allowed values and default – and options
added in future Umbriel versions show up automatically.

Descriptions come from Umbriel's own documentation, and the round **(?)**
button next to every option, group and page opens the matching section of the
[Umbriel documentation](https://docs.noctalia.dev/umbriel/).
