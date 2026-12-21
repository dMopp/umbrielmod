---
title: Installation and downloads
description: >-
  The installer for most distributions, the Nix flake with its binary cache, a
  PKGBUILD for Arch Linux, or a source checkout.
---

The newest release is **v{{< version >}}**. Downloads, release notes and all
earlier versions are on the
[releases page](https://github.com/dMopp/umbrielmod/releases/latest); what
changed between versions is in the
[changelog](https://github.com/dMopp/umbrielmod/blob/main/CHANGELOG.md).

## Requirements

- Umbriel on `PATH` (for the schema, validation and live preview). Umbriel
  1.0 is supported, and older versions keep working: pages, options and checks
  follow the schema of the installed Umbriel.
- Any distribution Umbriel is packaged for works: Arch, Fedora, openSUSE
  Tumbleweed/Slowroll, Debian Trixie or newer, Ubuntu 26.04 or newer, NixOS.
- Python 3.12+, PyGObject with pycairo, GTK ≥ 4.12, libadwaita ≥ 1.7.
  UmbrielMod checks this at start and explains what is missing.
- git, for the shader catalogue, the docs update and the update check.
- Optional: GtkSourceView 5 with its GObject introspection data, for syntax
  highlighting and line numbers in the raw editor.

## Installer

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

| Option | Effect |
| --- | --- |
| `--install` | non-interactive install or update; questions are answered with "no" |
| `--yes` | agree to installing system packages with sudo and uv from astral.sh |
| `--version X.Y.Z` | install that release (default: the latest release) |
| `--skip-deps` | do not check or install system packages |
| `--uninstall` | remove UmbrielMod; your Umbriel configuration is never touched |
| `--branch main` | follow the development branch instead of releases (**unsigned** builds; each update asks after a warning) |

### Check the release first

Every release tag from 0.6.1 on is signed with the maintainer's SSH key,
fingerprint `SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY`. It is also
listed as signing key on
[GitHub](https://api.github.com/users/dMopp/ssh_signing_keys), which shows the
tags as *Verified*. To check a tag before running anything from it:

```bash
git clone --quiet --depth 1 --branch v{{< version >}} https://github.com/dMopp/umbrielmod.git umbrielmod-v{{< version >}}   # the newest release
cd umbrielmod-v{{< version >}}
git -c gpg.ssh.allowedSignersFile=data/allowed_signers verify-tag v{{< version >}}
# → Good "git" signature for … with ED25519 key SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY
bash install.sh --version {{< version >}}
```

Compare the fingerprint in the output with the one above: `data/allowed_signers`
comes from the tag itself, so only the fingerprint tells you who signed it.

### Debian and Ubuntu

UmbrielMod needs libadwaita 1.7 or newer, so Debian 13 "Trixie" or newer and
Ubuntu 26.04 or newer. The installer installs what is missing with apt after
asking:

```bash
sudo apt install python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 git curl
sudo apt install gir1.2-gtksource-5   # optional: highlighting in the raw editor
```

## NixOS and Nix

The installer does not apply to NixOS; use the flake.

### Binary cache (recommended)

Builds of `main` and of every release for x86_64-linux are in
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

### Install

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

### Home Manager and hjem

A `config.toml` generated by Home Manager or hjem (`programs.umbriel.settings`)
is a read-only link into the Nix store. On saving, UmbrielMod offers to replace
the link with a writable copy (after a backup; the Nix store is not touched).
Home Manager or hjem may then complain about the copy or put the link back on
the next switch, dropping your edits – carry the settings you want to keep over
to your Nix configuration.

## Arch Linux

A PKGBUILD lies in
[`packaging/aur`](https://github.com/dMopp/umbrielmod/tree/main/packaging/aur);
the package is not in the AUR yet. It builds the newest release tag and checks
the tag's SSH signature first (makepkg itself only verifies GnuPG signatures).
`umbriel` comes from the AUR (`umbriel-git`); install it first.

```bash
git clone https://github.com/dMopp/umbrielmod
cd umbrielmod/packaging/aur
makepkg -si
```

## Other distribution packages

Packagers can use the AppStream metadata
[`data/io.github.umbrielmod.metainfo.xml`](https://github.com/dMopp/umbrielmod/blob/main/data/io.github.umbrielmod.metainfo.xml)
(install it to `/usr/share/metainfo`) next to the desktop entry and the icon.
GtkSourceView 5 is packaged as `gir1.2-gtksource-5` on Debian and Ubuntu,
`gtksourceview5` on Arch, Fedora and Void, `typelib-1_0-GtkSource-5` on
openSUSE and `gui-libs/gtksourceview:5` on Gentoo.

## From source

```bash
git clone https://github.com/dMopp/umbrielmod
cd umbrielmod
uv venv --system-site-packages   # PyGObject/GTK come from the system
uv sync
uv run umbrielmod                # or: uv run umbrielmod -c /path/to/config.toml
```

Source checkouts never update themselves. Tests, the Nix dev shell and how
releases are made are described in
[CONTRIBUTING.md](https://github.com/dMopp/umbrielmod/blob/main/CONTRIBUTING.md).

## Updating

How to update depends on how UmbrielMod was installed; see
[Updates and signatures](/docs/updates).
