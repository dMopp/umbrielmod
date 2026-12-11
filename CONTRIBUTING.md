# Contributing

Thanks for helping! Bug reports, translations and pull requests are welcome.

## Development setup

```bash
git clone https://github.com/dMopp/umbrielmod
cd umbrielmod
uv venv --system-site-packages     # PyGObject/GTK come from the system
uv sync                            # tomlkit, pytest and ruff from uv.lock
uv run umbrielmod -c /path/to/a/copy/of/config.toml
uv run pytest
uv run ruff check                  # `uv run ruff check --fix` fixes most findings
```

Use a copy of your configuration while developing – saving writes to the file
you pass with `-c`. Source checkouts never update themselves.

The virtual environment needs `--system-site-packages`: PyGObject, GTK 4 and
libadwaita are not installed from PyPI. Without them only the backend tests run
and the tests marked `gtk` are skipped. UmbrielMod needs GTK ≥ 4.12 and
libadwaita ≥ 1.7 (Debian 13 or newer, Ubuntu 26.04 or newer).

With Nix, the dev shell has everything, including GTK, libadwaita and ruff:

```bash
nix develop -c python -m pytest -q
nix develop -c ruff check
nix flake check                    # builds the package and runs the tests
```

Regenerate the bundled option descriptions (`umbrielmod/data/docs.json`) from
an Umbriel checkout:

```bash
uv run python -m umbrielmod.docs /path/to/umbriel -v
```

### Website

The [project website](https://dmopp.github.io/umbrielmod/) is built with Hugo
from `website/` (pages in `website/content/`, layout in `website/layouts/`,
plain CSS). It uses the pictures in `media/` and the icon in `data/` directly
and reads the version from `umbrielmod/__init__.py`, so a release needs no
change to it. Its dev shell has Hugo and the W3C HTML checker:

```bash
nix develop .#website -c tools/website.py check   # build, check links, CSP rules and HTML
nix develop .#website -c tools/website.py serve   # http://127.0.0.1:8000/umbrielmod/
```

The site lives under the path `/umbrielmod/`: link pages in Markdown as
`/install#nixos` or `/docs/updates` (they are resolved, and a missing page
stops the build), never with a bare `/`. No inline styles or scripts and
nothing from other sites – the Content-Security-Policy blocks them, and the
check fails.

### Continuous integration

CI runs the tests in a Debian 13 container (the oldest supported libadwaita,
1.7), `ruff check`, `shellcheck`, `pip-audit` against `uv.lock` and `zizmor`
for the workflows. The *Pages* workflow builds and checks the website on pull
requests that touch it and publishes it from `main`. Dependencies are
installed with `uv sync --locked`, so change `pyproject.toml` and `uv.lock`
together (`uv lock`). Dependabot updates Python packages and actions;
`flake.lock` is updated by a weekly workflow that opens a pull request after
`nix flake check` passed.

`tomlkit` is capped below the next untested release because `config.py` uses
its private API. Raise the cap only after the tests pass with the new release.

The installer is checked with `shellcheck` in CI (Ubuntu's 0.9 and newer):

```bash
uvx --from shellcheck-py shellcheck install.sh tools/release.sh
```

## Pull requests

- Target the `main` branch. `main` is the development branch; users get
  tagged releases.
- Add a line to the **Unreleased** section of [CHANGELOG.md](CHANGELOG.md)
  (`Added`, `Changed`, `Fixed` or `Removed`).
- Keep the schema-driven approach: options come from
  `umbriel config schema --json`, so prefer improving generic widgets over
  hard-coding single options.
- Interface strings are English and wrapped in `_()`; see
  [docs/TRANSLATING.md](docs/TRANSLATING.md#for-maintainers). Run
  `uv run python -m umbrielmod.i18n extract` and `update` when you add strings;
  German translations are welcome but not required.
- `uv run pytest` and `uv run ruff check` must pass.

## Releases (maintainers)

Versions follow [Semantic Versioning](https://semver.org/). A release takes
two steps:

```bash
tools/release.sh 0.3.0 --push   # 1. release pull request
tools/release.sh --tag 0.3.0    # 2. after merging it: signed tag
```

`main` only accepts pull requests, so step 1 works on a branch: it moves the
Unreleased changelog entries to `0.3.0`, sets `__version__` and the version in
the README's install command, commits `Release v0.3.0` on `release-0.3.0`,
pushes it and opens the pull request with `gh` – or prints its link, title and
text. Merge it with any method.

Step 2 fetches `origin/main`, checks that it carries version `0.3.0`, creates
the annotated tag `v0.3.0` signed with your SSH key (`git tag -s`; needs
`git config gpg.format ssh` and `user.signingkey`), verifies it against
`data/allowed_signers` from `origin/main` and pushes it. The *Release* workflow
verifies the signature again and publishes the GitHub release with the
changelog section as notes; it never creates tags itself and fails on an
unsigned or foreign-signed tag. Installed copies offer the new release on their
next check and install it only if the tag verifies against their own
`data/allowed_signers`.

**Signing keys.** `data/allowed_signers` lists the keys allowed to sign
releases (`<email> namespaces="git" <public key>`). Installations trust the
list of the version they have installed, so a new or replaced key reaches users
only through a release signed with a key they already trust: add the new key in
a release signed with the old one, and remove the old key in a later release.
