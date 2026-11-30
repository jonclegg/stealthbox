#!/bin/sh
# On the Mac: runs a shell command as tester in a login shell inside stealthbox-clean-machine on the host
# STEALTHBOX_TEST_HOST names (an ssh destination).
#     machine '<command>'
# stdout, stderr and the exit code pass through; a command still running after 110 seconds is ended.
set -u
[ $# -eq 1 ] || { echo "usage: machine '<command>'" >&2; exit 2; }
encoded=$(printf '%s' "$1" | base64 | tr -d '\n')
ssh -T "$STEALTHBOX_TEST_HOST" "docker exec -i -u tester -w /home/tester -e STEALTHBOX_TEST_COMMAND=$encoded stealthbox-clean-machine timeout -k 5 110 bash -lc 'eval \"\$(printf %s \"\$STEALTHBOX_TEST_COMMAND\" | base64 -d)\"'"
code=$?
if [ "$code" = 124 ] || [ "$code" = 137 ]; then
  echo "machine: the command was cut off at the 110 second limit" >&2
fi
exit "$code"
