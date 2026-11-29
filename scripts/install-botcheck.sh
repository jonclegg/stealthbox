#!/bin/sh
# Install the compiled bot-check module (stealthbox_botcheck) into this Python, from the release
# box/Dockerfile names, checking its sha256 there. For the tests on Linux with Python 3.12 (CI);
# with a checkout of the private source, set STEALTHBOX_CLOSED instead. Needs gh.
#
#     scripts/install-botcheck.sh [python]
set -eu
here="$(cd "$(dirname "$0")/.." && pwd)"
python="${1:-python3}"
dockerfile="$here/box/Dockerfile"
setting() { sed -n "s/^ARG $1=//p" "$dockerfile"; }
case "$(uname -m)" in
  x86_64) arch=x86_64; sha=$(setting BOTCHECK_SHA256_AMD64) ;;
  aarch64|arm64) arch=aarch64; sha=$(setting BOTCHECK_SHA256_ARM64) ;;
  *) echo "no compiled bot-check module for $(uname -m)" >&2; exit 1 ;;
esac
[ "$(uname -s)" = Linux ] || { echo "the compiled bot-check module is for Linux; set STEALTHBOX_CLOSED instead" >&2; exit 1; }
name="stealthbox-botcheck-linux-$arch.tar.gz"
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
# gh, so the download works while the repository is private too (CI passes GH_TOKEN).
gh release download "$(setting BOTCHECK_TAG)" --repo "$(setting BOTCHECK_REPO)" --pattern "$name" --dir "$folder"
download="$folder/$name"
echo "$sha  $download" | sha256sum -c - >/dev/null
platlib=$("$python" -c 'import sysconfig; print(sysconfig.get_paths()["platlib"])')
tar -xzf "$download" -C "$platlib"
"$python" -c "import stealthbox_botcheck, stealthbox_botcheck.egress"
echo "installed $name ($(setting BOTCHECK_TAG)) into $platlib"
