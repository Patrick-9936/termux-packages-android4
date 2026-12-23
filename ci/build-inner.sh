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

# patchelf is used after builds to guarantee RUNPATH on every ELF in every .deb
# (needed for prebuilt NDK libc++_shared.so and any package bypassing LDFLAGS).
if ! command -v patchelf >/dev/null 2>&1; then
  echo "[*] Fetching prebuilt patchelf 0.18.0 (container apt repos are EOL)..."
  curl -fsSL --retry 3 -o /tmp/patchelf.tar.gz \
    https://github.com/NixOS/patchelf/releases/download/0.18.0/patchelf-0.18.0-x86_64.tar.gz
  tar -xzf /tmp/patchelf.tar.gz -C /tmp
  mkdir -p /usr/local/bin
  install -m 755 /tmp/bin/patchelf /usr/local/bin/patchelf
fi
echo "[*] patchelf: $(patchelf --version 2>&1)"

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

# API-17 build-system patches:
# 1. Link libandroid-support (API17 libc shims) into every cross-compiled package plus
#    DT_RUNPATH=/data/data/com.termux/files/usr/lib (matching stock Termux).
# 2. Patch downloaded termux-elf-cleaner v1.8 source so it does NOT strip DT_RUNPATH/RPATH
#    while still removing GNU_HASH/version sections unsupported by API17 bionic.
python3 - <<'PY'
p = 'scripts/build/termux_step_setup_toolchain.sh'
s = open(p).read()
old = 'if [ "$TERMUX_PKG_DEPENDS" != "${TERMUX_PKG_DEPENDS/libandroid-support/}" ]; then\n\t\tLDFLAGS+=" -landroid-support"\n\tfi'
new = 'if [ "$TERMUX_PKG_NAME" != "libandroid-support" ]; then\n\t\tLDFLAGS+=" -landroid-support"\n\tfi\n\tLDFLAGS+=" -Wl,-rpath,${TERMUX_PREFIX}/lib"'
assert old in s, 'toolchain LDFLAGS block not found'
open(p, 'w').write(s.replace(old, new, 1))

# API-17 SM-T110 CPU has VFPv3-D16 but NO NEON: force non-NEON FPU and disable
# auto/SLP vectorization globally for C and C++ (CXXFLAGS is copied from CFLAGS).
p = 'scripts/build/termux_step_setup_toolchain.sh'
s = open(p).read()
old = 'CFLAGS+=" -march=armv7-a -mfpu=neon -mfloat-abi=softfp -mthumb"'
new = 'CFLAGS+=" -march=armv7-a -mfpu=vfpv3-d16 -mno-neon -mfloat-abi=softfp -mthumb -fno-vectorize -fno-slp-vectorize"'
assert old in s, 'CFLAGS neon line not found'
open(p, 'w').write(s.replace(old, new, 1))

# Keep .symtab mapping symbols ($a/$t/$d) so the mapping-aware NEON audit in CI can
# disassemble ARM/Thumb regions exactly. Binaries are still built without -g.
p = 'scripts/build/termux_step_setup_variables.sh'
s = open(p).read()
if 'TERMUX_PKG_NO_STRIP=false' in s:
    s = s.replace('TERMUX_PKG_NO_STRIP=false', 'TERMUX_PKG_NO_STRIP=true', 1)
    open(p, 'w').write(s)
PY

p = 'scripts/build/termux_step_start_build.sh'
s = open(p).read()
needle = '\t\tif [ "$TERMUX_ELF_CLEANER_SRC" -nt "$TERMUX_ELF_CLEANER" ]; then'
insert = '\t\tsed -i -e \'s/case DT_RPATH: removed_name = "DT_RPATH"; break;/case DT_RPATH: break;/\' -e \'s/case DT_RUNPATH: removed_name = "DT_RUNPATH"; break;/case DT_RUNPATH: break;/\' "$TERMUX_ELF_CLEANER_SRC"\n'
if 'case DT_RUNPATH: break;' not in s:
    assert needle in s, 'elf-cleaner compile block not found'
    s = s.replace(needle, insert + needle, 1)
open(p, 'w').write(s)
PY
grep -n 'rpath\|landroid-support' scripts/build/termux_step_setup_toolchain.sh | head -5
grep -n 'DT_RUNPATH: break' scripts/build/termux_step_start_build.sh | head -3

# Force requested API level everywhere in the build system.
grep -rl --include=build.sh '^TERMUX_PKG_API_LEVEL=' packages 2>/dev/null | xargs -r sed -i -E 's/^TERMUX_PKG_API_LEVEL=.*/TERMUX_PKG_API_LEVEL='"$TERMUX_PKG_API_LEVEL"'/'
sed -i -E 's/TERMUX_PKG_API_LEVEL:="21"/TERMUX_PKG_API_LEVEL:="'"$TERMUX_PKG_API_LEVEL"'"/' scripts/build/termux_step_setup_variables.sh

mkdir -p /out/debs
if [ "${FORCE_REBUILD:-false}" = "true" ]; then
  echo "[*] FORCE_REBUILD=true: clearing .built-packages markers to rebuild everything"
  rm -rf /data/data/.built-packages
  mkdir -p /data/data/.built-packages
fi
fix_deb_rpath() {
  if [ -f /scripts/fix_deb_rpath.py ]; then
    python3 /scripts/fix_deb_rpath.py /out/debs
  else
    echo "[!] /scripts/fix_deb_rpath.py not mounted"
    return 1
  fi
}
finish() {
  cp -f debs/*.deb /out/debs/ 2>/dev/null || true
  fix_deb_rpath || echo "[!] fix_deb_rpath failed in finish trap"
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
fix_deb_rpath
cp -f /out/debs/*.deb /cache_debs/ 2>/dev/null || true
echo "[*] Built debs:"
ls -la /out/debs
