---
title: Test Drive (Danger Zone)
description: >-
  Build an unreleased Umbriel – a pull request, branch or commit – with Nix or
  from source and try it on a copy of your configuration.
weight: 20
---

Umbriel Test Drive tries an unreleased Umbriel next to your installed one. The
page is hidden until you turn it on with *Menu → Show Test Drive (Danger Zone)*. It
builds with Nix (with flakes) where Nix is installed, and from source on Arch
Linux, Fedora, openSUSE Tumbleweed/Slowroll, Debian 13 (Trixie) or newer and
Ubuntu 26.04 or newer; where both work, you choose.

Why: many Umbriel changes wait in pull requests before they are merged. With
the Test Drive you try one on your own hardware and with your own
configuration – check that a fix works for you, or give feedback on a new
feature – before it lands, without touching the Umbriel you use every day.

![Test Drive: pull request #947 is entered, the risk is confirmed, the build runs with its log, and the page shows the start command ~/umbriel-pr-947.sh (the build is shortened in this recording)](media/test-drive.gif)

## At a glance

1. Turn the page on: *Menu → Show Test Drive (Danger Zone)*.
2. Enter a pull request (`#947`), a branch or a commit; the page shows what it
   is and pins it to its full commit.
3. Tick *I understand the risk*.
4. *Build…* – with Nix, or from source after the build dependencies are
   checked.
5. Start it: pick it on the login screen, or type the command the page shows,
   such as `~/umbriel-pr-947.sh`, on a text console (Ctrl+Alt+F3).
6. Change the build's copy of your configuration with *Edit for this build*.
7. *Remove* takes the build, its copy and its start command away again.

The sections below explain each step.

{{< note >}}
Building and starting a test build runs that author's code with your user
rights. UmbrielMod never starts a build by itself.
{{< /note >}}

## Danger zone

The page says so in red at the top: it builds code from pull requests,
branches and commits that nobody has checked for you and runs it as your
user, with access to your files. Builds, configuration copies and sessions are
kept apart as well as possible, but that cannot rule out damage. The first
build of each pull request, branch or commit needs the tick *I understand the
risk* (remembered per source); until then *Build…* stays locked.

## Pinned and built

The ref you enter is pinned to its full commit SHA (with title, author, state
and a diff link from GitHub when it can be reached) and built in the
background, with its log and *Cancel*. With Nix, `nix build --out-link` keeps
the build from garbage collection until you remove it.

## From source, without root

UmbrielMod fetches exactly that commit (one shared clone without file
contents, `git archive` per build), reads the build dependencies and their
versions from its `meson.build` and checks them with `pkg-config` before
anything is compiled. What is missing is listed with the command for pacman,
dnf, zypper or apt; *Install and build* installs it with pkexec, only when you
choose it. Meson then builds and installs Umbriel into the build's own prefix
in your home directory (about 10 MB); the object directory is removed
afterwards, the log is kept.

### Debian and Ubuntu

Debian testing/unstable and Ubuntu 26.10 have every build dependency in their
own repositories. Debian 13 and Ubuntu 26.04 lack wlroots 0.20 (Debian 13 also
newer libinput, libdrm and more): there the packages come from the NickH APT
repository that
[Umbriel's installation guide](https://docs.noctalia.dev/umbriel/installation/)
sets up, and UmbrielMod installs from its backports suite, for example
`apt-get install -t trixie-backports …`.

UmbrielMod never adds a repository itself. Before installing, it asks apt
which versions it would get; if one is too old for the commit, it installs
nothing and points to that guide.

## Kept up to date

A build says when its pull request or branch got new commits, was merged (and
into which branch) or was closed. *Build new state…* asks to build the new
head right away; afterwards UmbrielMod offers to remove the older build.

## On a copy of your configuration

Each build gets a writable copy of your whole configuration directory, without
what is never configuration (version control, caches, backups, `nix build`
out-links, UmbrielMod's own data). A directory holding far more than a
configuration (over 5,000 files or 100 MB, such as your home directory) is
refused.

*Check configuration* validates the copy with the build. *Edit for this build*
switches schema, validation and the edited file to the build and its copy, and
back to the system Umbriel; live previews, *Try* and *Keep these display
settings?* are off meanwhile, because they act on the running Umbriel.

## Starting a build

Each build has a start script. After a successful build UmbrielMod links it
into your home directory, so from a free text console (for example
{{< kbd "Ctrl+Alt+F3" >}}) there is little to type:

```bash
~/umbriel-pr-947.sh
```

Branches get `~/umbriel-<branch>.sh` (only letters, digits, `.`, `_` and `-`),
commits `~/umbriel-<sha7>.sh`. The link goes when the build is removed; a newer
build of the same pull request takes it over, and links whose build was
deleted by hand are cleaned up when UmbrielMod starts. A file of that name
that UmbrielMod did not make is never replaced: the page then shows the full
path, such as `~/.local/share/umbrielmod/builds/pr-947-8288835/start`.

It starts the build's `umbriel` on the copy with its own state, log and D-Bus
session. `start-umbriel` is not used: on systemd it starts the installed
`umbriel.service` and ignores `-c`.

### On the login screen

Outside NixOS, *Add to the login screen…* writes
`/usr/share/wayland-sessions/umbriel-test-<uid>-<id>.desktop` with pkexec,
named for example "Umbriel (test: PR #753 1a2b3c4)". It runs the same start
script, so the copy, the autostart choice and UmbrielMod come along. Your
default session and Umbriel's own `umbriel.desktop` are never touched.
Removing the build removes its entry; entries whose build is gone are listed
with *Remove…*. On NixOS the page shows a snippet for your configuration
instead.

### Quiet autostart

The programs your configuration autostarts each get a switch on the build, all
off at first, so the session you left keeps running undisturbed. The copy keeps
the full list; the choice only changes what the test session starts.

### UmbrielMod comes along

The test session opens UmbrielMod on the copy with the build's options,
focused and in front. There, previews, *Try* and the display-settings check act
on the build itself; log out to get back. It is always the UmbrielMod that
wrote the start script, also when you open it from a launcher in the session,
never an older one on `PATH`. If that one is gone (a `nix run` collected by the
garbage collector), the script says so and starts nothing.

## Removing a build

*Remove* deletes the build and its login-screen entry; with Nix, the next
garbage collection frees it. Builds live in `~/.local/share/umbrielmod/builds/`
(the shared clone in `builds/src`).
