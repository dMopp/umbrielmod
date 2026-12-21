---
title: Using UmbrielMod
description: >-
  Pages, search, Umbriel's findings, trying values, saving with a diff,
  backups, profiles, included files and the raw editor.
weight: 10
---

## Starting

Start UmbrielMod from your application launcher or with `umbrielmod`. It opens
`~/.config/umbriel/config.toml`; `umbrielmod -c /path/to/config.toml` opens
another file. Without a `config.toml`, UmbrielMod starts from the file Umbriel
falls back to (`/etc/xdg`, then the packaged one), so the first save keeps
those defaults.

The language follows *Menu → Language*, `--lang`, `$UMBRIELMOD_LANG` or the
usual `LANGUAGE`/`LC_ALL`/`LANG` variables. UmbrielMod ships in English and
German; [docs/TRANSLATING.md](https://github.com/dMopp/umbrielmod/blob/main/docs/TRANSLATING.md)
explains how to add a language.

## Pages built from the schema

UmbrielMod does not hard-code a list of settings. At start-up it asks the
installed compositor for its schema (`umbriel config schema --json`) and builds
the pages from it, so every option your Umbriel build accepts is editable, with
the right control for its type, range, allowed values and default. Options
added in future Umbriel versions show up automatically.

Descriptions come from Umbriel's own documentation. A copy is bundled, and
*Menu → Update schema and descriptions* fetches the docs for the exact revision
you have installed. The round **(?)** button next to every option, group and
page opens the matching section of the
[Umbriel documentation](https://docs.noctalia.dev/umbriel/).

Besides the option pages there are pages for:

- **Outputs** – drag-and-drop arrangement with edge snapping, modes from
  `umbriel outputs` (including *Highest refresh rate* and *Highest
  resolution*), scale, VRR, HDR and every other output key. With the
  keyboard, {{< kbd "Tab" >}} and {{< kbd "Shift+Tab" >}} select an output
  in the arrangement, the arrow keys move it by 10 pixels (with
  {{< kbd "Shift" >}} by 100).
- **Environment variables** – the configuration page has a group for
  `[environment]`: add, change and delete variables; changes take effect after
  restarting Umbriel.
- **Keybinds** – grouped by action category, with search, conflict detection
  (modifier order and spelling are normalised, submaps respected), key capture
  that temporarily inhibits compositor shortcuts, and an action picker built
  from `umbriel msg --help` including argument hints.
- **Window rules, layer rules, workspaces, scratchpads, devices** – each entry
  shows only the keys it sets; add more from a searchable list, reorder or
  duplicate. *From open window* creates a rule for a running app (by app ID,
  title or both, with a preview of the regex), *From open layer* one for a bar,
  dock or launcher.
- **Effects & shaders** – browse the
  [community shader collection](https://github.com/noctalia-dev/community-umbriel-shaders)
  with previews, install effects (with their companion overlays and licence
  files), apply their activation examples and tune them: the preset keys
  Umbriel supports for that kind, the GLSL constants the collection documents,
  colour pickers for colour vectors, and a live preview rendered by Umbriel on
  a preview window.
- **Global shortcuts** and **Permissions** – see [Umbriel 1.0](/docs/umbriel-1-0).
- **Raw editor** and **Backups** – see below.

## Search

The search field above the page list ({{< kbd "Ctrl+F" >}}) finds any option by
its key (`layout.gap`, also `window_rule.opacity`), its title, its section or
its description, in the chosen language and in Umbriel's English wording, plus
pages, keybinds and window and layer rules. Results name the page and section.
{{< kbd "Up" >}} and {{< kbd "Down" >}} choose a result, {{< kbd "Enter" >}}
goes there and highlights the option, {{< kbd "Esc" >}} ends the search.

*Changed options only*, the toggle next to the search field and in the menu,
shows only the options that differ from Umbriel's default – set in the main
file or an include, changed and not saved yet, or set temporarily – with the
number of such options next to each page.

## Umbriel's findings

UmbrielMod validates the configuration in the background: after loading, after
saving and shortly after the last edit. Each warning or error of
`umbriel config validate` appears at its option row, on a collapsed rule, map
entry or keybind, and as a count next to the page in the sidebar. Keys without
a row of their own (keys Umbriel calls unknown, for example) are listed at the
top of their page under *Problems Umbriel reports*, with *Edit* and, for a
plain unknown key, *Remove key*.

Options Umbriel only reads when it starts say *Takes effect after restarting
Umbriel*. Everything else applies at once: Umbriel watches its configuration.

## Try before you save

An option changed but not saved yet shows *Try*, which applies the value to
the running Umbriel at once without saving it (also *Try temporarily* on right
click or {{< kbd "Shift+F10" >}}).

Values set at runtime with `umbriel config set` win over the file until
Umbriel exits. Their option row shows them as temporary with *Unset*, a banner
counts them with *Unset all*, and saving such a key offers to unset it.
*Menu → Refresh temporary changes* reads them again.

## Saving

Saving ({{< kbd "Ctrl+S" >}}) goes through three steps:

1. **Validated first.** The complete configuration – all `include`d files,
   with your pending changes applied – is checked with
   `umbriel config validate` on a scratch copy. Errors stop the save; warnings
   ask first and are listed as `file:line` with a *Show* button.
2. **Shown first.** The last question before writing is *Review changes*: the
   diff of every file that will be written, with "+n −m" per file. *Don't
   show this before saving again* in the dialog, or *Show changes before
   saving* in the menu, turns it off. *Menu → Show changes*
   ({{< kbd "Ctrl+Shift+D" >}}) shows the same diff any time without saving.
3. **Backed up.** Files are replaced atomically; the previous version goes to
   `~/.local/state/umbrielmod/backups/` (50 per file).

Comments, ordering and formatting of your files survive every edit. A file
with a TOML syntax error is never overwritten; a main configuration that is not
valid TOML opens in the raw editor with the parse error, so it can be fixed
there. Edits made elsewhere (scripts, your editor) are detected and reloaded.

After saving a change to how an output is driven (mode, scale, position, HDR,
…), *Keep these display settings?* puts the old ones back after 15 seconds
unless you confirm, so a black screen repairs itself.

## Backups

Before every save a copy of each file it writes is stored in
`~/.local/state/umbrielmod/backups/` (the last 50 per file). The *Backups* page
lists them with *Restore*. Restoring first shows what it changes in the editor,
with *Restore* and *Cancel*; the backup is loaded as an undoable change, and
nothing is written until you save.

## Profiles

*Menu → Profiles…* keeps named states of the configuration to switch between –
one for work and one for gaming, say. A profile holds the main file and the
included files you edit in UmbrielMod (see [Editing included
files](#editing-included-files)) as they are saved; files of other programs,
such as `noctalia.toml`, files in the Nix store and included files outside the
configuration directory are not part of it. *Save current configuration as
profile…* asks for a name; with unsaved changes it offers to save them first.
Profiles are stored in `~/.local/share/umbrielmod/profiles/`.

*Load* shows the diff of every file it writes first, also when the review
before saving is turned off. Unsaved changes are saved or discarded first, as
you choose. The profile is then validated like a save, every file it writes is
backed up, and the state before is kept as an automatic profile (the last
five), so loading that one takes you back. A profile writes only the main
file and the included files you edit in UmbrielMod, and creates files it has
that do not exist yet (they are unlocked); locked files such as
`noctalia.toml` and files the profile does not know stay as they are. If `config.toml` is a read-only link (Home Manager, hjem),
UmbrielMod offers to replace it with a copy of its own first; where nothing can
be written, *Load* is turned off and says why.

*Export* writes a profile as a `.umbrielmod-profile.tar.gz`; *Import file…* and
*Import folder…* read such an archive or a profile folder. Imports are checked
before they are stored: only TOML files, no links, no paths leading outside,
at most 64 files and 8 MiB, matching checksums. A configuration can start
programs (autostart, key bindings), so imported profiles are marked and their
diff is worth a careful look before loading.

## Included files

Values from included files (colours Noctalia manages in `noctalia.toml`, say)
are shown read-only with *Set in noctalia.toml*: *Edit* opens the line in the
raw editor, *Set here* copies the value into the main file. As in Umbriel, the
main file wins; an option that a later file sets again says *Overridden by …*.

### Editing included files

For files you maintain yourself, such as a `keybinds.toml`, press *Unlock* on a
locked row, or turn on *Edit in UmbrielMod* in *Menu → Configuration files*.
Every page then changes a value in the file Umbriel takes it from; undo, the
review of changes, backups and validation work as for the main file. The choice
is remembered per file. A file that cannot be written (in the Nix store,
read-only, not valid TOML) stays locked and says why. Leave files that another
program rewrites, such as `noctalia.toml`, locked.

New keybinds, rules, outputs and other entries are written to the unlocked file
that already has their section; if several do, to the one Umbriel applies last.
Otherwise they go to the main file. *New entries in* at the top of a page shows
this and lets you choose. Umbriel applies the rules of an included file before
those of the main file.

### Splitting into files

*Menu → Configuration files → Split into files…* moves the sections you choose
from the main file into files of their own and adds them to `include.files`,
with their comments. You see the diff of all files first. Umbriel reads the same
configuration as before, the new files are unlocked, *Undo* takes it back and
nothing is written until you save. Sections that an included file already sets
stay where they are.

A `config.toml` generated by Home Manager or hjem is a read-only link into the
Nix store; see [Home Manager and hjem](/install#home-manager-and-hjem).

## Raw editor

The raw editor shows every loaded file as text, with undo and redo. Typed text
is validated before it is applied, Umbriel's findings mark their lines and are
listed with a jump to each, and TOML parse errors put the cursor on their line
and column. {{< kbd "Ctrl+F" >}} opens a search bar that highlights every match
and shows "n of m"; {{< kbd "Enter" >}} and {{< kbd "Shift+Enter" >}} jump
between matches, "Aa" matches case, {{< kbd "Esc" >}} closes it.

With GtkSourceView 5 installed, the raw editor highlights TOML and shows line
numbers, marks the current line and matching brackets, keeps the indentation
of the previous line and inserts spaces for {{< kbd "Tab" >}}. Without it the
editor is a plain text field.

## Keyboard shortcuts

| Keys | Action |
| --- | --- |
| {{< kbd "Ctrl+S" >}} | Save |
| {{< kbd "Ctrl+Z" >}} | Undo |
| {{< kbd "Ctrl+Shift+Z" >}} or {{< kbd "Ctrl+Y" >}} | Redo |
| {{< kbd "Ctrl+R" >}} | Reload the configuration from disk |
| {{< kbd "Ctrl+F" >}} | Search (in the raw editor: search in the text) |
| {{< kbd "Ctrl+Shift+D" >}} | Show changes |

## Looks like Noctalia

UmbrielMod follows the [Noctalia](https://github.com/noctalia-dev/noctalia)
shell: colours come from the active Noctalia palette
(`~/.config/gtk-4.0/noctalia.css`) and follow wallpaper changes live, radii and
spacing follow Noctalia's style tokens, and sidebar icons use its bundled Tabler
icon font. Without Noctalia the regular libadwaita look is used.
