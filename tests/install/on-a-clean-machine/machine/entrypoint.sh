#!/bin/sh
# Start this machine's own Docker engine (when it has one), then wait for the test to run in it.
set -eu
if command -v dockerd > /dev/null 2>&1; then
  # cgroup v2: move this container's processes out of its root cgroup and hand every
  # controller down, as the official docker:dind does; otherwise the inner engine cannot
  # start a container with a memory limit ("it is in threaded mode").
  if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
    mkdir -p /sys/fs/cgroup/init
    xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs || true
    sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control
  fi
  # The image store is the folder run.sh made for it on the host's disk: in this container's
  # own layer it would be an overlay on an overlay.
  dockerd --data-root /test/engine > /var/log/dockerd.log 2>&1 &
  for _ in $(seq 60); do
    docker info > /dev/null 2>&1 && break
    sleep 1
  done
  docker info > /dev/null
fi
exec sleep infinity
