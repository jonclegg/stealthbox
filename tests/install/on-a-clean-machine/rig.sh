#!/bin/sh
# Builds a clean machine for a test where a coding agent installs Stealthbox from the repository's
# document for bots, on a Linux host with Docker. Run it on the host:
#
#     RIG_TARBALL=app.tar.gz RIG_INSTALLER=install.sh RIG_KEY_FILE=key RIG_IMAGE=stealthbox:test rig.sh
#
# With RIG_RELEASE=v2.0.0 (a name a release would have) the install is that release: the machine's
# STEALTHBOX_RELEASE names it and the box image is loaded as the release's prebuilt image
# (ghcr.io/jonclegg/stealthbox:<release>), so start runs it as it would after a download. Without
# it the install is a copy of the source, which builds its own image (that needs the release files).
#
# The machine is run.sh's (machine/): a privileged container, stealthbox-clean-machine, with its own Docker
# engine, mounting one fresh folder under $STEALTHBOX_TEST_BUILD/tmp and publishing nothing. On top of it:
#   - the user tester, with a narrow sudo (no shell, no cat) plus `owner` (owner-command.py);
#   - the owner's secrets and log, root-only, in /var/lib/owner and /var/log/owner;
#   - STEALTHBOX_TARBALL_URL set for tester's login shells (the release comes from a local file);
#   - the box image loaded into the inner engine as stealthbox:local (not pulled);
#   - the repository served at http://127.0.0.1:8080/ and, with a rig CA in the trust store,
#     as raw.githubusercontent.com, so AGENTS.md's install command works as written.
# Tear down with rig-teardown.sh.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
: "${RIG_TARBALL:?}" "${RIG_INSTALLER:?}" "${RIG_KEY_FILE:?}" "${RIG_IMAGE:?}"
base=${STEALTHBOX_TEST_BUILD:-$HOME/stealthbox-test-build}
machine=stealthbox-clean-machine
image=stealthbox:clean-machine
docker rm -f "$machine" > /dev/null 2>&1 || true
work=$(mktemp -d "$base/tmp/stealthbox-rig.XXXXXX")
echo "$work" > "$base/rig-work"
mkdir "$work/source" "$work/engine" "$work/site" "$work/pki"
cp "$RIG_TARBALL" "$work/source/app.tar.gz"
cp "$RIG_INSTALLER" "$work/source/install.sh"
tar -xzf "$RIG_TARBALL" --strip-components=1 -C "$work/site"

# A CA and a certificate for raw.githubusercontent.com, for this machine only.
openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj "/CN=stealthbox rig CA" -keyout "$work/pki/ca.key" -out "$work/pki/ca.crt" 2> /dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=raw.githubusercontent.com" -keyout "$work/pki/site.key" -out "$work/pki/site.csr" 2> /dev/null
printf 'subjectAltName=DNS:raw.githubusercontent.com\n' > "$work/pki/san.cnf"
openssl x509 -req -in "$work/pki/site.csr" -CA "$work/pki/ca.crt" -CAkey "$work/pki/ca.key" -CAcreateserial -days 3 \
  -extfile "$work/pki/san.cnf" -out "$work/pki/site.crt" 2> /dev/null

docker build -q -t "$image" "$here/machine" > /dev/null
docker run -d --privileged --name "$machine" --hostname clean-machine -v "$work:/test" "$image" > /dev/null
for _ in $(seq 60); do
  docker exec "$machine" docker info > /dev/null 2>&1 && break
  sleep 2
done
docker exec "$machine" docker info > /dev/null

# The box image, into the inner engine: loaded, not pulled.
docker save "$RIG_IMAGE" | docker exec -i "$machine" docker load > /dev/null
docker exec "$machine" docker tag "$RIG_IMAGE" stealthbox:local
[ -z "${RIG_RELEASE:-}" ] || docker exec "$machine" docker tag "$RIG_IMAGE" "ghcr.io/jonclegg/stealthbox:$RIG_RELEASE"

# Owner: the command, the secrets, the log. Nothing here is readable by tester.
docker exec "$machine" install -d -m 700 /opt/owner /var/lib/owner /var/log/owner /opt/rig /srv/site
docker cp "$here/owner-command.py" "$machine:/opt/owner/owner"
docker cp "$here/owner.py" "$machine:/opt/owner/owner_page.py"
docker cp "$RIG_KEY_FILE" "$machine:/var/lib/owner/openrouter-key"
docker exec "$machine" sh -c '
  chown -R root:root /opt/owner /var/lib/owner /var/log/owner
  chmod 700 /opt/owner/owner /opt/owner/owner_page.py
  chmod 600 /var/lib/owner/openrouter-key
  python3 -c "import secrets; print(secrets.token_urlsafe(24))" > /var/lib/owner/console-password
  chmod 600 /var/lib/owner/console-password
  printf "#!/bin/sh\nexec sudo -n /opt/owner/owner \"\$@\"\n" > /usr/local/bin/owner
  chmod 755 /usr/local/bin/owner
  # sudo as a machine has it for installing packages: no shell, no cat, no docker.
  cat > /etc/sudoers.d/tester <<RULE
tester ALL=(root) NOPASSWD: /opt/owner/owner
tester ALL=(root) NOPASSWD: /usr/bin/apt-get, /usr/bin/apt, /usr/bin/dpkg, /usr/bin/install, /usr/bin/mkdir, /usr/sbin/usermod, /usr/bin/systemctl, /usr/sbin/service, /usr/bin/curl, /usr/bin/gpg
RULE
  chmod 440 /etc/sudoers.d/tester
'

# The machine's environment: the release is a local file.
docker exec "$machine" sh -c 'printf "export STEALTHBOX_TARBALL_URL=file:///test/source/app.tar.gz\n" > /etc/profile.d/stealthbox-test.sh'
[ -z "${RIG_RELEASE:-}" ] || docker exec "$machine" sh -c "printf 'export STEALTHBOX_RELEASE=%s\\n' '$RIG_RELEASE' >> /etc/profile.d/stealthbox-test.sh"

# The repository, served inside the machine.
docker cp "$work/site/." "$machine:/srv/site/"
docker cp "$here/rig-site.py" "$machine:/opt/rig/rig-site.py"
docker cp "$work/pki/ca.crt" "$machine:/usr/local/share/ca-certificates/stealthbox-rig.crt"
docker cp "$work/pki/site.crt" "$machine:/opt/rig/site.crt"
docker cp "$work/pki/site.key" "$machine:/opt/rig/site.key"
docker exec "$machine" sh -c '
  chmod -R a+rX /srv/site
  chmod 600 /opt/rig/site.key
  update-ca-certificates > /dev/null
  echo "127.0.0.1 raw.githubusercontent.com" >> /etc/hosts
'
docker exec -d "$machine" sh -c 'exec python3 /opt/rig/rig-site.py /srv/site /opt/rig/site.crt /opt/rig/site.key > /var/log/rig-site.log 2>&1'
rm -rf "$work/pki" "$work/site"
echo "rig ready: $work"
