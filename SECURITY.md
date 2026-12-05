# Security Policy

## Supported versions

UmbrielMod is maintained by one person in their spare time. Security fixes are
made for the **latest release** only. Installations made by `install.sh` look
for new releases and offer them in the app (*Update vX.Y.Z available* →
*Install*), so a fix reaches users with the next release.

| Version                      | Supported |
| ---------------------------- | --------- |
| latest release               | ✅ |
| older releases               | ❌ |
| `main` branch (`--branch main`) | best effort – fixed on `main` first |

## Updates and release signatures

- **Signed tags.** From 0.6.1 on, every release tag `vX.Y.Z` is an annotated
  tag signed with the maintainer's SSH key, fingerprint
  `SHA256:UR317cJ2GpLZ+Bdd0ELiwbIkhUAIyZDPWTKYazMc0MY` (listed in
  [`data/allowed_signers`](data/allowed_signers) and as signing key on
  [GitHub](https://api.github.com/users/dMopp/ssh_signing_keys)). The Release
  workflow publishes a GitHub release only for a tag that verifies.
- **The updater** (installations made by `install.sh`) checks for a newer tag
  with `git ls-remote` on start and every six hours, and only *shows* what it
  found. Nothing is installed until you click *Install*. Then it fetches the
  tag – a tag that already exists locally is never replaced – and checks with
  `git verify-tag` that it is signed by a key in `data/allowed_signers` **of the
  installed version** (the copy in the new tag is not trusted) and that the
  signed tag object carries the release's name. Only then does it run the new
  version's `install.sh --install --skip-deps`, which checks the signature once
  more before switching the checkout. Unsigned, foreign-signed or altered tags
  are refused with a message.
- **Package installations** (Nix, the PKGBUILD, pip/pipx/uv) never update
  themselves. UmbrielMod only checks for a newer release tag (one
  `git ls-remote` against GitHub) and shows how to update with the package
  manager; it downloads and runs nothing, and the code that installs updates
  refuses to run there.
- **Development builds** (`install.sh --branch …`) are not signed. They are
  offered like releases but installed only after a warning that you confirm.
- **Switching it off:** *Menu → Check for updates automatically*, or start
  UmbrielMod with `UMBRIELMOD_NO_UPDATE=1`. *Menu → Check for updates* still
  checks on request.
- **Upgrade from 0.6.0:** 0.6.0 and older have no signing keys yet; they fetch
  0.6.1 with their old updater, which does not check signatures. From 0.6.1 on
  every update is verified.
- **Checking a tag yourself** (before a first install or the update to 0.6.1):

  ```bash
  v=0.6.1
  git clone --quiet --depth 1 --branch "v$v" https://github.com/dMopp/umbrielmod.git "umbrielmod-v$v"
  git -C "umbrielmod-v$v" -c gpg.ssh.allowedSignersFile=data/allowed_signers verify-tag "v$v"
  ```

  The output must say `Good "git" signature` with the fingerprint above;
  compare the fingerprint, because `data/allowed_signers` in the clone comes
  from the tag itself.
- **The installer** asks before it installs system packages with sudo or uv
  with the installer from astral.sh. Without a terminal and with `--install`
  the answer is "no" unless you pass `--yes`.

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

Report them privately through GitHub:
[**Report a vulnerability**](https://github.com/dMopp/umbrielmod/security/advisories/new)
(*Security* tab → *Report a vulnerability*).

Please include:

- the UmbrielMod version (*Menu → About*, or `git -C ~/.local/share/umbrielmod describe --tags`),
- your distribution and how UmbrielMod was installed (installer, `--branch main`, source checkout),
- steps to reproduce, and what an attacker gains,
- a proof of concept, if you have one.

### What happens next

- You get an acknowledgement within **7 days**.
- I assess the report and keep you updated in the advisory until it is resolved.
- If the report is accepted, the fix is released as a new version and a
  GitHub Security Advisory is published. You are credited unless you prefer not to be.
- If the report is declined, you get an explanation of why.

Please give me a reasonable amount of time to release a fix before you
disclose the issue publicly.

## Scope

UmbrielMod runs locally with your user's permissions. Reports are especially
welcome for:

- **Self-update and installer** – the updater runs the `install.sh` of a
  signed release tag from the installation's git origin; anything that lets a
  third party get code executed through `install.sh` or the update mechanism,
  or get past the signature check.
- **Configuration handling** – writing, validating, backing up and restoring
  config files: path traversal, writes outside the intended files, symlink
  attacks, loss of configuration, insecure temporary files.
- **Shader catalogue and documentation updates** – handling of the cloned
  repositories and the files installed from them (e.g. paths in shader
  metadata escaping the target directory).
- **Command execution** – injection into the commands UmbrielMod runs
  (`umbriel`, `git`).

Out of scope:

- vulnerabilities in **Umbriel** itself → report them to
  [noctalia-dev/umbriel](https://github.com/noctalia-dev/umbriel),
- the content of third-party shaders in the
  [community shader collection](https://github.com/noctalia-dev/community-umbriel-shaders),
- vulnerabilities in GTK, libadwaita, PyGObject, Python or other system packages,
- attacks that require an attacker to already control your user account or your
  GitHub account/repository settings.
