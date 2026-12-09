#!/bin/sh
# Umbriel Test Drive: source build of a real upstream state in a rootless
# podman container of each supported distribution. Nothing is installed on the
# host; packages are installed only inside the throwaway container.
#
#   tools/source-build-check.sh [arch|fedora|tumbleweed|slowroll ...] [-- REF]
#
# REF is what the page takes (main, #995, a SHA); default main.
set -eu

if [ "${1:-}" = --inside ]; then  # in the container, as root
  case $2 in
    arch) pacman -Syu --noconfirm --needed python python-tomlkit git >/dev/null ;;
    fedora) dnf -y -q install python3 python3-tomlkit git util-linux >/dev/null ;;
    *) zypper -n -q install python3 python3-tomlkit git shadow util-linux >/dev/null ;;
  esac
  useradd -m tester
  useradd -m other  # a second user: the start script must refuse to run for it
  # shellcheck disable=SC2016  # expanded by the shell su starts, with the variables it inherits
  step() { STEP=$1 su tester -s /bin/sh -c 'cd && exec python3 /src/tools/source-build-check.py "$STEP" ${REF:+"$REF"}'; }
  step check
  python3 /src/tools/source-build-check.py install
  step build
  chmod o+x /home/tester  # the second user may reach the script; it is the script that refuses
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
    *) echo "unknown distribution: $d" >&2; exit 2 ;;
  esac
  echo "######## $d ($image), ref $ref"
  podman run --rm -v "$here:/src:ro" -e REF="$ref" "$image" sh /src/tools/source-build-check.sh --inside "$d"
done
