#!/bin/sh
# Run the clean-machine tests on a Linux host that has Docker, from a clone of the repository.
#
#     run.sh                    install and run the whole conversation (needs OPENROUTER_KEY_FILE)
#     run.sh --without-key      the conversation up to the model key
#     run.sh --without-docker   the consent rule, on a machine with no container engine
#
# The machine is a privileged container with its own Docker engine and an empty image store
# (machine/), removed at the end. What gets installed is the repository's last commit as a
# release tarball (git archive HEAD), and STEALTHBOX_BOX_IMAGE_TAR may name a `docker save` of
# the box image so the machine does not build it.
#
# It stays apart from whatever else the host runs: the machine and its image are named stealthbox-*
# and stealthbox:clean-machine, it publishes no ports, it never sees the host's Docker socket,
# and it mounts one folder of the host, a fresh one under TMPDIR (default /tmp), which holds
# the source, the secrets, these scripts and the machine's own image store.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repository=$(cd "$here/../../.." && pwd)
mode=${1:-}
machine=stealthbox-clean-machine
image=stealthbox:clean-machine
work=$(mktemp -d "${TMPDIR:-/tmp}/stealthbox-clean-machine.XXXXXX")

# The machine's engine leaves root's files in its image store: removed from inside a
# container, since this user cannot.
clean_up() {
  docker rm -f "$machine" > /dev/null 2>&1 || true
  if [ -d "$work/engine" ]; then
    docker run --rm --name stealthbox-clean-machine-cleanup -v "$work:/test" --entrypoint rm "$image" -rf /test/engine \
      > /dev/null 2>&1 || true
  fi
  rm -rf "$work"
}
trap clean_up EXIT

mkdir -p "$work/source" "$work/secrets" "$work/scripts"
git -C "$repository" archive --format=tar.gz --prefix=stealthbox/ -o "$work/source/app.tar.gz" HEAD
cp "$repository/install.sh" "$work/source/install.sh"
cp "$here"/*.sh "$here"/*.py "$work/scripts/"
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
# Its own image store, on the host's disk: one inside the container's own layer would be an
# overlay on an overlay, which the engine cannot use.
[ "$docker_argument" = no ] || mkdir "$work/engine"
docker build -q --build-arg "DOCKER=$docker_argument" -t "$image" "$here/machine" > /dev/null
docker rm -f "$machine" > /dev/null 2>&1 || true
docker run -d --privileged --name "$machine" --hostname clean-machine -v "$work:/test" "$image" > /dev/null
if [ "$docker_argument" = yes ]; then
  for _ in $(seq 60); do
    docker exec "$machine" docker info > /dev/null 2>&1 && break
    sleep 2
  done
  docker exec "$machine" docker info > /dev/null
fi

if [ "$mode" = --without-docker ]; then
  docker exec -u tester "$machine" sh /test/scripts/consent.sh
else
  docker exec -u tester "$machine" sh /test/scripts/conversation.sh ${mode:+"$mode"}
fi
