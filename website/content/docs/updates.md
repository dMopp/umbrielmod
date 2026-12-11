---
title: Updates and signatures
description: >-
  How UmbrielMod finds new releases, how to update each kind of installation,
  and how release signatures are checked.
weight: 40
---

## Update check

UmbrielMod looks for a newer
[release](https://github.com/dMopp/umbrielmod/releases) on start and every six
hours – one `git ls-remote`, no start-up delay, release tags only – and shows
*Update vX.Y.Z available*. Nothing is installed until you click.

Turn the checks off under *Menu → Check for updates automatically*, check by
hand with *Menu → Check for updates*, or start UmbrielMod with
`UMBRIELMOD_NO_UPDATE=1`.

## How to update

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
to copy; package installations never update themselves. The flake follows
`main`, so a build made between two releases already carries the next version
number and is only told about a newer release.

## Signed releases

From 0.6.1 on, every release tag `vX.Y.Z` is an annotated tag signed with the
maintainer's SSH key, fingerprint
`SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY`. The key is listed in
[`data/allowed_signers`](https://github.com/dMopp/umbrielmod/blob/main/data/allowed_signers)
and as signing key on [GitHub](https://api.github.com/users/dMopp/ssh_signing_keys).
The release workflow publishes a GitHub release only for a tag that verifies.

When you click *Install*, the updater of an installation made by the installer:

1. fetches the tag – a tag that already exists locally is never replaced,
2. checks with `git verify-tag` that it is signed by a key in
   `data/allowed_signers` **of the installed version** (the copy in the new tag
   is not trusted) and that the signed tag object carries the release's name,
3. only then runs the new version's `install.sh --install --skip-deps`, which
   checks the signature once more before switching the checkout.

Unsigned, foreign-signed or altered tags are refused with a message.
Development builds (`install.sh --branch …`) are not signed; they are offered
like releases but installed only after a warning that you confirm.

{{< note >}}
**Upgrading from 0.6.0:** 0.6.0 and older have no signing keys yet; they fetch
0.6.1 with their old updater, which does not check signatures. From 0.6.1 on
every update is verified.
{{< /note >}}

## Checking a tag yourself

Before a first install, check the tag you are about to run:

```bash
v={{< version >}}   # the newest release (signed from 0.6.1 on)
git clone --quiet --depth 1 --branch "v$v" https://github.com/dMopp/umbrielmod.git "umbrielmod-v$v"
git -C "umbrielmod-v$v" -c gpg.ssh.allowedSignersFile=data/allowed_signers verify-tag "v$v"
```

The output must say `Good "git" signature` with the fingerprint above. Compare
the fingerprint, because `data/allowed_signers` in the clone comes from the tag
itself.

## Reporting a vulnerability

Please do not open a public issue for security problems. Report them privately
through GitHub:
[Report a vulnerability](https://github.com/dMopp/umbrielmod/security/advisories/new).
Security fixes are made for the latest release; the
[security policy](https://github.com/dMopp/umbrielmod/blob/main/SECURITY.md)
describes what to include, what happens next and what is in scope.
