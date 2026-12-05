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

### Continuous integration

CI runs the tests in a Debian 13 container (the oldest supported libadwaita,
1.7), `ruff check`, `shellcheck`, `pip-audit` against `uv.lock` and `zizmor`
for the workflows. Dependencies are installed with `uv sync --locked`, so
change `pyproject.toml` and `uv.lock` together (`uv lock`). Dependabot
updates Python packages and actions; `flake.lock` is updated by a weekly
workflow that opens a pull request after `nix flake check` passed.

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

Versions follow [Semantic Versioning](https://semver.org/). To release:

```bash
tools/release.sh 0.3.0 --push
```

`main` only accepts pull requests, so the script works on a branch: it moves
the Unreleased changelog entries to `0.3.0`, sets `__version__`, commits
`Release v0.3.0` on `release-0.3.0`, pushes it and opens the pull request with
`gh` – or prints its link, title and text. Merging the pull request (any merge
method) is the release: the *Release* workflow tags `v0.3.0` on `main` and
publishes the GitHub release with the changelog section as notes. Installed
copies pick up the new release on their next start.
