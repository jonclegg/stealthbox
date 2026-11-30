#!/bin/sh
# Removes what rig.sh made: the machine, its image store, the work folder, the key copy.
set -eu
base=${STEALTHBOX_TEST_BUILD:-$HOME/stealthbox-test-build}
docker rm -f stealthbox-clean-machine > /dev/null 2>&1 || true
if [ -f "$base/rig-work" ]; then
  work=$(cat "$base/rig-work")
  # The engine's files are root's: removed from inside a container.
  [ ! -d "$work/engine" ] || docker run --rm --name stealthbox-clean-machine-cleanup -v "$work:/test" --entrypoint rm stealthbox:clean-machine -rf /test/engine
  rm -rf "$work" "$base/rig-work"
fi
docker rmi stealthbox:clean-machine > /dev/null 2>&1 || true
rm -f "$base/secrets/openrouter.key"
echo "torn down"
