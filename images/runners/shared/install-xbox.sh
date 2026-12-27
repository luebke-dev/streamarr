#!/usr/bin/env bash
set -euo pipefail

# The upstream Linux tools only inspect metadata. Build the Windows runtime
# locally with Wine. Retain the accompanying notices and third-party licences.
install-packages wine
package=$(mktemp)
trap 'rm -f -- "$package"' EXIT
wget --https-only -q -O "$package" https://github.com/sammwyy/xvalkyrie/releases/download/0.1.0/XValkyrie-Win-x86_64-Portable.zip
echo "ca819a7ae293a23e95059b5323a4cf3c88c2fde2b2c951a192eaf9b9f89864c6  $package" | sha256sum --check -
unzip -q "$package" -d /opt/xv
chmod -R a+rX /opt/xv
test -f /opt/xv/xvboot.exe
