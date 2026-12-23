# INTEGRATION — Termux 0.118.3 on Android 4.2.2 (API 17), armv7

## 1. Embed the bootstrap into the app APK

The stock Termux 0.118.3 app loads the bootstrap through a native JNI function:

```java
// TermuxInstaller.java
public static byte[] loadZipBytes() {
    System.loadLibrary("termux-bootstrap");
    return getZip();
}
private static native byte[] getZip();
```

Replace this file in the APK (and re-sign the APK):

```
lib/armeabi-v7a/libtermux-bootstrap.so
```

Use the release asset:

- URL: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/libtermux-bootstrap.so
- Size: 13,125,140 bytes
- SHA-256: `7ef850682450482122b465c331036f1a77280fae2a15611a41e365525f6867b7`

The `.so` is a 32-bit ARM PIE shared object built for API 17 with NDK r20 (`armv7a-linux-androideabi17-clang`), has no `DT_NEEDED` dependencies, both SysV and GNU hash tables, and exports `Java_com_termux_app_TermuxInstaller_getZip` returning the embedded `bootstrap-arm-api17.zip` bytes (`blob`/`blob_size`).

Alternative: if a custom installer extracts the zip directly, use:

- `bootstrap-arm-api17.zip` — 13,119,565 bytes, sha256 `aa9507de421ac253c7ab5ea38873f602a6ceea6f5a4b8db133045701d6606927`

`TermuxInstaller` expectations (all satisfied):
- `zipEntry.getName().equals("SYMLINKS.txt")` -> present at zip root (no `./` prefix on any entry)
- each `SYMLINKS.txt` line is `<target>←./<relative-path>` (U+2190 left arrow, 1,028 entries)
- files extracted under `$STAGING_PREFIX`, then `$STAGING_PREFIX` renamed to `$PREFIX` (`/data/data/com.termux/files/usr`)
- `bin/`, `libexec/`, `lib/apt/apt-helper`, `lib/apt/methods/` files get chmod 0700; all scripts there are present
- no `etc/termux/bootstrap/termux-bootstrap-second-stage.sh`, so the app logs "Not running Termux bootstrap second stage" and proceeds (no postinst execution)

App-side prerequisites handled by the other agent (not in this repo): minSdk/API17 smali/native patches, Dalvik-compatible `libtermux.so`, etc. This repo only supplies the bootstrap/libtermux-bootstrap.so/repo.

## 2. APT repository

Sources list installed in the bootstrap:

```
deb [trusted=yes] https://patrick-9936.github.io/termux-packages-android4/apt stable main
```

Repository is on branch `gh-pages` at `apt/`:

- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/Release
- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/main/binary-arm/Packages.gz
- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/main/binary-all/Packages.gz
- pool: `apt/pool/main/<first-letter>/<pkg>/<deb>`

Release asset mirror: `apt-repo.tar.gz` (13,894,243 bytes, sha256 `5ba969b4f09ba612b2725ad7e4216147d92bbba86350fc87640cb35a0df4b4b3`).

Verified from CI/host:
- `Release` and `Packages.gz` served over HTTPS match local hashes byte-for-byte (HTTP 200)
- package `.deb` URLs under `pool/main/...` return HTTP 200 with expected content-length
- `Packages` has 58 arm entries + 3 all entries (includes static/subpackages built in the same closure)
- signed? No. Unsigned repo with `[trusted=yes]`; no `gpgv`/keyring needed.

On device `pkg update` / `apt update` / `pkg install` were **not** executed yet (no SM-T110 run in CI). If apt complains about missing lists/partial, ensure `$PREFIX/var/lib/apt/lists/partial`, `$PREFIX/var/lib/dpkg/info` and `$PREFIX/etc/apt/sources.list` exist (all are populated by `scripts/make_bootstrap.py`).

Fallback if apt is unusable on API17: `dpkg` is included, so `dpkg -i <file>.deb` works as a minimal package path; the `.deb` files are in the release `apt-repo.tar.gz` and on gh-pages.

## 3. Release URLs

- Release page: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.1
- `bootstrap-arm-api17.zip`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/bootstrap-arm-api17.zip
- `bootstrap-arm-api17.zip.sha256`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/bootstrap-arm-api17.zip.sha256
- `libtermux-bootstrap.so`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/libtermux-bootstrap.so
- `libtermux-bootstrap.so.sha256`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/libtermux-bootstrap.so.sha256
- `apt-repo.tar.gz`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/apt-repo.tar.gz
- `audit.txt`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.1/audit.txt

Green CI run: https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51384778497

## 4. Audit summary

`scripts/audit_bootstrap.py bootstrap-arm-api17.zip --api-exports api-exports/17`:

- 135 ELF files, all ELF32 ARM; 134 note API 17, 1 note API 16
- 40 shipped `.so` libs; all `DT_NEEDED` resolved via shipped libs or API-17 system libs (libc/libm/libdl/liblog/libandroid/libz)
- Strong undefined symbols: **NONE unresolved**
- Informational weak undefined: `__cxa_type_match`, `__libc_current_sigrtmax`, `__libc_current_sigrtmin` (weak, optional ABI symbols; not fatal for Android linker); `getentropy` in libcrypto is weak and also satisfied by the `libandroid-support` shim in rev 17
- 1,028 symlinks, 0 malformed; validated all symlink targets resolve (after resolving symlink chains) within the bootstrap prefix
- Required bootstrap paths present: `bin/bash`, `bin/dash`, `bin/sh` (via SYMLINKS), `bin/coreutils`, `bin/apt`, `bin/dpkg`, `bin/login`, `bin/pkg`, `lib/libandroid-support.so`

## 5. Known limits / what remains untested on the tablet

- Runtime boot and interactive shell on the SM-T110 are untested here; the bootstrap is statically audited and structurally validated only.
- `apt update`/`pkg install` on API17 bionic/Dalvik untested; APT 1.4.10 is C++ linked against NDK r20 libc++_shared.so whose only API17-missing strong symbol (`__cxa_thread_atexit_impl`) is provided by `libandroid-support.so` (now linked into every package via global `-landroid-support`). Verify on device.
- The app's own `libtermux.so`/smali compatibility is outside this repo (see other agent).
- Not shipped: `termux-am`, `termux-am-socket`, `psmisc`, `busybox`, `gpgv`, `apt-transport-tor`, `ca-certificates-java`, `ed`, `debianutils`, `dos2unix`, `inetutils`, `nano`, `net-tools`, `patch`, `unzip`, `util-linux`, `termux-api`, `command-not-found`. Requests for those packages will fail in the repo until built.
- Package `postinst` scripts (notably `termux-exec.postinst`) are stored in `var/lib/dpkg/info/` but not executed because the bootstrap omits the second-stage script. `termux-exec`'s preload shared libs and wrapper binaries are installed and `lib/login` detects `lib/libtermux-exec-ld-preload.so`.
- No signing key/GPGV: repo is `[trusted=yes]` only.
- Rebuilding individual packages: CI cache stores `.built-packages` markers; bump `TERMUX_PKG_REVISION` in the relevant `overlay/packages/<pkg>/build.sh.append` or run the package explicitly (e.g. `-f packages="libandroid-support"`). If a base package is skipped, its cached `.deb` is still copied to `out/debs`.
