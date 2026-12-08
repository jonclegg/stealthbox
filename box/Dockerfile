# Stealthbox's image, built from the repository root by box/compose.yml. Everything comes
# from this repository except the browser core, the bot-check module and the patched
# llvmpipe, which are prebuilt and downloaded with their checksums, never built here.
FROM python:3.12-slim

# Chromium's system libraries and fonts, the X display (Xvfb, openbox, xdotool), the RFB
# server (x11vnc), noVNC's client files for the console (/usr/share/novnc), tzdata for the
# container's clock, nftables (the Windows SYN and the WebRTC answer) and tini as PID 1:
# Chrome's crashpad handlers outlive their browsers, and nothing else reaps them
# (455 zombies after a day of runs).
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 \
    libdbus-1-3 libdrm2 libxkbcommon0 libatspi2.0-0 libxcomposite1 \
    libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 \
    libcairo2 libasound2 libx11-xcb1 libfontconfig1 libx11-6 \
    libxcb1 libxext6 libxshmfence1 \
    libglib2.0-0 libgtk-3-0 libpangocairo-1.0-0 libcairo-gobject2 \
    libgdk-pixbuf-2.0-0 libxss1 libxtst6 fonts-liberation \
    fonts-noto-color-emoji fonts-unifont fonts-freefont-ttf \
    fonts-ipafont-gothic fonts-wqy-zenhei fonts-tlwg-loma-otf \
    fonts-urw-base35 \
    fonts-crosextra-carlito fonts-crosextra-caladea fonts-dejavu-core \
    fonts-inconsolata fonts-comic-neue fonts-lato \
    fonts-noto-core fonts-noto-cjk fonts-noto-ui-core fonts-noto-mono fonts-opensymbol fonts-stix fonts-symbola \
    xvfb xdotool openbox x11vnc novnc tzdata xz-utils nftables tini \
    curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# The Linux and macOS personas on a host GPU (box/compose.yml's gpu host kinds): a
# headless Weston rendering on it and a rootful Xwayland on that for X clients
# (stealthbox.box.displays); Mesa from backports, since Debian 13's 25.0 crashed in the
# Intel driver under Chrome's GLX (26.1 does not); VA-API for hardware video (Intel's
# driver is amd64 only); libpci, without which Chrome cannot tell which render node is
# its GPU and decodes no video in hardware. Measured on an Intel HD 520.
ARG TARGETARCH
RUN echo "deb http://deb.debian.org/debian trixie-backports main" > /etc/apt/sources.list.d/backports.list \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends weston xwayland libpci3 \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -t trixie-backports \
       mesa-libgallium libgl1-mesa-dri libegl-mesa0 libglx-mesa0 libgbm1 mesa-vulkan-drivers \
       libva2 libva-drm2 libva-x11-2 $([ "$TARGETARCH" = amd64 ] && echo intel-media-va-driver) \
    && rm -rf /var/lib/apt/lists/*

# Selawik, Microsoft's open font with Segoe UI's metrics, for the Windows persona's
# Segoe UI (windows-fonts.conf). Only the TTFs.
ARG SELAWIK_SHA256=3f62c51e05e3b5a1e6241cf92a371f0be2ea1183aa87b30718bbd40832a8d423
RUN curl -fsSL --retry 3 -o /tmp/selawik.zip https://github.com/microsoft/Selawik/releases/download/1.01/Selawik_Release.zip \
    && echo "$SELAWIK_SHA256  /tmp/selawik.zip" | sha256sum -c - \
    && mkdir -p /usr/share/fonts/truetype/selawik \
    && python3 -c "import zipfile; z = zipfile.ZipFile('/tmp/selawik.zip'); [z.extract(n, '/usr/share/fonts/truetype/selawik') for n in z.namelist() if n.endswith('.ttf')]" \
    && rm /tmp/selawik.zip

# The Ubuntu font, which a stock Ubuntu desktop has and Debian does not package, for the
# Linux persona (Ubuntu Font Licence). Only the font files. Plain http, checked by sha256.
ARG FONTS_UBUNTU_SHA256=f406a58d53ba6f1b7d0c8b9641ee599181cfaaf433c4fd1276a7fe2f10ae9e38
RUN curl -fsSL --retry 3 -o /tmp/fonts-ubuntu.deb \
       http://archive.ubuntu.com/ubuntu/pool/main/f/fonts-ubuntu/fonts-ubuntu_0.869+git20240321-0ubuntu2_all.deb \
    && echo "$FONTS_UBUNTU_SHA256  /tmp/fonts-ubuntu.deb" | sha256sum -c - \
    && dpkg-deb --fsys-tarfile /tmp/fonts-ubuntu.deb | tar -x -C / ./usr/share/fonts/truetype/ubuntu \
    && rm /tmp/fonts-ubuntu.deb
# Ubuntu's build of Noto Color Emoji in place of Debian's: the same 2.051, but a
# different file, and an emoji drawn with Debian's lit one pixel fewer than on an Ubuntu
# desktop (OFL 1.1).
ARG NOTO_EMOJI_SHA256=040b1e0a0700c849b9ce59d97878019e16720d18063f7d0585d906ea609d7235
RUN curl -fsSL --retry 3 -o /tmp/fonts-noto-color-emoji.deb \
       http://archive.ubuntu.com/ubuntu/pool/main/f/fonts-noto-color-emoji/fonts-noto-color-emoji_2.051-1build1_all.deb \
    && echo "$NOTO_EMOJI_SHA256  /tmp/fonts-noto-color-emoji.deb" | sha256sum -c - \
    && dpkg-deb --fsys-tarfile /tmp/fonts-noto-color-emoji.deb | tar -x -C / ./usr/share/fonts/truetype/noto/NotoColorEmoji.ttf \
    && rm /tmp/fonts-noto-color-emoji.deb
# Droid Sans Fallback and Liberation Sans Narrow, which a stock Ubuntu desktop has.
# Pixelscan probes for both: with the rest of a Linux laptop's fonts but not these two,
# its server answered osFontsStatus false and the page said "Masking detected"; with
# them, true. Debian ships Droid's fontconfig rule (sans-serif prefers it) disabled, and
# it stays so: enabled, Japanese text fell back to Droid Sans Fallback, where the laptop
# sets it in Noto Sans CJK JP. The Mac and Windows personas hide both families by name,
# as they do every font the image installs.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       fonts-droid-fallback fonts-liberation-sans-narrow \
    && rm -rf /var/lib/apt/lists/*

# `stealthbox share`: a Cloudflare quick tunnel to the console, run by the API.
ARG CLOUDFLARED_VERSION=2026.10.7
ARG CLOUDFLARED_SHA256_AMD64=1f99fb518b83dec2ba8d870a7cc991d82a77e6196295a3d2754ba17ab9f91872
ARG CLOUDFLARED_SHA256_ARM64=3df43aedc9ff291d1735b5cb576cb97e0b157488796db2e32b28aecabb445775
RUN case "$TARGETARCH" in \
      amd64) sha="$CLOUDFLARED_SHA256_AMD64" ;; \
      arm64) sha="$CLOUDFLARED_SHA256_ARM64" ;; \
      *) echo "no cloudflared for $TARGETARCH" >&2; exit 1 ;; \
    esac \
    && curl -fsSL --retry 3 -o /usr/local/bin/cloudflared \
        "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-${TARGETARCH}" \
    && echo "$sha  /usr/local/bin/cloudflared" | sha256sum -c - \
    && chmod +x /usr/local/bin/cloudflared \
    && cloudflared --version

# The browser: Fury's patched Chromium, built for Linux, from the release unless
# FURY_CORE_URL names a folder of the release's files (an unreleased core).
ARG FURY_CORE_REPO=jonclegg/stealthbox
ARG FURY_CORE_TAG=core-156.0.8078.47-linux.2
ARG FURY_CORE_URL=
ARG FURY_CORE_SHA256_AMD64=452b67005d0434e53968c002c5bf78a1b7a954d0fe66e4e55bd6260729e896f2
ARG FURY_CORE_SHA256_ARM64=6613d3978b041e3e7617369e1d5912076bff25006cde200a533c84578b77ab58
RUN case "$TARGETARCH" in \
         amd64) arch=x64; sha="$FURY_CORE_SHA256_AMD64" ;; \
         arm64) arch=arm64; sha="$FURY_CORE_SHA256_ARM64" ;; \
       esac \
    && name="fury-core-linux-$arch.tar.xz" \
    && if [ -n "$FURY_CORE_URL" ]; then \
         curl -fsSL --retry 3 -o /tmp/fury-core.tar.xz "$FURY_CORE_URL/$name"; \
       else \
         curl -fsSL --retry 3 -o /tmp/fury-core.tar.xz "https://github.com/$FURY_CORE_REPO/releases/download/$FURY_CORE_TAG/$name"; \
       fi \
    && echo "$sha  /tmp/fury-core.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/fury-core.tar.xz -C /opt \
    && mv /opt/Fury /opt/fury \
    && rm /tmp/fury-core.tar.xz \
    && /opt/fury/chrome --version

# The Linux persona's GPU on a host without one: Mesa's llvmpipe patched to draw as an
# Intel HD 520 does, pixel for pixel, with that GPU's measured math tables. The launcher
# puts it first on the library path for the Linux persona without a GPU. Prebuilt (MIT,
# as Mesa), amd64 only, the architecture the GPU-less hosts have.
ARG LLVMPIPE_REPO=jonclegg/stealthbox
ARG LLVMPIPE_TAG=llvmpipe-1
ARG LLVMPIPE_URL=
ARG LLVMPIPE_SHA256_AMD64=dc95495c72ba5c58c6cbd77ae449a773a0a3e4dc114e7b14b78c16c9b31cb544
RUN mkdir -p /opt/stealthbox/llvmpipe-intel && if [ "$TARGETARCH" = amd64 ]; then \
      name=stealthbox-llvmpipe-linux-x86_64.tar.xz \
      && if [ -n "$LLVMPIPE_URL" ]; then \
           curl -fsSL --retry 3 -o /tmp/llvmpipe.tar.xz "$LLVMPIPE_URL/$name"; \
         else \
           curl -fsSL --retry 3 -o /tmp/llvmpipe.tar.xz "https://github.com/$LLVMPIPE_REPO/releases/download/$LLVMPIPE_TAG/$name"; \
         fi \
      && echo "$LLVMPIPE_SHA256_AMD64  /tmp/llvmpipe.tar.xz" | sha256sum -c - \
      && tar -xJf /tmp/llvmpipe.tar.xz -C /opt/stealthbox/llvmpipe-intel \
      && mkdir -p /usr/lib/x86_64-linux-gnu/stealthbox \
      && mv /opt/stealthbox/llvmpipe-intel/intel-gen9-math.bin /usr/lib/x86_64-linux-gnu/stealthbox/ \
      && rm /tmp/llvmpipe.tar.xz; fi

# How the agent finds and works bot checks, and which egress a site gets: a compiled
# module, closed source, from the release unless BOTCHECK_URL names a folder of its files.
ARG BOTCHECK_REPO=jonclegg/stealthbox
ARG BOTCHECK_TAG=botcheck-3
ARG BOTCHECK_URL=
ARG BOTCHECK_SHA256_AMD64=10d548793c0859abc1773afacb8ec66149b77fde8b521e2bfa05f61841ece147
ARG BOTCHECK_SHA256_ARM64=a8df79855e477636eb21dd6dd0630dbcd94c54fa4d5073505ce3325891e46eb3
RUN case "$TARGETARCH" in \
         amd64) arch=x86_64; sha="$BOTCHECK_SHA256_AMD64" ;; \
         arm64) arch=aarch64; sha="$BOTCHECK_SHA256_ARM64" ;; \
       esac \
    && name="stealthbox-botcheck-linux-$arch.tar.gz" \
    && if [ -n "$BOTCHECK_URL" ]; then \
         curl -fsSL --retry 3 -o /tmp/botcheck.tar.gz "$BOTCHECK_URL/$name"; \
       else \
         curl -fsSL --retry 3 -o /tmp/botcheck.tar.gz "https://github.com/$BOTCHECK_REPO/releases/download/$BOTCHECK_TAG/$name"; \
       fi \
    && echo "$sha  /tmp/botcheck.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/botcheck.tar.gz -C "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["platlib"])')" \
    && rm /tmp/botcheck.tar.gz

# Chrome runs as this user, everything else as root (the launcher drops to it just before
# the core starts). Run as root, a page driven over CDP read the box's secrets (the model
# key and the API token in /data, mode 600) through a file input, and saved downloads
# anywhere. Its home holds Chrome's own config, caches and NSS database.
RUN useradd --uid 1500 --user-group --create-home --home-dir /home/browser --shell /usr/sbin/nologin browser

COPY box/fonts /opt/stealthbox/fonts
COPY box/windows-syn.nft /opt/stealthbox/windows-syn.nft
# The document for bots, which the API serves at /agents.md (Config.agents_document).
COPY AGENTS.md /opt/stealthbox/AGENTS.md

# Stealthbox itself, Patchright pinned among its packages, and the fixes to Patchright's
# driver (stealthbox.box.patchright_fixes).
COPY pyproject.toml /opt/stealthbox/src/pyproject.toml
COPY src /opt/stealthbox/src/src
RUN pip install --no-cache-dir "/opt/stealthbox/src[box]" \
    && python3 -m stealthbox.box.patchright_fixes \
    && python3 -c "import stealthbox_botcheck, stealthbox_botcheck.egress, stealthbox.box.server" \
    && rm -rf /opt/stealthbox/src

ENV STEALTHBOX_DATA=/data \
    STEALTHBOX_CACHE_DIR=/cache \
    DISPLAY=:99
LABEL org.opencontainers.image.source=https://github.com/jonclegg/stealthbox \
      org.opencontainers.image.description="Stealthbox: a browser with its own agent, in a box" \
      org.opencontainers.image.licenses=MIT

EXPOSE 9222 8423
# Ready once the supervisor has seen the main browser and the API answer, and healthy
# while both still do. The first start downloads the GeoIP database (~70 MB).
HEALTHCHECK --interval=30s --timeout=10s --retries=3 --start-period=300s \
    CMD test -f /run/stealthbox/ready \
        && curl -fsS -o /dev/null http://127.0.0.1:9222/ready \
        && curl -fsS -o /dev/null http://127.0.0.1:8423/v1/health
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-m", "stealthbox.box.supervisor"]
