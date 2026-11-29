#!/usr/bin/env bash
# Install Conftest at the version and sha256 pinned in versions.env (D42). The archive is checked before anything is
# unpacked; a different file stops the script.
#
# Usage: ./scripts/install-conftest.sh                  -> ~/.local/bin/conftest
#        CONFTEST_DIR=/some/bin ./scripts/install-conftest.sh   (CI)
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck disable=SC1091  # versions.env: plain KEY=value lines
source versions.env
dest=${CONFTEST_DIR:-$HOME/.local/bin}
name="conftest_${CONFTEST_VERSION}_Linux_x86_64.tar.gz"
url="https://github.com/open-policy-agent/conftest/releases/download/v${CONFTEST_VERSION}/${name}"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -sSfL --retry 3 -o "$work/$name" "$url"
echo "${CONFTEST_SHA256}  $work/$name" | sha256sum -c --quiet - || { echo "FAIL $name does not match CONFTEST_SHA256"; exit 1; }
tar -xzf "$work/$name" -C "$work" conftest
mkdir -p "$dest"
install -m 0755 "$work/conftest" "$dest/conftest"
echo "OK   conftest v${CONFTEST_VERSION} in $dest ($("$dest/conftest" --version 2>&1 | head -1))"