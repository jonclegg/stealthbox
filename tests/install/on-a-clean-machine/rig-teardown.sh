#!/bin/sh
# Removes what rig.sh made: the machine, its image store, the work folder, the key copy.
set -eu
base=${SB2_BUILD:-$HOME/sb2-build}
docker rm -f sb2-clean-machine > /dev/null 2>&1 || true
if [ -f "$base/rig-work" ]; then
  work=$(cat "$base/rig-work")
  # The engine's files are root's: removed from inside a container.
  [ ! -d "$work/engine" ] || docker run --rm --name sb2-clean-machine-cleanup -v "$work:/test" --entrypoint rm stealthbox2:clean-machine -rf /test/engine
  rm -rf "$work" "$base/rig-work"
fi
docker rmi stealthbox2:clean-machine > /dev/null 2>&1 || true
rm -f "$base/secrets/openrouter.key"
echo "torn down"
