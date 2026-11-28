#!/bin/sh
# The agent-driven conversation of AGENTS.md, step by step, as the tester user on a clean machine
# that has Docker. It runs the same commands the document gives a bot and asserts the outcomes.
#
#   conversation.sh                 the whole conversation (needs /test/secrets/openrouter-key)
#   conversation.sh --without-key   up to the model key, for a run with no OpenRouter account
#
# Expects: /test/source/app.tar.gz (a tarball of the repository), /test/source/install.sh, optionally
# /test/source/image.tar (a `docker save` of the box image), /test/secrets/openrouter-key.
set -eu

without_key=no
[ "${1:-}" != --without-key ] || without_key=yes
export HOME=/home/tester
export STEALTHBOX_TARBALL_URL=file:///test/source/app.tar.gz
export STEALTHBOX_BIN_DIR="$HOME/.local/bin"
export PATH="$STEALTHBOX_BIN_DIR:$PATH"
# A bot's shell may stop a command after two minutes: no step may take longer.
step_limit=110

fail() {
  printf 'FAILED: %s\n' "$1" >&2
  exit 1
}

# json FILE EXPRESSION: prints a value from the JSON in FILE (Python, with `data` the object).
json() {
  python3 -c 'import json, sys
data = json.load(open(sys.argv[1]))
print(eval(sys.argv[2]))' "$1" "$2"
}

# run NAME COMMAND...: runs a command, keeps stdout in $work/NAME.out, its exit code in $code,
# and fails when it took longer than a bot's shell would wait.
run() {
  name=$1
  shift
  started=$(date +%s)
  code=0
  "$@" > "$work/$name.out" 2> "$work/$name.err" || code=$?
  elapsed=$(($(date +%s) - started))
  [ "$elapsed" -le "$step_limit" ] || fail "$name took ${elapsed}s, longer than a bot's shell waits"
  printf '%s: exit %s in %ss\n' "$name" "$code" "$elapsed"
}

work=$(mktemp -d)
mkdir -p "$HOME/secrets"
[ -f "$HOME/secrets/console-password" ] || python3 -c 'import secrets; print(secrets.token_urlsafe(24))' > "$HOME/secrets/console-password"

if [ -f /test/source/image.tar ]; then
  # Whatever it was saved as, it is the image an install without a release runs.
  loaded=$(docker load -i /test/source/image.tar | sed -n 's/^Loaded image: //p')
  [ -n "$loaded" ] || fail "/test/source/image.tar held no tagged image"
  docker tag "$loaded" stealthbox2:local
fi

echo "--- step 2: the installer, then start until ready"
run install sh /test/source/install.sh --json
[ "$code" = 0 ] || fail "the installer exited $code: $(cat "$work/install.err")"
tries=0
state=$(json "$work/install.out" 'data["state"]')
while [ "$state" != ready ]; do
  tries=$((tries + 1))
  [ "$tries" -le 30 ] || fail "the box was not ready after 30 starts"
  [ "$state" = starting ] || fail "unexpected state $state: $(cat "$work/install.out")"
  sleep 10
  run start stealthbox start --json
  [ "$code" = 0 ] || fail "start exited $code: $(cat "$work/start.err")"
  state=$(json "$work/start.out" 'data["state"]')
done
command -v stealthbox > /dev/null || fail "stealthbox is not on the PATH"

echo "--- step 1 again: status says it is up, with no model key (optional)"
run status stealthbox status --json
[ "$code" = 0 ] || fail "status exited $code, wanted 0 (the model key is optional)"
[ "$(json "$work/status.out" 'data["ready"]')" = True ] || fail "status said not ready"
[ "$(json "$work/status.out" 'data["model_key_set"]')" = False ] || fail "the key was already set"
json "$work/status.out" 'data["next"]' | grep -qF "stealthbox key" || fail "status did not say how to add the key"

echo "--- awkward arguments reach the client exactly"
# shellcheck disable=SC2016  # the dollar sign is part of the argument on purpose
awkward='a & b | c < d > e "quoted" $HOME'
run awkward stealthbox help "$awkward"
[ "$code" = 2 ] || fail "help with an unknown topic exited $code, wanted 2"
grep -qF "$awkward" "$work/awkward.err" || fail "the argument did not arrive unchanged: $(cat "$work/awkward.err")"

if [ "$without_key" = yes ]; then
  echo "--- stopped before the key, as asked"
else
  echo "--- step 5: the model key, on a one-time link"
  run key stealthbox key --json
  [ "$code" = 0 ] || fail "key exited $code"
  python3 /test/scripts/owner.py key "$(json "$work/key.out" 'data["url"]')" /test/secrets/openrouter-key
  run status stealthbox status --json
  [ "$code" = 0 ] || fail "status exited $code after the key was set"
  [ "$(json "$work/status.out" 'data["model_key_set"]')" = True ] || fail "the key was not saved"
fi

echo "--- step 6: the console password, on a one-time link"
run password stealthbox password --json
[ "$code" = 0 ] || fail "password exited $code"
python3 /test/scripts/owner.py password "$(json "$work/password.out" 'data["url"]')" "$HOME/secrets/console-password"
run status stealthbox status --json
[ "$(json "$work/status.out" 'data["console_password_set"]')" = True ] || fail "the console password was not saved"

echo "--- step 7: smoke test, carried on with --run when it is still going"
run smoke stealthbox smoke example.com --json
smoke_state=$(json "$work/smoke.out" 'data.get("state")')
smoke_run=$(json "$work/smoke.out" 'data.get("run")')
tries=0
while [ "$smoke_state" = running ]; do
  tries=$((tries + 1))
  [ "$tries" -le 10 ] || fail "the smoke run did not finish"
  run smoke stealthbox smoke --run "$smoke_run" --json
  smoke_state=$(json "$work/smoke.out" 'data.get("state")')
done
[ "$code" = 0 ] || fail "smoke exited $code: $(cat "$work/smoke.out")"
[ "$(json "$work/smoke.out" 'data["results"][0]["reached"]')" = True ] || fail "example.com was not reached"
screenshot=$(json "$work/smoke.out" 'data["results"][0]["screenshot"]')
[ -n "$screenshot" ] || fail "no screenshot was named"
# Named where this computer has it, not inside the box.
[ -f "$screenshot" ] || fail "the screenshot is not on this computer: $screenshot"

if [ "$without_key" = no ]; then
  echo "--- using it: a goal, waited on until it stops"
  run chat stealthbox chat "Open example.com and tell me the heading on the page." --json
  task=$(json "$work/chat.out" 'data["task"]["id"]')
  tries=0
  while [ "$(json "$work/chat.out" 'data["task"]["state"]')" = working ]; do
    tries=$((tries + 1))
    [ "$tries" -le 10 ] || fail "the task did not stop"
    run chat stealthbox wait "$task" --seconds 90 --json
  done
  [ "$code" = 0 ] || fail "the task did not end well: $(cat "$work/chat.out")"
  [ "$(json "$work/chat.out" 'data["task"]["result"]["outcome"]')" = "done" ] || fail "the task was not done"
  run close stealthbox close "$task" --json
  [ "$code" = 0 ] || fail "close exited $code"
fi

echo "--- sharing the console, then stopping it"
run share stealthbox share --json
[ "$code" = 0 ] || fail "share exited $code: $(cat "$work/share.out")"
case "$(json "$work/share.out" 'data["console_url"]')" in https://*) ;; *) fail "the share link is not https" ;; esac
run unshare stealthbox unshare --json
[ "$code" = 0 ] || fail "unshare exited $code"

echo "--- an update keeps the settings and the data, and the box comes back"
printf '\nSTEALTHBOX_REST_SECONDS=301\n' >> "$HOME/.stealthbox2/app/box/.env"
run update stealthbox update --json
[ "$code" = 0 ] || fail "update exited $code: $(cat "$work/update.err")"
[ -d "$HOME/.stealthbox2/app.previous" ] || fail "update kept no previous copy"
grep -q 'STEALTHBOX_REST_SECONDS=301' "$HOME/.stealthbox2/app/box/.env" || fail "update lost the settings"
while [ "$(json "$work/update.out" 'data["state"]')" != ready ]; do
  sleep 10
  run update stealthbox start --json
done

echo "--- stop and start"
run stop stealthbox stop --json
[ "$code" = 0 ] || fail "stop exited $code"
[ -z "$(docker ps -q --filter name=stealthbox2)" ] || fail "the box is still running after stop"
run start stealthbox start --json
[ "$code" = 0 ] || fail "start exited $code"
[ "$(json "$work/start.out" 'data["state"]')" = ready ] || [ "$(json "$work/start.out" 'data["state"]')" = starting ] || fail "start did not report a state"

echo "THE CONVERSATION PASSED"
