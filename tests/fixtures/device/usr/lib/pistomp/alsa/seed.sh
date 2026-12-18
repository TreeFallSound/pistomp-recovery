#!/bin/sh
# Fixture seed.sh: copies the packaged state within the fixture root.
set -e
case "$1" in
  iqaudio-codec) src=iqaudiocodec.state ;;
  hifiberry-dacplusadc) src=hifiberry.state ;;
  audioinjector-wm8731-audio) src=audioinjector.state ;;
  *) echo "unknown overlay $1" >&2; exit 2 ;;
esac
dir="$(dirname "$0")"
root="${PISTOMP_FIXTURE_ROOT:-$(cd "$dir/../../../.." && pwd)}"
[ -f "$root/usr/lib/pistomp/alsa/$src" ] || { echo "seed.sh: missing state file $dir/$src" >&2; exit 1; }
mkdir -p "$root/var/lib/alsa"
cp "$dir/$src" "$root/var/lib/alsa/asound.state"
