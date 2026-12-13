#!/usr/bin/env bash
# Build ngspice from the official source tarball so Linux CI tests the same ngspice version that
# the Windows desktop app bundles (studio/desktop/scripts/fetch_ngspice.py). Ubuntu's apt package
# is older (ngspice 42 on 24.04). The workflow caches $PREFIX keyed on this file, so a rebuild
# (~2.5 min) only happens when the version below changes.
#
# Usage: install-ngspice-linux.sh PREFIX     then add PREFIX/bin to PATH.
set -euo pipefail

VERSION="47"                     # keep in step with VERSION in studio/desktop/scripts/fetch_ngspice.py
SHA256="894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
URL="https://downloads.sourceforge.net/project/ngspice/ng-spice-rework/${VERSION}/ngspice-${VERSION}.tar.gz"
PREFIX="${1:?usage: $0 PREFIX}"

if [[ -x "$PREFIX/bin/ngspice" ]] && "$PREFIX/bin/ngspice" --version | grep -q "ngspice-${VERSION} "; then
  echo "ngspice ${VERSION} already in $PREFIX"
  exit 0
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
echo "Downloading $URL"
curl -fsSL --retry 4 --retry-delay 5 -A "tessera-ci" -o "$work/ngspice.tar.gz" "$URL"
echo "${SHA256}  $work/ngspice.tar.gz" | sha256sum -c -
tar -xzf "$work/ngspice.tar.gz" -C "$work"
cd "$work/ngspice-${VERSION}"
./configure --prefix="$PREFIX" --with-readline=no --without-x --enable-openmp --disable-debug > "$work/configure.log" \
  || { tail -50 "$work/configure.log"; exit 1; }
make -j"$(nproc)" > "$work/make.log" 2>&1 || { tail -80 "$work/make.log"; exit 1; }
make install > /dev/null
"$PREFIX/bin/ngspice" --version | head -2
