#!/bin/sh
# Umbriel Test Drive: source build of a real upstream state in a rootless
# podman container of each supported distribution. Nothing is installed on the
# host; packages are installed only inside the throwaway container.
#
#   tools/source-build-check.sh [arch|fedora|tumbleweed|slowroll|forky|sid|stonking|trixie|resolute ...] [-- REF]
#
# REF is what the page takes (main, #995, a SHA); default main. trixie (Debian
# 13) and resolute (Ubuntu 26.04) run twice: first with their own package
# sources only (the check must report wlroots 0.20 as unavailable and offer
# nothing to install), then with the NickH APT repository that Umbriel's
# installation guide sets up, from which the build must work.
set -eu

if [ "${1:-}" = --inside ]; then  # in the container, as root
  case $2 in
    arch) pacman -Syu --noconfirm --needed python python-tomlkit git >/dev/null ;;
    fedora) dnf -y -q install python3 python3-tomlkit git util-linux >/dev/null ;;
    forky|sid|stonking|trixie|resolute)
      export DEBIAN_FRONTEND=noninteractive
      apt-get update -qq && apt-get install -y -qq python3 python3-tomlkit git ca-certificates >/dev/null ;;
    *) zypper -n -q install python3 python3-tomlkit git shadow util-linux >/dev/null ;;
  esac
  useradd -m tester
  useradd -m other  # a second user: the start script must refuse to run for it
  # shellcheck disable=SC2016  # expanded by the shell su starts, with the variables it inherits
  step() { STEP=$1 su tester -s /bin/sh -c 'cd && exec python3 /src/tools/source-build-check.py "$STEP" "$REF"'; }
  case $2 in
    trixie|resolute)  # without the repository: reported, nothing to install
      step unavailable
      apt-get install -y -qq wget >/dev/null
      wget -q -O /tmp/nickh-archive-keyring.deb https://pkg.noctalia.dev/deb/nickh-archive-keyring.deb
      dpkg -i /tmp/nickh-archive-keyring.deb >/dev/null
      wget -q -O "/etc/apt/sources.list.d/noctalia-$2.sources" "https://pkg.noctalia.dev/deb/noctalia-$2.sources"
      apt-get update -qq ;;
  esac
  step check
  python3 /src/tools/source-build-check.py install
  step build
  python3 /src/tools/source-build-check.py foreign
  step remove
  exit 0
fi

here=$(cd "$(dirname "$0")/.." && pwd)
distros=""
ref=main
while [ $# -gt 0 ]; do
  case $1 in
    --) shift; ref=${1:-main}; break ;;
    *) distros="$distros $1" ;;
  esac
  shift
done
[ -n "$distros" ] || distros="arch fedora tumbleweed"

for d in $distros; do
  case $d in
    arch) image=docker.io/library/archlinux:latest ;;
    fedora) image=registry.fedoraproject.org/fedora:latest ;;
    tumbleweed) image=registry.opensuse.org/opensuse/tumbleweed:latest ;;
    slowroll) image=registry.opensuse.org/opensuse/slowroll:latest ;;
    forky|sid|trixie) image=docker.io/library/debian:$d ;;
    resolute) image=docker.io/library/ubuntu:26.04 ;;
    stonking) image=docker.io/library/ubuntu:26.10 ;;
    *) echo "unknown distribution: $d" >&2; exit 2 ;;
  esac
  echo "######## $d ($image), ref $ref"
  podman run --rm --name "claude-umbrielmod-source-build-$d" -v "$here:/src:ro" -e REF="$ref" "$image" \
    sh /src/tools/source-build-check.sh --inside "$d"
done
