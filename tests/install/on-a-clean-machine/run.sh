#!/bin/sh
# Run the clean-machine tests on a Linux host that has Docker. UNRUN: nothing here has been executed.
#
#     run.sh                    install and run the whole conversation (needs OPENROUTER_KEY_FILE)
#     run.sh --without-key      the conversation up to the model key
#     run.sh --without-docker   the consent rule, on a machine with no container engine
#
# The machine is a privileged container with its own Docker engine and an empty image store
# (machine/), removed at the end. The repository's working tree is what gets installed
# (git archive HEAD), and STEALTHBOX_BOX_IMAGE_TAR may name a `docker save` of the box image so
# the machine does not build it.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repository=$(cd "$here/../../.." && pwd)
mode=${1:-}
machine=stealthbox-clean-machine
work=$(mktemp -d)
trap 'docker rm -f "$machine" > /dev/null 2>&1 || true; rm -rf "$work"' EXIT

mkdir -p "$work/source" "$work/secrets"
git -C "$repository" archive --format=tar.gz --prefix=stealthbox/ -o "$work/source/app.tar.gz" HEAD
cp "$repository/install.sh" "$work/source/install.sh"
[ -z "${STEALTHBOX_BOX_IMAGE_TAR:-}" ] || cp "$STEALTHBOX_BOX_IMAGE_TAR" "$work/source/image.tar"
if [ -n "${OPENROUTER_KEY_FILE:-}" ]; then
  # A file only the tester reads, never an argument or a log line.
  cp "$OPENROUTER_KEY_FILE" "$work/secrets/openrouter-key"
  chmod 644 "$work/secrets/openrouter-key"
fi
if [ "$mode" != --without-key ] && [ "$mode" != --without-docker ] && [ ! -f "$work/secrets/openrouter-key" ]; then
  echo "Set OPENROUTER_KEY_FILE to a file holding an OpenRouter key, or use --without-key." >&2
  exit 2
fi

docker_argument=yes
[ "$mode" != --without-docker ] || docker_argument=no
docker build -q --build-arg "DOCKER=$docker_argument" -t stealthbox-clean-machine "$here/machine" > /dev/null
docker rm -f "$machine" > /dev/null 2>&1 || true
docker run -d --privileged --name "$machine" --hostname clean-machine \
  -v "$work/source:/source:ro" -v "$work/secrets:/secrets:ro" -v "$here:/scripts:ro" \
  stealthbox-clean-machine > /dev/null
if [ "$docker_argument" = yes ]; then
  for _ in $(seq 60); do
    docker exec "$machine" docker info > /dev/null 2>&1 && break
    sleep 2
  done
  docker exec "$machine" docker info > /dev/null
fi

if [ "$mode" = --without-docker ]; then
  docker exec -u tester "$machine" sh /scripts/consent.sh
else
  docker exec -u tester "$machine" sh /scripts/conversation.sh ${mode:+"$mode"}
fi
