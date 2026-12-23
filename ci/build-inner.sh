#!/bin/bash
# Runs INSIDE termux/package-builder:legacy container with termux-packages mounted at $PWD.
set -eu
: "${TERMUX_PKG_API_LEVEL:=17}"
: "${PKGS:?PKGS not set}"
export TERMUX_PKG_API_LEVEL
export TERMUX_ARCH=arm
echo "[*] API level: $TERMUX_PKG_API_LEVEL  NDK: ${NDK:-<unset>}"
echo "HOME=$HOME NDK=${NDK:-<unset>} ANDROID_HOME=${ANDROID_HOME:-<unset>}"
_NDK="${NDK:-/home/builder/lib/android-ndk}"
echo "NDK dir: $_NDK"; cat "$_NDK/source.properties" 2>/dev/null | head -3
echo "--- wrappers matching android${TERMUX_PKG_API_LEVEL}-clang:"; ls "$_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/" 2>/dev/null | grep -E "android${TERMUX_PKG_API_LEVEL}-clang" | sort -u | head -20 || true
echo "--- armv7a clang wrappers:"; ls "$_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/" 2>/dev/null | grep -E "^armv7a.*-clang(\+\+)?$" | tr "\n" " "; echo
echo "--- platforms:"; ls "$_NDK/platforms/" | tr "\n" " "; echo
echo "--- clang version:"; "$_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang" --version 2>&1 | head -2

# Apply package overlay from our repo (/overlay/packages/<pkg>/...).
if [ -d /overlay/packages ]; then
  echo "[*] Applying overlay packages..."
  for pdir in /overlay/packages/*; do
    pkg=$(basename "$pdir")
    if [ ! -d "packages/$pkg" ]; then echo "[!] overlay: no such package $pkg"; continue; fi
    for f in "$pdir"/*; do
      bn=$(basename "$f")
      if [ "$bn" = "rm-list.txt" ]; then
        while IFS= read -r rf; do
          [ -z "$rf" ] && continue
          case "$rf" in \#*) continue ;; esac
          echo "    overlay rm -> packages/$pkg/$rf"
          rm -f "packages/$pkg/$rf"
        done < "$f"
      elif [ "$bn" = "build.sh.append" ]; then
        # buildorder.py unions every TERMUX_PKG_DEPENDS= line in build.sh, so when the
        # overlay overrides dependencies we must remove the original assignment first.
        if grep -q '^TERMUX_PKG_DEPENDS=' "$f"; then
          sed -i '/^TERMUX_PKG_DEPENDS=/d' "packages/$pkg/build.sh"
        fi
        cat "$f" >> "packages/$pkg/build.sh"
      else
        cp -f "$f" "packages/$pkg/$bn"
      fi
    done
    echo "    overlay -> packages/$pkg: $(ls "$pdir" | tr '\n' ' ')"
  done
fi

# Overlay NDK sysroot patches (must be copied before first package triggers toolchain setup).
if [ -d /overlay/ndk-patches ]; then
  cp -f /overlay/ndk-patches/* ndk-patches/
  echo "[*] ndk-patches overlay: $(ls /overlay/ndk-patches | tr '\n' ' ')"
fi

# NDK r20 only ships 32-bit clang wrappers for API < 21; drop 64-bit hosts from toolchain setup.
if [ "$TERMUX_PKG_API_LEVEL" -lt 21 ]; then
  sed -i 's/for HOST_PLAT in aarch64-linux-android armv7a-linux-androideabi i686-linux-android x86_64-linux-android; do/for HOST_PLAT in armv7a-linux-androideabi; do/' scripts/build/termux_step_setup_toolchain.sh
fi

# API-17: link libandroid-support (which exports API17-21 libc shims) into every
# cross-compiled package, not only those that declare it in TERMUX_PKG_DEPENDS.
if [ -f scripts/build/termux_step_setup_toolchain.sh ]; then
  perl -0pi -e 's/if \[ "\$TERMUX_PKG_DEPENDS" != "\$\{TERMUX_PKG_DEPENDS\/libandroid-support\/\}" \]; then/if [ "\$TERMUX_PKG_NAME" != "libandroid-support" ]; then/' scripts/build/termux_step_setup_toolchain.sh
  grep -n 'landroid-support' scripts/build/termux_step_setup_toolchain.sh | head -5
fi

# Force requested API level everywhere in the build system.
grep -rl --include=build.sh '^TERMUX_PKG_API_LEVEL=' packages 2>/dev/null | xargs -r sed -i -E 's/^TERMUX_PKG_API_LEVEL=.*/TERMUX_PKG_API_LEVEL='"$TERMUX_PKG_API_LEVEL"'/'
sed -i -E 's/TERMUX_PKG_API_LEVEL:="21"/TERMUX_PKG_API_LEVEL:="'"$TERMUX_PKG_API_LEVEL"'"/' scripts/build/termux_step_setup_variables.sh

mkdir -p /out/debs
finish() {
  cp -f debs/*.deb /out/debs/ 2>/dev/null || true
  cp -f /out/debs/*.deb /cache_debs/ 2>/dev/null || true
  chmod -R a+rwX /data/data /out 2>/dev/null || true
}
trap finish EXIT
touch /tmp/.build_start
for pkg in $PKGS; do
  echo "==== [$pkg] building (API $TERMUX_PKG_API_LEVEL, arm) ===="
  if ! ./build-package.sh -a arm -o /out/debs "$pkg"; then
    echo "!!! BUILD FAILED: $pkg"
    newest=$(find "$HOME/.termux-build" -name config.log -newer /tmp/.build_start -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)
    if [ -n "$newest" ]; then
      echo "--- NEWEST CONFIG.LOG: $newest"
      cp -f "$newest" /out/failure-config.log 2>/dev/null || true
      grep -n -E 'error:|cannot find|undefined reference|ld\.real: error' "$newest" | head -20 || true
      echo "--- TAIL:"
      tail -120 "$newest" || true
    fi
    exit 1
  fi
  touch /tmp/.build_start
done
cp -f debs/*.deb /out/debs/ 2>/dev/null || true
echo "[*] Built debs:"
ls -la /out/debs
