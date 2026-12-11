---
title: Umbriel 1.0
description: >-
  Switching settings written for older Umbriel versions, and the pages for
  global shortcuts and permissions.
weight: 30
---

UmbrielMod supports Umbriel 1.0, and older Umbriel versions keep working:
pages, options and checks follow the schema the installed Umbriel reports. The
bundled option descriptions come from Umbriel 1.0.0.

## Settings from older versions

Umbriel 1.0 renamed, moved or removed several settings and ignores the old
spellings. UmbrielMod finds them through Umbriel's validation. Each such
finding gets *Switch to …* (or *Remove* for a setting that is gone) at its
row or under *Problems Umbriel reports*, and
a banner *N settings use names from older Umbriel versions – Switch all*
switches all of them after showing the diff of every file. A switch is one undo
step, keeps comments and order, and is written when you save. Only what the
running Umbriel's schema and actions confirm is offered; files UmbrielMod cannot
write are only shown.

| Older spelling | Umbriel 1.0 |
| --- | --- |
| `input.mouse.scroll_wheel_step` | `layout.scrolling.scroll_step` |
| `follows_mouse = true` / `false` | `"sloppy"` / `"off"` |
| `button_icons`, `button_icons_on_hover` | `button_glyph` |
| title bar mode `"auto"` | `"on"` |
| layout `"floating"` | `"stacking"` |
| `input.window_snapping` | `layout.stacking.drop_zones` |
| keybind and hot-corner actions written `name:arg`, such as `workspace-switch:2` | `workspace-switch --index 2` |
| actions `window-snap`, `window-unsnap` | `window-set-region`, `window-clear-region` |

The removed `wait_for_redraw`, `animation.scratchpad.{scale,maximize,fullscreen}`
and `general.scratchpad_modal` get *Remove*; the finding says what replaces
them. A rule whose match has
an unknown key says that Umbriel drops the whole rule, and options whose
default changed in 1.0 (dimming of unfocused windows, blur passes) say so while
the configuration leaves them unset.

## Global shortcuts

Applications can register global shortcuts through Umbriel 1.0. The *Global
shortcuts* page edits `[global_shortcuts."<application>"]` and is shown when
Umbriel's schema has that section. It has one group per application with what
the running Umbriel reports (`umbriel global-shortcuts --json`: running or
remembered, the chord, conflicts, pending approval) and the overrides of the
configuration.

A chord is set, disabled or removed in a dialog with the key recorder of the
Keybinds page. It warns about chords Umbriel refuses (mouse, wheel, modifiers
alone, submaps) and about clashes with keybinds of the default submap, with
Umbriel's reserved chords (they win), with other overrides and with shortcuts
other applications hold. *Application editor…* opens the portal's editor
(`umbriel global-shortcuts-configure`).

## Permissions

The *Permissions* page lists the applications whose global shortcuts were
approved, and the remembered input-capture permissions (keyboard, pointer, how
long they last) of the running Umbriel. It revokes one or all after a question
(`global-shortcuts-revoke`, `input-capture-revoke`). Changes there take effect
at once; nothing is saved in the configuration. An Umbriel without these
commands gets a note instead.
