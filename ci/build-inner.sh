#!/bin/bash
# Runs INSIDE termux/package-builder:legacy container with termux-packages mounted at $PWD.
set -eu
: "${TERMUX_PKG_API_LEVEL:=17}"
: "${PKGS:?PKGS not set}"
export TERMUX_PKG_API_LEVEL
export TERMUX_ARCH=arm
echo "[*] API level: $TERMUX_PKG_API_LEVEL  NDK: ${NDK:-<unset>}"
echo "HOME=$HOME NDK=${NDK:-<unset>} ANDROID_HOME=${ANDROID_HOME:-<unset>}"
ls "${NDK:-/home/builder/lib/android-ndk}/toolchains/llvm/prebuilt/linux-x86_64/bin/" 2>/dev/null | grep -E "android${TERMUX_PKG_API_LEVEL}-clang" | sort -u | head -12 || true

# Force requested API level everywhere in the build system.
grep -rl --include=build.sh '^TERMUX_PKG_API_LEVEL=' packages 2>/dev/null | xargs -r sed -i -E 's/^TERMUX_PKG_API_LEVEL=.*/TERMUX_PKG_API_LEVEL='"$TERMUX_PKG_API_LEVEL"'/'
sed -i -E 's/TERMUX_PKG_API_LEVEL:="21"/TERMUX_PKG_API_LEVEL:="'"$TERMUX_PKG_API_LEVEL"'"/' scripts/build/termux_step_setup_variables.sh

mkdir -p /out/debs
for pkg in $PKGS; do
  echo "==== [$pkg] building (API $TERMUX_PKG_API_LEVEL, arm) ===="
  ./build-package.sh -a arm -o /out/debs "$pkg"
done
cp -f debs/*.deb /out/debs/ 2>/dev/null || true
echo "[*] Built debs:"
ls -la /out/debs
