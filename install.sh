#!/bin/sh
# Install or update Stealthbox on macOS or Linux:
#   curl -fsSL https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh | sh
#
# POSIX sh (dash, BusyBox ash, bash, zsh). Everything runs from main at the end, so a
# partly downloaded script never runs. It puts the release in ~/.stealthbox/app (replaced
# whole on an update; the one before is kept in app.previous, and box/.env carries over),
# puts the stealthbox command on the PATH, and runs `stealthbox start`.
#
# Which release: the latest tag, or STEALTHBOX_RELEASE=v2.0.0. STEALTHBOX_TARBALL_URL
# installs a tarball from that address instead (for testing).
#
# For an agent running this for its owner:
#   - Without a container engine it changes nothing and exits 3 after a line starting
#     STEALTHBOX_NEEDS: docker. Ask the owner; if they agree run it again with
#     STEALTHBOX_INSTALL_DOCKER=yes.
#   - Exit 4 (STEALTHBOX_NEEDS: user) is a step only the owner can do; it says which.
#   - It never runs longer than about 90 seconds. A longer step (installing the engine,
#     downloading the image) carries on in the background and the output says which
#     command to run to check again: run the same installer again.
#   - --json prints exactly one JSON object on stdout: {"ok": true, ...} or
#     {"ok": false, "error": ..., "next": ...}.
#   - Exit codes: 0 ok (also "still going"), 1 failed, 2 wrong usage, 3 needs a container
#     engine, 4 the owner must do something.
set -u

EXIT_FAILED=1
EXIT_USAGE=2
EXIT_ENGINE=3
EXIT_OWNER=4

REPOSITORY_URL=${STEALTHBOX_REPOSITORY:-https://github.com/jonclegg/stealthbox}
INSTALLER_URL=https://raw.githubusercontent.com/jonclegg/stealthbox/main/install.sh
ORBSTACK_DOWNLOAD=https://orbstack.dev/download
ORBSTACK_MINIMUM_MACOS=14
JSON=no

# ---------------------------------------------------------------- output

json_escape() {
  # Backslash and quote first, then tabs and carriage returns, then the lines joined with \n.
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e "s/$(printf '\t')/\\\\t/g" -e "s/$(printf '\r')/\\\\r/g" \
    | awk 'NR > 1 { printf "\\n" } { printf "%s", $0 }'
}

json_string() {
  printf '"%s"' "$(json_escape "$1")"
}

json_text_or_null() {
  if [ -n "$1" ]; then json_string "$1"; else printf 'null'; fi
}

progress() {
  [ "$JSON" = yes ] || printf '%s\n' "$1"
}

# stop_with CODE NEEDS ERROR NEXT: NEEDS is docker, user or empty.
stop_with() {
  code=$1 needs=$2 error=$3 next=$4
  if [ -n "$needs" ]; then
    printf 'STEALTHBOX_NEEDS: %s\n' "$needs" >&2
  fi
  printf 'Error: %s\n' "$error" >&2
  [ -z "$next" ] || printf 'Next: %s\n' "$next" >&2
  if [ "$JSON" = yes ]; then
    needs_field=
    [ -z "$needs" ] || needs_field=", \"needs\": $(json_string "$needs")"
    printf '{"ok": false, "error": %s, "next": %s%s}\n' "$(json_string "$error")" "$(json_text_or_null "$next")" "$needs_field"
  fi
  exit "$code"
}

fail() {
  stop_with "$EXIT_FAILED" "" "$1" "$2"
}

usage_error() {
  stop_with "$EXIT_USAGE" "" "wrong usage: $1" "$2"
}

needs_docker() {
  stop_with "$EXIT_ENGINE" docker "$1" "$2"
}

needs_user() {
  stop_with "$EXIT_OWNER" user "$1" "$2"
}

# The installer has been told to carry on in the background and has to say so.
still_going() {
  if [ "$JSON" = yes ]; then
    printf '{"ok": true, "state": "installing", "detail": %s, "next": %s}\n' "$(json_string "$1")" "$(json_string "$2")"
  else
    printf '%s\nNext: %s\n' "$1" "$2"
  fi
  exit 0
}

# ---------------------------------------------------------------- time and jobs

now() {
  date +%s
}

seconds_left() {
  left=$((START_DEADLINE - $(now)))
  [ "$left" -gt 0 ] || left=0
  printf '%s' "$left"
}

# run_limited SECONDS OUTPUT_FILE COMMAND...: the output goes to the file. Returns the
# command's status, or 124 when the time ran out (the command is killed).
run_limited() {
  limit=$1 output=$2
  shift 2
  "$@" >"$output" 2>&1 </dev/null &
  command_pid=$!
  deadline=$(($(now) + limit))
  while kill -0 "$command_pid" 2>/dev/null; do
    if [ "$(now)" -ge "$deadline" ]; then
      kill "$command_pid" 2>/dev/null
      wait "$command_pid" 2>/dev/null
      return 124
    fi
    sleep "$TICK_SECONDS"
  done
  wait "$command_pid"
}

# A job is a long command that carries on after this installer returns. Its output is
# <jobs>/<name>.log and, once it ends, its exit status is in <jobs>/<name>.status.
job_state() {
  if [ -f "$JOBS_DIR/$1.status" ]; then
    if [ "$(cat "$JOBS_DIR/$1.status")" = 0 ]; then printf 'done'; else printf 'failed'; fi
  elif [ -f "$JOBS_DIR/$1.pid" ] && kill -0 "$(cat "$JOBS_DIR/$1.pid")" 2>/dev/null; then
    printf 'running'
  else
    printf 'none'
  fi
}

job_start() {
  name=$1
  shift
  mkdir -p "$JOBS_DIR"
  rm -f "$JOBS_DIR/$name.status" "$JOBS_DIR/$name.pid"
  # Ignoring HUP, and a session of its own where there is setsid, so the end of the shell
  # that started it (an agent's tool call) does not stop it half done.
  detach=
  ! command -v setsid >/dev/null 2>&1 || detach=setsid
  # shellcheck disable=SC2016  # the inner script is single-quoted on purpose
  $detach sh -c 'trap "" HUP; log=$1; status=$2; shift 2; "$@" >"$log" 2>&1 </dev/null; code=$?; echo "$code" >"$status.tmp"; mv "$status.tmp" "$status"' \
    sh "$JOBS_DIR/$name.log" "$JOBS_DIR/$name.status" "$@" >/dev/null 2>&1 </dev/null &
  printf '%s\n' "$!" >"$JOBS_DIR/$name.pid"
}

job_wait() {
  while [ "$(job_state "$1")" = running ] && [ "$(seconds_left)" -gt 0 ]; do
    sleep "$POLL_SECONDS"
  done
}

# run_job NAME DESCRIPTION COMMAND: runs COMMAND (a sh command line) as a job and waits for
# it within this installer's time. Returns when it succeeded; otherwise stops the installer.
run_job() {
  name=$1 description=$2 command=$3
  case "$(job_state "$name")" in
    failed)
      log_tail=$(tail -n 8 "$JOBS_DIR/$name.log" 2>/dev/null)
      rm -f "$JOBS_DIR/$name.status"
      fail "$description failed: $log_tail" "Fix what the error says and run the installer again to retry." ;;
    running) ;;
    *)
      progress "$description..."
      job_start "$name" sh -c "$command" ;;
  esac
  job_wait "$name"
  case "$(job_state "$name")" in
    running)
      still_going "$description is still going in the background" \
        "Run the installer again in a minute to check: $(rerun_command)" ;;
    failed) run_job "$name" "$description" "$command" ;;
  esac
}

# ---------------------------------------------------------------- consent

install_docker_consented() {
  [ "${STEALTHBOX_INSTALL_DOCKER:-}" = yes ]
}

# The line that runs this installer, from the file when there is one, else downloaded, with
# --json when this run had it (an agent copies the line as given).
# $1 is an environment prefix such as "STEALTHBOX_INSTALL_DOCKER=yes ".
installer_invocation() {
  json_argument=
  [ "$JSON" = no ] || json_argument=' --json'
  case "$0" in
    install.sh|*/install.sh) if [ -f "$0" ]; then printf '%ssh %s%s' "$1" "$0" "$json_argument"; return 0; fi ;;
  esac
  [ "$JSON" = no ] || json_argument=' -s -- --json'
  printf 'curl -fsSL %s | %ssh%s' "$INSTALLER_URL" "$1" "$json_argument"
}

consent_command() {
  installer_invocation 'STEALTHBOX_INSTALL_DOCKER=yes '
}

# The line that checks on a step that carries on in the background: the same run again.
rerun_command() {
  installer_invocation "${STEALTHBOX_INSTALL_DOCKER:+STEALTHBOX_INSTALL_DOCKER=yes }"
}

# No container engine and no consent: change nothing, say what would be installed, and let
# the agent ask the owner.
needs_consent_for() {
  needs_docker "$1" "Ask the owner: $2 If they agree, run: $(consent_command)  Nothing has been installed or changed."
}

# sudo that never hangs on a password prompt nobody can see.
can_sudo() {
  [ "$(id -u)" = 0 ] && return 0
  command -v sudo >/dev/null 2>&1 || return 1
  sudo -n true 2>/dev/null && return 0
  # A terminal the owner can type a password into (there is none when an agent runs this).
  # shellcheck disable=SC2024  # the redirect is the point: sudo prompts on the terminal
  [ -r /dev/tty ] && sudo -v </dev/tty 2>/dev/null
}

as_root() {
  if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi
}

root_prefix() {
  if [ "$(id -u)" = 0 ]; then printf ''; else printf 'sudo '; fi
}

# ---------------------------------------------------------------- checks before anything

preflight() {
  [ -n "${HOME:-}" ] || fail "HOME is not set" "Set HOME to the owner's home folder and run the installer again."
  HOME_DIR=${STEALTHBOX_HOME:-$HOME/.stealthbox}
  JOBS_DIR=$HOME_DIR/jobs
  APPLICATIONS_DIR=${STEALTHBOX_APPLICATIONS_DIR:-/Applications}
  POLL_SECONDS=${STEALTHBOX_POLL_SECONDS:-2}
  COMMAND_SECONDS=${STEALTHBOX_COMMAND_SECONDS:-25}
  TICK_SECONDS=${STEALTHBOX_TICK_SECONDS:-0.2}
  START_DEADLINE=$(($(now) + ${STEALTHBOX_START_SECONDS:-85}))
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    usage_error "this installer was run with sudo" "Run it as the owner, not with sudo: $(installer_invocation '')"
  fi
  case "$(uname -s)" in
    Darwin|Linux) ;;
    *) usage_error "this installer is for macOS and Linux, and this is $(uname -s)" \
      "On Windows run: powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 (download it from ${REPOSITORY_URL}/raw/main/install.ps1)." ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64|aarch64|arm64) ;;
    *) fail "Stealthbox supports amd64 (x86_64) and arm64 (aarch64), and this computer is $(uname -m)" \
      "Nothing to do here: Stealthbox has no build for this processor." ;;
  esac
  for tool in curl tar mktemp; do
    command -v "$tool" >/dev/null 2>&1 || needs_user "this installer needs $tool, which is not installed" \
      "Ask the owner to install $tool (their package manager has it), then run the installer again."
  done
  # Nothing in the home folder is made until there is a container engine to go with it.
  ENGINE_LOG=$(mktemp)
  trap 'rm -f "$ENGINE_LOG"' EXIT
  # OrbStack's docker command lives outside the usual PATH.
  case ":$PATH:" in
    *":$HOME/.orbstack/bin:"*) ;;
    *) PATH="$HOME/.orbstack/bin:$PATH"; export PATH ;;
  esac
}

# ---------------------------------------------------------------- the engine, on a Mac

orbstack_installed() {
  [ -d "$APPLICATIONS_DIR/OrbStack.app" ] || [ -d "$HOME/Applications/OrbStack.app" ]
}

# podman-docker answers to "docker" but cannot run Stealthbox's compose stack.
docker_is_podman() {
  docker --version 2>/dev/null | grep -qi podman
}

docker_answers() {
  command -v docker >/dev/null 2>&1 && ! docker_is_podman && run_limited "$COMMAND_SECONDS" "$ENGINE_LOG" docker info
}

have_brew() {
  command -v brew >/dev/null 2>&1 && return 0
  # Homebrew is often not on the PATH of a shell that did not read the owner's profile.
  for brew_dir in ${STEALTHBOX_BREW_DIRS:-/opt/homebrew/bin /usr/local/bin}; do
    if [ -x "$brew_dir/brew" ]; then
      PATH="$brew_dir:$PATH"
      export PATH
      return 0
    fi
  done
  return 1
}

ensure_mac_engine() {
  if orbstack_installed; then
    progress "Container engine: OrbStack."
    return 0
  fi
  if docker_answers; then
    docker compose version >/dev/null 2>&1 || needs_user "the Docker engine on this Mac has no docker compose" \
      "Ask the owner to update Docker Desktop (it includes compose; with Homebrew's docker-compose follow the cliPluginsExtraDirs note of brew info docker-compose), check docker compose version works, then run the installer again."
    progress "Container engine: the Docker engine already running on this Mac."
    return 0
  fi
  major=$(sw_vers -productVersion | cut -d. -f1)
  if [ "$major" -lt "$ORBSTACK_MINIMUM_MACOS" ]; then
    needs_user "this Mac runs macOS $major, and OrbStack needs macOS $ORBSTACK_MINIMUM_MACOS or newer" \
      "Ask the owner to install a Docker engine that supports their macOS and start it, then run the installer again: Colima (brew install colima docker docker-compose && colima start) or Docker Desktop (https://docs.docker.com/desktop/setup/install/mac-install/). docker info and docker compose version must both work."
  fi
  install_docker_consented || needs_consent_for "this Mac has no container engine, and Stealthbox runs in one" \
    "Stealthbox would install OrbStack, a free container engine for macOS (https://orbstack.dev)."
  if ! have_brew; then
    open "$ORBSTACK_DOWNLOAD" >/dev/null 2>&1
    needs_user "OrbStack cannot be installed here without Homebrew" \
      "Ask the owner to install OrbStack from $ORBSTACK_DOWNLOAD (download it, drag it to Applications, open it and finish its setup; it may ask for their Mac password), then run the installer again."
  fi
  run_job orbstack "Installing OrbStack with Homebrew" "brew install --cask orbstack"
  orbstack_installed || needs_user "Homebrew finished but OrbStack is not in Applications" \
    "Ask the owner to install OrbStack from $ORBSTACK_DOWNLOAD, then run the installer again."
}

# ---------------------------------------------------------------- the engine, on Linux

# Starts the daemon and lets this user reach it. The docker group applies only after the
# next login, so this user is also given the socket now.
enable_linux_docker() {
  if command -v systemctl >/dev/null 2>&1; then
    as_root systemctl enable --now docker
  elif command -v rc-update >/dev/null 2>&1; then
    as_root rc-update add docker && as_root service docker start
  else
    as_root service docker start
  fi
  user_name=$(id -un)
  if [ "$user_name" != root ]; then
    as_root usermod -aG docker "$user_name" 2>/dev/null || as_root addgroup "$user_name" docker
    ensure_setfacl
    as_root setfacl -m "user:${user_name}:rw" /var/run/docker.sock
  fi
}

# setfacl grants the socket now, without a log out and in. Minimal images (Ubuntu cloud and
# server, Debian slim) do not ship it.
ensure_setfacl() {
  command -v setfacl >/dev/null 2>&1 && return 0
  if command -v apt-get >/dev/null 2>&1; then
    as_root apt-get install -y -qq acl >/dev/null
  elif command -v dnf >/dev/null 2>&1; then
    as_root dnf install -y -q acl
  elif command -v yum >/dev/null 2>&1; then
    as_root yum install -y -q acl
  elif command -v zypper >/dev/null 2>&1; then
    as_root zypper --non-interactive install acl
  elif command -v apk >/dev/null 2>&1; then
    as_root apk add -q acl
  fi
  command -v setfacl >/dev/null 2>&1 || needs_user "Docker is set up, but this session cannot use it until the owner logs out and back in" \
    "Ask the owner to log out and back in (the docker group applies at login), then run the installer again."
}

compose_install_command() {
  prefix=$(root_prefix)
  if command -v apt-get >/dev/null 2>&1; then
    printf '%sapt-get install -y docker-compose-plugin || %sapt-get install -y docker-compose-v2' "$prefix" "$prefix"
  elif command -v dnf >/dev/null 2>&1; then
    printf '%sdnf install -y docker-compose-plugin' "$prefix"
  elif command -v yum >/dev/null 2>&1; then
    printf '%syum install -y docker-compose-plugin' "$prefix"
  elif command -v zypper >/dev/null 2>&1; then
    printf '%szypper --non-interactive install docker-compose' "$prefix"
  else
    return 1
  fi
}

ensure_linux_engine() {
  if docker_is_podman; then
    needs_user "the docker command here is Podman's Docker emulation (podman-docker), and Stealthbox needs Docker Engine" \
      "Ask the owner to run: sudo dnf remove podman-docker (or sudo apt-get remove podman-docker), then install Docker Engine (curl -fsSL https://get.docker.com | sudo sh) and run: sudo usermod -aG docker \"\$USER\"  then log out and back in, and run the installer again."
  fi
  if ! command -v docker >/dev/null 2>&1; then
    install_docker_consented || needs_consent_for "this computer has no container engine, and Stealthbox runs in one" \
      "Stealthbox would install Docker Engine with Docker's official script (curl -fsSL https://get.docker.com | sudo sh), start it, and let this user use it."
    can_sudo || needs_user "installing Docker needs administrator rights, and sudo cannot ask for a password here" \
      "Ask the owner to run in their own terminal: curl -fsSL https://get.docker.com | sudo sh   then: sudo systemctl enable --now docker   then: sudo usermod -aG docker \"\$USER\"   then run the installer again."
    run_job docker-engine "Installing Docker Engine with Docker's script (https://get.docker.com)" \
      "curl -fsSL --retry 3 https://get.docker.com | $(root_prefix)sh"
  fi
  if ! run_limited "$COMMAND_SECONDS" "$ENGINE_LOG" docker info; then
    make_linux_docker_usable
  fi
  if ! docker compose version >/dev/null 2>&1; then
    install_docker_consented || needs_consent_for "Docker is installed but its docker compose plugin is missing" \
      "Stealthbox would install the Docker Compose plugin with this computer's package manager."
    command_line=$(compose_install_command) || needs_user "the docker compose plugin is missing and this computer's package manager is not one this installer knows" \
      "Ask the owner to install the Docker Compose plugin (https://docs.docker.com/compose/install/linux/), then run the installer again."
    can_sudo || needs_user "installing the compose plugin needs administrator rights, and sudo cannot ask for a password here" \
      "Ask the owner to run in their own terminal: $command_line  then run the installer again."
    run_job compose-plugin "Installing the Docker Compose plugin" "$command_line"
    docker compose version >/dev/null 2>&1 || needs_user "the compose plugin was installed but docker compose does not work" \
      "Ask the owner to check docker compose version in their own terminal, then run the installer again."
  fi
  progress "Container engine: Docker Engine."
}

# docker is installed but this user cannot reach its daemon. Docker 29 says a daemon that is not
# running "failed to connect to the docker API ... no such file or directory"; older ones
# "Cannot connect to the Docker daemon".
make_linux_docker_usable() {
  message=$(tail -n 3 "$ENGINE_LOG")
  case "$message" in
    *"permission denied"*|*"Cannot connect"*|*"Is the docker daemon running"*|*"No such file"*|*"no such file"*|*"failed to connect to the docker API"*) ;;
    *) fail "docker info failed: $message" "Fix Docker so docker info works for this user, then run the installer again." ;;
  esac
  commands="sudo systemctl enable --now docker  then: sudo usermod -aG docker \"\$USER\"  then log out and back in"
  install_docker_consented || needs_user "Docker is installed but this user cannot use it yet ($message)" \
    "Ask the owner to run in their own terminal: $commands. Or, if they agree to this installer starting Docker and adding them to the docker group (it needs sudo), run: $(consent_command)"
  can_sudo || needs_user "Docker has to be started and this user added to the docker group, and sudo cannot ask for a password here" \
    "Ask the owner to run in their own terminal: $commands, then run the installer again."
  enable_linux_docker
  run_limited "$COMMAND_SECONDS" "$ENGINE_LOG" docker info || needs_user "Docker is set up, but this session still cannot reach it ($(tail -n 1 "$ENGINE_LOG"))" \
    "Ask the owner to log out and back in (the docker group applies at login), then run the installer again."
}

# ---------------------------------------------------------------- the app

# The newest release's tag. GitHub's latest release must be a v* one: the browser core,
# bot-check and llvmpipe releases are created with --latest=false.
# Sets version.
latest_release() {
  latest=$(curl -fsSLI --retry 3 --connect-timeout 30 --max-time 40 -o /dev/null -w '%{url_effective}' "$REPOSITORY_URL/releases/latest") \
    || fail "could not reach $REPOSITORY_URL/releases/latest to find the newest release" \
      "Check the internet connection and run the installer again."
  tag=${latest##*/}
  case "$tag" in
    v[0-9]*) version=$tag ;;
    *) fail "the newest release at $REPOSITORY_URL/releases is $tag, which is not a Stealthbox version" \
      "Name the release yourself: STEALTHBOX_RELEASE=v<version> (see $REPOSITORY_URL/releases) and run the installer again." ;;
  esac
}

install_app() {
  INSTALL_DIR=$HOME_DIR/app
  version=${STEALTHBOX_RELEASE:-}
  tarball_url=${STEALTHBOX_TARBALL_URL:-}
  if [ -z "$tarball_url" ]; then
    [ -n "$version" ] || latest_release
    tarball_url=$REPOSITORY_URL/archive/refs/tags/$version.tar.gz
  fi
  case "$version" in
    ''|v[0-9]*) ;;
    *) fail "STEALTHBOX_RELEASE=$version is not a Stealthbox release" \
      "Releases are named like v2.0.0: see $REPOSITORY_URL/releases" ;;
  esac
  # The same release again changes nothing: it would replace the previous copy with this one.
  if [ -n "$version" ] && [ -z "${STEALTHBOX_TARBALL_URL:-}" ] && [ -f "$INSTALL_DIR/.release" ] \
    && [ "$(cat "$INSTALL_DIR/.release")" = "$version" ] && [ -f "$INSTALL_DIR/bin/stealthbox" ]; then
    progress "Stealthbox $version is already installed in $INSTALL_DIR."
    RELEASE=$version
    return 0
  fi
  # Leftovers of an interrupted run, then a stage inside the home folder so the swap below
  # is a rename on one filesystem.
  mkdir -p "$HOME_DIR"
  rm -rf "$HOME_DIR"/.download.*
  stage=$(mktemp -d "$HOME_DIR/.download.XXXXXX")
  progress "Downloading Stealthbox ${version:-from $tarball_url}..."
  curl -fsSL --retry 3 --connect-timeout 30 --max-time 60 -o "$stage/app.tar.gz" "$tarball_url" \
    || { rm -rf "$stage"; fail "could not download $tarball_url" "Check the internet connection and that the release exists, then run the installer again."; }
  mkdir "$stage/x"
  tar -xzf "$stage/app.tar.gz" -C "$stage/x" \
    || { rm -rf "$stage"; fail "the download from $tarball_url is not a tarball" "Run the installer again."; }
  new=
  for candidate in "$stage"/x/*; do
    if [ -f "$candidate/bin/stealthbox" ] && [ -f "$candidate/box/compose.yml" ]; then
      new=$candidate
    fi
  done
  if [ -z "$new" ]; then
    rm -rf "$stage"
    fail "the download from $tarball_url does not look like Stealthbox" "Check the address and run the installer again."
  fi
  if [ -f "$INSTALL_DIR/box/.env" ]; then
    cp -p "$INSTALL_DIR/box/.env" "$new/box/.env"
  fi
  # The release this is: start downloads its prebuilt image. Without one start builds.
  if [ -n "$version" ]; then
    printf '%s\n' "$version" >"$new/.release"
  fi
  if [ -e "$INSTALL_DIR" ]; then
    rm -rf "$HOME_DIR/app.previous"
    mv "$INSTALL_DIR" "$HOME_DIR/app.previous"
    mv "$new" "$INSTALL_DIR"
    progress "Updated Stealthbox. The previous copy is in $HOME_DIR/app.previous"
  else
    mv "$new" "$INSTALL_DIR"
    progress "Installed Stealthbox in $INSTALL_DIR"
  fi
  rm -rf "$stage"
  chmod +x "$INSTALL_DIR/bin/stealthbox" "$INSTALL_DIR/install.sh"
  RELEASE=$version
}

add_path_line() {
  rc=$1
  # shellcheck disable=SC2016  # written literally into the rc file
  line='export PATH="$HOME/.local/bin:$PATH"'
  if [ -f "$rc" ] && grep -qxF "$line" "$rc"; then
    return 0
  fi
  printf '\n%s\n' "$line" >>"$rc"
}

# Puts the command in a folder on the PATH: /usr/local/bin when it is writable, else
# ~/.local/bin (and that folder on the PATH of new terminals).
link_command() {
  target=$INSTALL_DIR/bin/stealthbox
  bin_dir=${STEALTHBOX_BIN_DIR:-}
  if [ -z "$bin_dir" ]; then
    if [ -d /usr/local/bin ] && [ -w /usr/local/bin ]; then
      bin_dir=/usr/local/bin
    else
      bin_dir=$HOME/.local/bin
    fi
  fi
  mkdir -p "$bin_dir"
  ln -sf "$target" "$bin_dir/stealthbox"
  COMMAND_PATH=$bin_dir/stealthbox
  if [ "$bin_dir" = "$HOME/.local/bin" ]; then
    add_path_line "$HOME/.profile"
    add_path_line "$HOME/.zprofile"
    add_path_line "$HOME/.zshrc"
    add_path_line "$HOME/.bashrc"
    [ ! -f "$HOME/.bash_profile" ] || add_path_line "$HOME/.bash_profile"
  fi
  progress "The stealthbox command is $COMMAND_PATH. New terminals have it on their PATH; in this one use that full path if stealthbox is not found."
}

# ---------------------------------------------------------------- start

start_box() {
  box_seconds=$(seconds_left)
  [ "$box_seconds" -ge 3 ] || box_seconds=3
  if [ "$JSON" = no ]; then
    STEALTHBOX_START_SECONDS=$box_seconds "$COMMAND_PATH" start
    exit "$?"
  fi
  output=$(STEALTHBOX_START_SECONDS=$box_seconds "$COMMAND_PATH" start --json)
  code=$?
  case "$output" in
    '{'*) ;;
    *) fail "stealthbox start printed no result" "Run stealthbox start --json yourself and read what it says." ;;
  esac
  # The launcher's one object, with the release and the command's path added to it.
  printf '%s, "release": %s, "command": %s}\n' "${output%?}" "$(json_text_or_null "$RELEASE")" "$(json_string "$COMMAND_PATH")"
  exit "$code"
}

# Installs this one must not land on, in the default folder only (STEALTHBOX_HOME picks another):
# v2.0.0-v2.0.2 lived in ~/.stealthbox2 with a box named stealthbox2, which would hold the ports;
# Stealthbox 1 lived in ~/.stealthbox, whose app this would replace. Only the owner can move them.
check_earlier_installs() {
  [ -z "${STEALTHBOX_HOME:-}" ] || return 0
  if [ -d "$HOME/.stealthbox2" ]; then
    needs_user "an install from before Stealthbox's rename is on this computer, in $HOME/.stealthbox2 (its box is the container stealthbox2)" \
      "Ask the owner to remove it: $HOME/.stealthbox2/app/bin/stealthbox stop  then: docker rm -f stealthbox2  then move $HOME/.stealthbox2 out of the way (its data folder is in it). Then run the installer again. Its sign-ins are in the volume stealthbox2_profile; https://github.com/jonclegg/stealthbox/blob/main/docs/release.md (v2.1.0) says how to keep them."
  fi
  if [ -d "$HOME_DIR/app" ] && [ ! -f "$HOME_DIR/app/box/compose.yml" ]; then
    needs_user "an older Stealthbox (version 1) is installed in $HOME_DIR" \
      "Ask the owner to stop it (in $HOME_DIR/app: docker compose down) and move $HOME_DIR out of the way, then run the installer again."
  fi
}

main() {
  # Piped from curl, this shell reads its script from standard input and has read all of it
  # by now; nothing it starts may read what is left, or wait for input nobody can type.
  exec </dev/null
  for argument in "$@"; do
    case $argument in
      --json) JSON=yes ;;
      *) usage_error "the installer takes only --json, not $argument" "Run it without arguments." ;;
    esac
  done
  preflight
  check_earlier_installs
  case "$(uname -s)" in
    Darwin) ensure_mac_engine ;;
    Linux) ensure_linux_engine ;;
  esac
  install_app
  link_command
  progress "Starting Stealthbox..."
  start_box
}

main "$@"
