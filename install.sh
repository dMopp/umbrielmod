#!/usr/bin/env bash
# UmbrielMod installer – see the README for how to download it from a release
# tag and check the tag's signature first.
#
# Options:
#   --install     non-interactive install / update (asks nothing, answers "no")
#   --yes         answer "yes": install missing packages with sudo and uv from astral.sh
#   --uninstall   remove UmbrielMod (your Umbriel config is never touched)
#   --skip-deps   do not check or install system packages
#   --version X   install release X (e.g. 0.2.0; default: the latest release)
#   --branch X    follow branch X instead of releases (unsigned development builds)
set -euo pipefail

# Bash parses this whole group before running any of it: a truncated download
# cannot run half a script, and child processes cannot eat it from stdin.
{

REPO_URL="${UMBRIELMOD_REPO:-https://github.com/dMopp/umbrielmod.git}"
BRANCH=""
VERSION=""
if [[ "${HOME:-}" != /* ]]; then
  echo "HOME must be an absolute path" >&2
  exit 1
fi
# Unset, empty or relative values mean the default (XDG spec, as in paths.py):
# a relative path would make the rm -rf below run relative to the current directory.
if [[ "${XDG_DATA_HOME:-}" == /* ]]; then
  PREFIX="$XDG_DATA_HOME"
else
  PREFIX="$HOME/.local/share"
fi
# The self-update names the installation to update: XDG_DATA_HOME may be another
# one now than when it was installed.
UPDATE_DIR="${UMBRIELMOD_UPDATE_DIR:-}"
if [[ "$UPDATE_DIR" == /* ]]; then
  PREFIX="$(dirname "$UPDATE_DIR")"
  APP_DIR="$UPDATE_DIR"
else
  UPDATE_DIR=""
  APP_DIR="$PREFIX/umbrielmod"
fi
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$PREFIX/applications"
ICON_DIR="$PREFIX/icons/hicolor/scalable/apps"

MODE="interactive"
SKIP_DEPS=0
ASSUME_YES=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --install) MODE="install" ;;
    --uninstall) MODE="uninstall" ;;
    --skip-deps) SKIP_DEPS=1 ;;
    --yes) ASSUME_YES=1 ;;
    --branch|--version)
      if [[ $# -lt 2 || -z "$2" || "$2" == -* ]]; then echo "Option $1 needs a value" >&2; exit 2; fi
      if [[ "$1" == --branch ]]; then BRANCH="$2"; else VERSION="${2#v}"; fi
      shift ;;
    -h|--help) sed -n '2,11p' "$0" 2>/dev/null || true; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
if [[ -n "$VERSION" && ! "$VERSION" =~ ^[0-9]+(\.[0-9]+)*$ ]]; then
  echo "Invalid version: $VERSION" >&2
  exit 2
fi

if [[ -t 1 ]]; then
  B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'
else
  B=""; G=""; Y=""; R=""; N=""
fi
step()    { echo; echo "${B}==> $*${N}"; }
info()    { echo "    $*"; }
success() { echo "    ${G}✓${N} $*"; }
warn()    { echo "    ${Y}!${N} $*"; }
error()   { echo "    ${R}✗${N} $*" >&2; }
have()    { command -v "$1" >/dev/null 2>&1; }

# Desktop sessions often lack the directories uv is installed to.
export PATH="$PATH:$HOME/.local/bin:$HOME/.cargo/bin"

# Reading answers works even when the script is piped into bash. Without a
# terminal, and with --install, the answer is "no" unless --yes was given:
# nothing runs sudo or a downloaded script without someone agreeing to it.
ask() {
  local prompt="$1" reply
  if [[ "$ASSUME_YES" -eq 1 ]]; then return 0; fi
  if [[ "$MODE" == "install" ]] || ! { : </dev/tty; } 2>/dev/null; then
    info "$prompt – no (non-interactive; rerun with --yes to agree)"
    return 1
  fi
  read -r -p "    $prompt [Y/n] " reply </dev/tty || reply=""
  [[ -z "$reply" || "$reply" =~ ^[YyJj] ]]
}

# ----------------------------------------------------------------------------- uninstall

# UmbrielMod keeps what you made next to the program: your translations
# (locale), saved profiles and the builds of the Test Drive. Removes the rest
# of $APP_DIR; what is yours never moves, so nothing can go wrong with it.
remove_program() {
  [[ -d "$APP_DIR" ]] || return 0
  find "$APP_DIR/" -mindepth 1 -maxdepth 1 ! -name locale ! -name profiles ! -name builds -exec rm -rf {} +
}

uninstall() {
  step "Removing UmbrielMod"
  remove_program
  if [[ -d "$APP_DIR" ]] && ! rmdir "$APP_DIR" 2>/dev/null; then
    info "Kept your profiles, test builds and translations in $APP_DIR (delete it if you do not need them)"
  fi
  rm -f "$BIN_DIR/umbrielmod" "$DESKTOP_DIR/io.github.umbrielmod.desktop" "$ICON_DIR/io.github.umbrielmod.svg" \
    "$PREFIX/metainfo/io.github.umbrielmod.metainfo.xml"
  if have update-desktop-database; then
    update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
  fi
  success "Removed. Your Umbriel configuration and backups (~/.local/state/umbrielmod) were left untouched."
}

if [[ "$MODE" == "uninstall" ]]; then
  uninstall
  exit 0
fi

# ----------------------------------------------------------------------------- NixOS

# System packages and --system-site-packages venvs do not work on NixOS;
# the flake builds a wrapped package instead.
if [[ "$SKIP_DEPS" -eq 0 ]] && { [[ -e /etc/NIXOS ]] || grep -qs '^ID=nixos' /etc/os-release; }; then
  step "NixOS detected"
  info "Install UmbrielMod from its flake instead of this script:"
  info "  nix profile add github:dMopp/umbrielmod"
  info "or add it to your configuration (see the README, section NixOS)."
  info "Rerun with --skip-deps to use this installer anyway."
  exit 1
fi

# ----------------------------------------------------------------------------- dependencies

detect_pm() {
  for pm in apt-get pacman dnf zypper emerge xbps-install; do
    have "$pm" && { echo "$pm"; return; }
  done
  echo ""
}

as_root() {
  if [[ "$EUID" -eq 0 ]]; then "$@"
  elif have sudo; then sudo "$@"
  elif have doas; then doas "$@"
  else error "Neither sudo nor doas found. Install the packages as root, then rerun."; exit 1
  fi
}

install_packages() {
  local pm; pm="$(detect_pm)"
  case "$pm" in
    apt-get) as_root apt-get install -y python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 git curl ;;
    pacman) as_root pacman -S --needed --noconfirm python python-gobject python-cairo gtk4 libadwaita git curl ;;
    dnf) as_root dnf install -y python3 python3-gobject python3-cairo gtk4 libadwaita git curl ;;
    zypper) as_root zypper --non-interactive install python3 python3-gobject python3-gobject-cairo python3-gobject-Gdk typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 git curl ;;
    emerge) as_root emerge --noreplace dev-lang/python dev-python/pygobject dev-python/pycairo gui-libs/gtk gui-libs/libadwaita dev-vcs/git net-misc/curl ;;
    xbps-install) as_root xbps-install -y python3 python3-gobject python3-cairo gtk4 libadwaita git curl ;;
    *) error "No supported package manager found. Install Python 3, PyGObject, GTK 4, libadwaita and git manually, then rerun with --skip-deps."; exit 1 ;;
  esac
}

# Optional: GtkSourceView 5 gives the raw editor syntax highlighting and line numbers.
install_sourceview() {
  local pm; pm="$(detect_pm)"
  case "$pm" in
    apt-get) as_root apt-get install -y gir1.2-gtksource-5 ;;
    pacman) as_root pacman -S --needed --noconfirm gtksourceview5 ;;
    dnf) as_root dnf install -y gtksourceview5 ;;
    zypper) as_root zypper --non-interactive install typelib-1_0-GtkSource-5 ;;
    emerge) as_root emerge --noreplace gui-libs/gtksourceview:5 ;;
    xbps-install) as_root xbps-install -y gtksourceview5 ;;
    *) return 1 ;;
  esac
}

check_sourceview() {
  python3 - <<'PY' >/dev/null 2>&1
import gi
gi.require_version("GtkSource", "5")
from gi.repository import GtkSource
PY
}

check_python_gi() {
  python3 - <<'PY' >/dev/null 2>&1
import sys
assert sys.version_info >= (3, 12)
import cairo
import gi
gi.require_foreign("cairo")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, GdkPixbuf, Gtk
assert (Adw.MAJOR_VERSION, Adw.MINOR_VERSION) >= (1, 7)
assert (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 12)
PY
}

if [[ "$SKIP_DEPS" -eq 0 ]]; then
  step "Checking system packages"
  missing=0
  have python3 || { warn "python3 missing"; missing=1; }
  have git || { warn "git missing"; missing=1; }
  if have python3 && ! check_python_gi; then
    warn "Python ≥ 3.12 with PyGObject, pycairo, GTK ≥ 4.12 and libadwaita ≥ 1.7 not found"
    missing=1
  fi
  if [[ "$missing" -eq 1 ]]; then
    if ask "Install the missing packages with $(detect_pm) (needs sudo)?"; then
      install_packages
      check_python_gi || { error "Python ≥ 3.12, PyGObject, pycairo, GTK ≥ 4.12 or libadwaita ≥ 1.7 still missing. Your distribution may be too old."; exit 1; }
    else
      error "Cannot continue without these packages. Install them with your package manager"
      error "(see the README), or rerun with --yes to let this script install them with sudo."
      exit 1
    fi
  fi
  success "Python $(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))') with GTK 4 and libadwaita"

  if check_sourceview; then
    success "GtkSourceView 5 (syntax highlighting in the raw editor)"
  else
    warn "GtkSourceView 5 not found (optional): the raw editor works without it, but plain,"
    warn "without syntax highlighting and line numbers."
    if ask "Install GtkSourceView 5 with $(detect_pm) (needs sudo)?"; then
      # in a subshell: as_root exits when there is no sudo, and this package is not required
      if (install_sourceview) && check_sourceview; then
        success "GtkSourceView 5 installed"
      else
        warn "GtkSourceView 5 could not be installed; UmbrielMod works without it."
      fi
    fi
  fi

  if have umbriel; then
    success "$(umbriel --version)"
  else
    warn "'umbriel' is not on PATH. UmbrielMod needs it to read the schema and validate configs."
  fi

  if ! have uv; then
    warn "'uv' (Python environment manager) is not installed."
    if ask "Install uv with the official installer from astral.sh?"; then
      curl -LsSf https://astral.sh/uv/install.sh | sh
      export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    else
      info "Most distributions package uv (e.g. apt/dnf/pacman install uv)."
    fi
  fi
  if have uv; then
    success "$(uv --version)"
  else
    warn "Falling back to python3 -m venv"
  fi
fi

# ----------------------------------------------------------------------------- fetch

# Release channel (default): the newest vX.Y.Z tag. Branch channel: --branch NAME.
latest_release() {
  git ls-remote --tags --refs "$REPO_URL" 'v*' 2>/dev/null \
    | sed -n 's#.*refs/tags/v\([0-9][0-9.]*\)$#\1#p' | sort -V | tail -n 1
}

# A release tag must carry a valid SSH signature by a key in allowed_signers,
# and the signed tag object must have the tag's name (no renamed old tags).
verify_release() { # repo-dir tag allowed-signers-file
  local out
  out="$(LC_ALL=C git -C "$1" -c gpg.ssh.allowedSignersFile="$3" -c gpg.minTrustLevel=fully \
         verify-tag "refs/tags/$2" 2>&1)" || { printf '%s\n' "$out" >&2; return 1; }
  [[ "$out" == *'Good "git" signature for '* ]] || { printf '%s\n' "$out" >&2; return 1; }
  git -C "$1" cat-file tag "refs/tags/$2" | sed -n '1,/^$/p' | grep -xF "tag $2" >/dev/null
}

if [[ -n "$BRANCH" ]]; then
  CHANNEL="branch"
  REF="$BRANCH"
else
  CHANNEL="release"
  # a failed request is not "no release": that would install the unsigned main branch
  if [[ -z "$VERSION" ]] && ! VERSION="$(latest_release)"; then
    error "Could not ask $REPO_URL for the latest release. Is there a network connection?"
    exit 1
  fi
  if [[ -z "$VERSION" ]]; then
    warn "No release found – installing the main branch instead."
    CHANNEL="branch"; BRANCH="main"; REF="main"
  else
    REF="v$VERSION"
  fi
fi

# The Python environment of the checkout in the current directory.
prepare_environment() {
  # Reuse a working environment (updates run while UmbrielMod is open);
  # rebuild it only when it is missing or broken.
  if ! .venv/bin/python -c "import sys" >/dev/null 2>&1; then
    rm -rf .venv
    if have uv; then
      uv venv --quiet --system-site-packages --python "$(command -v python3)" .venv
    else
      python3 -m venv --system-site-packages .venv
    fi
  fi
  if have uv; then
    uv sync --quiet --no-dev --locked
  else
    # A venv made by uv has no pip. The dependencies come pinned with their
    # hashes from uv.lock; the checkout itself is put on the path instead of
    # being built (that would fetch the build backend unverified), and stays a
    # checkout because the self-update needs it.
    .venv/bin/python -m pip --version >/dev/null 2>&1 || .venv/bin/python -m ensurepip --upgrade
    reqs="$(mktemp)"
    .venv/bin/python tools/locked_requirements.py uv.lock > "$reqs"
    .venv/bin/python -m pip install --quiet --require-hashes --no-deps -r "$reqs" || return 1
    rm -f "$reqs"
    site="$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
    printf '%s\n' "$APP_DIR" > "$site/umbrielmod.pth"
  fi
}

# An update that fails after the switch puts the installed version back, with its dependencies.
PREVIOUS=""
restore_previous() {
  if [[ -n "$PREVIOUS" ]] && git -C "$APP_DIR" reset -q --hard "$PREVIOUS"; then
    error "The update failed; the version installed before stays installed."
    if ! (cd "$APP_DIR" && prepare_environment) >/dev/null 2>&1; then
      error "Its Python environment could not be restored; if it does not start, run install.sh again."
    fi
  fi
}
trap restore_previous EXIT

step "Fetching UmbrielMod ($REF)"
if [[ -n "$UPDATE_DIR" && ! -d "$APP_DIR/.git" ]]; then
  error "$APP_DIR is not an installation that can be updated."
  exit 1
fi
if [[ -d "$APP_DIR/.git" ]]; then
  if [[ "$CHANNEL" == "release" ]]; then
    # The signing keys of the installed version are the trust anchor; copy
    # them before anything of the new version is checked out.
    signers=""
    if [[ -f "$APP_DIR/data/allowed_signers" ]]; then
      signers="$(mktemp)"
      cp "$APP_DIR/data/allowed_signers" "$signers"
    fi
    # no --force: a tag that exists locally is never replaced silently
    git -C "$APP_DIR" fetch --depth 1 origin tag "$REF"
    if [[ -n "$signers" ]]; then
      if ! verify_release "$APP_DIR" "$REF" "$signers"; then
        rm -f "$signers"
        # or it would block the release once it is corrected
        git -C "$APP_DIR" tag -d "$REF" >/dev/null || true
        error "$REF is not signed by a trusted key – not installed."
        exit 1
      fi
      rm -f "$signers"
      success "$REF is signed by a trusted key"
    else
      warn "This installation predates signed releases; $REF is installed without a signature check."
    fi
    PREVIOUS="$(git -C "$APP_DIR" rev-parse HEAD)"
    git -C "$APP_DIR" reset --hard "refs/tags/$REF"
  else
    git -C "$APP_DIR" fetch --depth 1 origin "$REF"
    PREVIOUS="$(git -C "$APP_DIR" rev-parse HEAD)"
    git -C "$APP_DIR" reset --hard FETCH_HEAD
  fi
  success "Updated $APP_DIR"
else
  # Clone next to it: a failed download leaves what is there, and only what
  # you made (see remove_program) survives from an earlier directory.
  mkdir -p "$(dirname "$APP_DIR")"
  rm -rf "$APP_DIR.new"
  git clone --depth 1 --branch "$REF" "$REPO_URL" "$APP_DIR.new"
  remove_program
  mkdir -p "$APP_DIR"
  find "$APP_DIR.new" -mindepth 1 -maxdepth 1 -exec mv -t "$APP_DIR" {} +
  rmdir "$APP_DIR.new"
  success "Cloned to $APP_DIR"
fi

# ----------------------------------------------------------------------------- environment

step "Preparing the Python environment"
cd "$APP_DIR"
prepare_environment
# from outside the checkout, or this would find the sources instead of the install
(cd / && "$APP_DIR/.venv/bin/python" -c "import umbrielmod, tomlkit") || { error "Environment check failed"; exit 1; }
PREVIOUS=""  # the new version runs
success "Environment ready"

# ----------------------------------------------------------------------------- launcher

step "Installing launcher and desktop entry"
mkdir -p "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR"
{
  echo '#!/usr/bin/env bash'
  echo '# Generated by the UmbrielMod installer. The variables enable the self-update and the Test Drive.'
  echo 'export UMBRIELMOD_MANAGED=1'
  printf 'export UMBRIELMOD_CHANNEL=%q\n' "$CHANNEL"
  printf 'export UMBRIELMOD_BRANCH=%q\n' "$BRANCH"
  printf 'export UMBRIELMOD_LAUNCHER=%q\n' "$BIN_DIR/umbrielmod"
  # the Umbriel Test Drive starts exactly this UmbrielMod in a test session
  printf 'export UMBRIELMOD_EXE=%q\n' "$BIN_DIR/umbrielmod"
  # shellcheck disable=SC2016 # "$@" belongs to the launcher
  printf 'exec %q -m umbrielmod "$@"\n' "$APP_DIR/.venv/bin/python"
} > "$BIN_DIR/umbrielmod"
chmod +x "$BIN_DIR/umbrielmod"
install -m 644 "$APP_DIR/data/io.github.umbrielmod.svg" "$ICON_DIR/io.github.umbrielmod.svg"
# Exec= as a quoted desktop-entry argument (no sed: the path may contain
# characters sed would interpret): \ " ` $ are escaped, the string-level
# escape doubles the backslashes, and % becomes %%.
exec_path="$BIN_DIR/umbrielmod"
exec_path="${exec_path//\\/\\\\\\\\}"
exec_path="${exec_path//\"/\\\\\"}"
exec_path="${exec_path//\`/\\\\\`}"
exec_path="${exec_path//\$/\\\\\$}"
exec_path="${exec_path//%/%%}"
while IFS= read -r line || [[ -n "$line" ]]; do
  if [[ "$line" == Exec=* ]]; then
    printf 'Exec="%s"\n' "$exec_path"
  else
    printf '%s\n' "$line"
  fi
done < "$APP_DIR/data/io.github.umbrielmod.desktop" > "$DESKTOP_DIR/io.github.umbrielmod.desktop"
# AppStream metadata (software centres); releases before 0.7.0 have none.
if [[ -f "$APP_DIR/data/io.github.umbrielmod.metainfo.xml" ]]; then
  mkdir -p "$PREFIX/metainfo"
  install -m 644 "$APP_DIR/data/io.github.umbrielmod.metainfo.xml" "$PREFIX/metainfo/io.github.umbrielmod.metainfo.xml"
fi
if have update-desktop-database; then
  update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
fi
if have gtk-update-icon-cache; then
  gtk-update-icon-cache -q "$PREFIX/icons/hicolor" >/dev/null 2>&1 || true
fi
success "Command: $BIN_DIR/umbrielmod"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR is not on your PATH – add it to start 'umbrielmod' from a terminal." ;;
esac

step "Done"
info "Start UmbrielMod from your launcher or run: umbrielmod"
info "UmbrielMod looks for signed updates and asks before installing one"
info "(Menu → Check for updates automatically); you can also re-run this installer."
info "Remove with --uninstall."

}
