# The clean machine: Debian with a normal user (tester, in the docker group, with passwordless
# sudo) and, unless DOCKER=no, its own Docker engine inside (the container runs privileged), so
# an install pulls or builds into an empty image store and never touches the host's images,
# ports or boxes. With DOCKER=no there is no engine at all: the machine for the consent path.
FROM debian:12-slim
ARG DOCKER=yes

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg iptables procps python3 sudo tar xz-utils \
    && if [ "$DOCKER" = yes ]; then \
         install -m 0755 -d /etc/apt/keyrings \
         && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
         && echo "deb [signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian bookworm stable" \
            > /etc/apt/sources.list.d/docker.list \
         && apt-get update \
         && apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-compose-plugin; \
       fi \
    && rm -rf /var/lib/apt/lists/*

# uid 1000, as most hosts' first user, so what the run writes to /out is the host user's.
RUN useradd -m -u 1000 -s /bin/bash tester \
    && if getent group docker > /dev/null; then usermod -aG docker tester; fi \
    && echo 'tester ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/tester \
    && mkdir -p /out && chown tester /out

COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
