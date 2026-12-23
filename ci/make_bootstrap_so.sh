#!/bin/bash
# Runs INSIDE termux/package-builder:legacy with /out and /ci mounted.
# Compiles the minimal JNI wrapper around /out/bootstrap-arm-api17.zip for API 17 armv7.
set -eu
NDK="${NDK:-/home/builder/lib/android-ndk}"
CC="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi17-clang"
ZIP="${1:-/out/bootstrap-arm-api17.zip}"
OUT="${2:-/out/libtermux-bootstrap.so}"
echo "[*] CC=$CC"
"$CC" --version | head -1
"$CC" -shared -fPIC -Oz -nostdlib \
  -Wl,--hash-style=both -Wl,-soname,libtermux-bootstrap.so -Wl,-z,relro,-z,now \
  -Wl,-rpath,/data/data/com.termux/files/usr/lib \
  -I"$NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/include" \
  -DBOOTSTRAP_ZIP="$ZIP" \
  -o "$OUT" /ci/termux_bootstrap_stub.c
ls -la "$OUT"
readelf -h "$OUT" | grep -E 'Class|Machine|Type'
readelf -d "$OUT" | grep -E 'SONAME|HASH|NEEDED|RUNPATH' || true
sha256sum "$OUT"
