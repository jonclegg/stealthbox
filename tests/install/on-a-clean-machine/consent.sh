#!/bin/sh
# The consent rule, as the tester user on a clean machine with NO container engine (the image built
# with DOCKER=no): without STEALTHBOX_INSTALL_DOCKER=yes the installer changes nothing and exits 3;
# with it, it installs Docker Engine and carries on.
#
# UNRUN: written to be run on a Linux host with Docker by run.sh --without-docker. Installing
# Docker Engine inside a container has no systemd, so enabling the daemon may need this machine
# to start dockerd itself; expect to adjust the second half the first time it runs.
set -eu

export HOME=/home/tester
export STEALTHBOX_TARBALL_URL=file:///test/source/app.tar.gz
export STEALTHBOX_BIN_DIR="$HOME/.local/bin"
work=$(mktemp -d)

fail() {
  printf 'FAILED: %s\n' "$1" >&2
  exit 1
}

echo "--- without consent"
before=$(find "$HOME" -mindepth 1 | sort | tr '\n' ' ')
code=0
sh /test/source/install.sh --json > "$work/refused.out" 2> "$work/refused.err" || code=$?
[ "$code" = 3 ] || fail "the installer exited $code without consent, wanted 3"
grep -q '^STEALTHBOX_NEEDS: docker$' "$work/refused.err" || fail "no STEALTHBOX_NEEDS: docker line"
after=$(find "$HOME" -mindepth 1 | sort | tr '\n' ' ')
[ "$before" = "$after" ] || fail "the installer changed the home folder without consent"
command -v docker > /dev/null && fail "docker appeared without consent"

echo "--- with consent: it carries on in the background; run it again until it is done"
tries=0
code=0
while :; do
  tries=$((tries + 1))
  [ "$tries" -le 40 ] || fail "Docker was not installed after 40 runs"
  STEALTHBOX_INSTALL_DOCKER=yes sh /test/source/install.sh --json > "$work/consented.out" 2> "$work/consented.err" || code=$?
  state=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("state", ""))' "$work/consented.out" 2> /dev/null || true)
  [ "$state" = installing ] || break
  sleep 10
done
command -v docker > /dev/null || fail "docker is still not installed: $(cat "$work/consented.err")"
echo "THE CONSENT PATH PASSED (the box may still be starting: exit $code)"
