#!/usr/bin/env bash
# Make a release in two steps.
#
# 1. tools/release.sh X.Y.Z [--push]
#    main only accepts pull requests, so this works on a branch: it moves the
#    "Unreleased" CHANGELOG section to X.Y.Z, sets __version__ and commits
#    "Release vX.Y.Z" on release-X.Y.Z. With --push the branch is pushed and the
#    pull request is opened (with gh) or its title and text are printed.
#
# 2. tools/release.sh --tag X.Y.Z   (after the pull request is merged)
#    Creates the signed, annotated tag vX.Y.Z on the current origin/main
#    (git tag -s, with your SSH signing key), verifies it against
#    data/allowed_signers and pushes it. The Release workflow verifies the
#    signature again and publishes the GitHub release; installations only
#    offer releases whose tag verifies.
set -euo pipefail

usage() {
  echo "usage: $0 X.Y.Z [--push]" >&2
  echo "       $0 --tag X.Y.Z" >&2
  exit 2
}

mode="prepare"
if [[ "${1:-}" == "--tag" ]]; then
  mode="tag"
  shift
fi
version="${1:-}"
version="${version#v}"
push="${2:-}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || usage
cd "$(dirname "$0")/.."

if [[ "$mode" == "tag" ]]; then
  tag="v$version"
  git fetch -q origin main --tags
  if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
    echo "error: tag $tag exists" >&2
    exit 1
  fi
  code="$(git show origin/main:umbrielmod/__init__.py | sed -n 's/^__version__ = "\(.*\)"/\1/p')"
  if [[ "$code" != "$version" ]]; then
    echo "error: origin/main has version $code, not $version – merge the release pull request first" >&2
    exit 1
  fi
  grep -q "^## \[$version\]" <<< "$(git show origin/main:CHANGELOG.md)" \
    || { echo "error: CHANGELOG.md on origin/main has no section for $version" >&2; exit 1; }
  [[ "$(git config gpg.format || true)" == "ssh" ]] \
    || { echo "error: set up SSH signing first (git config gpg.format ssh, user.signingkey)" >&2; exit 1; }
  signers="$(mktemp)"
  trap 'rm -f "$signers"' EXIT
  git show origin/main:data/allowed_signers > "$signers"
  git tag -s -m "UmbrielMod $version" "$tag" origin/main
  if ! git -c gpg.ssh.allowedSignersFile="$signers" verify-tag "$tag"; then
    git tag -d "$tag" >/dev/null
    echo "error: $tag does not verify against data/allowed_signers – is your key listed there?" >&2
    exit 1
  fi
  git push origin "refs/tags/$tag"
  echo "Pushed signed tag $tag. The Release workflow publishes the GitHub release."
  exit 0
fi

[[ -z "$(git status --porcelain)" ]] || { echo "error: working tree not clean" >&2; exit 1; }
[[ "$(git rev-parse --abbrev-ref HEAD)" == "main" ]] || { echo "error: release from main" >&2; exit 1; }
git fetch -q origin main --tags
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || { echo "error: main differs from origin/main – pull first" >&2; exit 1; }
if git rev-parse -q --verify "refs/tags/v$version" >/dev/null; then
  echo "error: tag v$version exists" >&2
  exit 1
fi
branch="release-$version"

python3 - "$version" "$(date +%F)" <<'PY'
import re, sys
from pathlib import Path

version, date = sys.argv[1], sys.argv[2]
cl = Path("CHANGELOG.md")
text = cl.read_text()
head, sep, rest = text.partition("## [Unreleased]\n")
if not sep:
    sys.exit("error: CHANGELOG.md has no '## [Unreleased]' section")
body, nxt, tail = rest.partition("\n## [")
if not body.strip():
    sys.exit("error: the Unreleased section is empty – describe the changes first")
previous = re.match(r"([0-9.]+)\]", tail).group(1) if tail else None
text = f"{head}## [Unreleased]\n\n## [{version}] - {date}\n{body.rstrip()}\n\n" + (nxt.lstrip("\n") + tail if tail else "")
repo = "https://github.com/dMopp/umbrielmod"

# AppStream: the new release goes first in <releases> (checked before anything is written)
meta = Path("data/io.github.umbrielmod.metainfo.xml")
meta_text = meta.read_text()
if f'<release version="{version}"' in meta_text:
    sys.exit(f"error: {meta} already lists release {version}")
entry = (f'<release version="{version}" date="{date}">\n'
         f'      <url type="details">{repo}/releases/tag/v{version}</url>\n'
         f'    </release>\n    ')
meta_text, found = re.subn(r"(<releases>\n[ \t]*)", lambda m: m.group(1) + entry, meta_text, count=1)
if not found:
    sys.exit(f"error: {meta} has no <releases> element")

# AUR package: build the new tag; pkgrel starts again at 1
aur = {}
for name, rules in {
    "packaging/aur/PKGBUILD": [(r"^pkgver=.*$", f"pkgver={version}"), (r"^pkgrel=.*$", "pkgrel=1")],
    "packaging/aur/.SRCINFO": [(r"^(\s*pkgver = ).*$", rf"\g<1>{version}"), (r"^(\s*pkgrel = ).*$", r"\g<1>1"),
                               (r"#tag=v[0-9.]+", f"#tag=v{version}")],
}.items():
    pkg_text = Path(name).read_text()
    for pattern, repl in rules:
        pkg_text, found = re.subn(pattern, repl, pkg_text, flags=re.M)
        if not found:
            sys.exit(f"error: {name} has no match for {pattern}")
    aur[name] = pkg_text
meta.write_text(meta_text)
for name, pkg_text in aur.items():
    Path(name).write_text(pkg_text)

text = re.sub(r"^\[Unreleased\]: .*$", f"[Unreleased]: {repo}/compare/v{version}...HEAD", text, flags=re.M)
link = f"[{version}]: {repo}/compare/v{previous}...v{version}" if previous else f"[{version}]: {repo}/releases/tag/v{version}"
text = re.sub(r"^(\[Unreleased\]: .*)$", r"\1\n" + link, text, count=1, flags=re.M)
cl.write_text(text)

readme = Path("README.md")  # the signature check names the newest release
text = re.sub(r"^v=[0-9.]+(?=   # the newest release)", f"v={version}", readme.read_text(), flags=re.M)
text = re.sub(r"(?<=in fish, write `set v )[0-9.]+(?=`)", version, text)
readme.write_text(text)

init = Path("umbrielmod/__init__.py")
init.write_text(re.sub(r'^__version__ = ".*"$', f'__version__ = "{version}"', init.read_text(), flags=re.M))
PY

git switch -q -c "$branch"
git add CHANGELOG.md README.md umbrielmod/__init__.py data/io.github.umbrielmod.metainfo.xml packaging/aur/PKGBUILD packaging/aur/.SRCINFO
git commit -q -m "Release v$version"
notes="$(awk -v v="$version" 'index($0, "## [" v "]") == 1 {f=1; next} /^## \[/ {f=0} f' CHANGELOG.md | sed -e '/./,$!d')"
git switch -q main
echo "Created $branch with commit \"Release v$version\"."
echo "After merging it: tools/release.sh --tag $version"

title="Release v$version"
body="Release UmbrielMod $version.

After merging (any merge method works), \`tools/release.sh --tag $version\`
creates the signed tag \`v$version\` on main; the Release workflow then
publishes the GitHub release with these notes:

$notes"

if [[ "$push" != "--push" ]]; then
  echo "Push with: git push -u origin $branch"
  exit 0
fi
git push -q -u origin "$branch"
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  gh pr create --base main --head "$branch" --title "$title" --body "$body"
else
  echo
  echo "Open the pull request: https://github.com/dMopp/umbrielmod/pull/new/$branch"
  echo
  echo "Title: $title"
  echo
  echo "$body"
fi
