# INTEGRATION — Termux 0.118.3 on Android 4.2.2 (API 17), armv7 — v0.5

## 0. v0.5 release (current)

- Release: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.5
- `bootstrap-arm-api17.zip`: 16,971,189 bytes, sha256 `d92b1b9115618389298557c24fdeec9e3ecfcca089786624ad1c134c7e6890a4`
- `libtermux-bootstrap.so`: 16,975,380 bytes, sha256 `a4294fdb87b51d05c27ef81542082df080b707d0641fe2466702572ec1cd8d3e`
- `apt-repo.tar.gz`: 16,223,333 bytes, sha256 `3e1b85f44c53fa8df51c0d41e360ad89d221142d1751ecfbf29709fae8b7c02c`
- `audit.txt`: 2,118 bytes, sha256 `6c8abd96e5f7b1bc83f02e6b2777f7c4b3909d8b4eda8cf3bc58059b2904827d`
- `neon-audit.txt`: 274 bytes, sha256 `896ace9bcac7657639bb4d004103d1161fde35880eae068ef3fea08a3e30ba51`
- `smoke-report.txt`: 398 bytes, sha256 `4d89ba9cceea1d0fc98a98ab9ed80c16e939d19e2b22df896d1bd16cc722f776`
- Green CI: https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51460584019
- API17 emulator verification (clean v0.5 bootstrap): https://github.com/Patrick-9936/termux-android4-test/actions/runs/51462549470
- Contents: 41 packages / 65 pool debs (62 arm + 3 all); 134 bootstrap ELFs all with `DT_RUNPATH=/data/data/com.termux/files/usr/lib`, `DT_HASH`; 326 SYMLINKS; 0 real NEON (mapping-aware Capstone audit across 446 ELFs); `coreutils` 8.31-6 with the `strtod`/`strtold` recursion fix.
- APT repo gh-pages updated with `coreutils_8.31-6_arm.deb` (`Packages`, `Packages.gz`, `Release`); old 8.31-5 removed.
- v0.5 changes only coreutils 8.31-5 -> 8.31-6 (plus APT repo metadata and bootstrap rebuild); second-stage, login `LD_LIBRARY_PATH`, RUNPATH, DT_HASH and no-NEON guarantees from v0.4/v0.3 retained.


## 1. Embed the bootstrap into the app APK

Termux 0.118.3 loads the bootstrap through JNI:

```java
public static byte[] loadZipBytes() {
    System.loadLibrary("termux-bootstrap");
    return getZip();
}
private static native byte[] getZip();
```

Replace in the APK and re-sign:

```
lib/armeabi-v7a/libtermux-bootstrap.so
```

- URL: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/libtermux-bootstrap.so
- Size: 14,091,796 bytes
- SHA-256: `7e2047c783d4906f00d6a104adfe0fc55e61caf22bbdea71a9de0af70e5a219d`
- ELF32 ARM PIE, no `DT_NEEDED`, `RUNPATH [/data/data/com.termux/files/usr/lib]`, SysV+GNU hash, exports `Java_com_termux_app_TermuxInstaller_getZip` returning embedded zip bytes.

Alternative direct zip:
- `bootstrap-arm-api17.zip` — 14,088,126 bytes, sha256 `1c921e62310995709c068eddc3ae5d8cafa0d76a0a6d57564a51db8eccdac7b5`

`TermuxInstaller` expectations satisfied:
- `SYMLINKS.txt` at zip root (U+2190 format, 326 links, all targets validate)
- prefix-relative entries (no `./`), executable bits under `bin/`, `libexec/`, `lib/apt/methods/`
- `etc/termux/bootstrap/termux-bootstrap-second-stage.sh` present with zip mode **0700** and executable; app runs it via ExecutionCommand after extraction; script sets `LD_LIBRARY_PATH` first, runs `*.postinst configure` + explicit `termux-exec-ld-preload-lib setup -v` + `dpkg --configure -a`, logs, and **always exits 0** (nonzero would make the app delete the prefix).
- `bin/login` exports `LD_LIBRARY_PATH="/data/data/com.termux/files/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"` on line 4 before any exec/preload. No libandroid-compat injection (clean base for main repack).
- Every ELF (134 in bootstrap) has `DT_RUNPATH`/`RPATH = /data/data/com.termux/files/usr/lib`; every published pool `.deb` ELF (156 across 65 debs) also has it, and absolute `DT_NEEDED` entries were normalized (libandroid-support now has SONAME).
- `bin/dash` NEEDED: `libandroid-support.so, libdl.so, libc.so` (RUNPATH present; can start and export LD_LIBRARY_PATH; note dash links libandroid-support now via global shim link).

App-side smali/native changes (`libtermux.so`, API17 app patches) remain with the other agent/outside this repo.

## 2. APT repository and `pkg`

Sources list baked in bootstrap:

```
deb [trusted=yes] https://patrick-9936.github.io/termux-packages-android4/apt stable main
```

- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/Release
- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/main/binary-arm/Packages.gz (62 arm stanzas)
- https://patrick-9936.github.io/termux-packages-android4/apt/dists/stable/main/binary-all/Packages.gz (3 all stanzas)
- pool: 65 debs at `apt/pool/main/<letter>/<pkg>/<deb>`
- Release asset mirror: `apt-repo.tar.gz` — 14,707,167 bytes, sha256 `3e77b2f5599e146ae8b666d27a26ec025dd8c15683fe335c120ffa90dfb094a1`

Verified (CI smoke + host after gh-pages publish):
- CI `smoke_test_bootstrap.py`: PASS — zip structure/mode/login/second-stage/status, 69 shell scripts syntax via `dash -n`/`bash -n`, 134 bootstrap ELFs RUNPATH, 65 pool debs `dpkg-deb --info/--contents`, Release SHA256 size entries, Packages Size/SHA256 and local pool match, pool ELF RUNPATH, JNI .so embedded zip bytes, remote Pages reachability.
- Host after push: remote `Release` and `Packages.gz` byte-identical to local repo; HTTP 200 for busybox/nano/unzip/patch pool URLs; release zip URL 200 with expected content-length.
- CA paths verified in binaries: `lib/libcurl.so` contains `/data/data/com.termux/files/usr/etc/tls/cert.pem`, `lib/libcrypto.so.1.1` contains `/data/data/com.termux/files/usr/etc/tls`; `etc/tls/cert.pem` present (233,263 bytes, PEM validated by smoke/audit). `etc/ssl/certs`/`etc/ssl/cert.pem` are not created (curl/openssl configured for `etc/tls`).
- `bin/pkg` shebang `#!/data/data/com.termux/files/usr/bin/sh`, no unsubstituted placeholders; `var/lib/apt/lists/partial`, `var/cache/apt/archives/partial`, `var/lib/dpkg/info`, `tmp` present; `var/lib/dpkg/status` 41 packages all `install ok installed` with info lists.
- On-device `apt update` / `pkg install` still not executed (no SM-T110 run in CI); run `sh docs/device-smoke-test.sh` on the tablet. `dpkg -i <deb>` fallback works with included dpkg.

## 3. Release URLs (v0.3)

- Release page: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.3
- `bootstrap-arm-api17.zip`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/bootstrap-arm-api17.zip
- `bootstrap-arm-api17.zip.sha256`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/bootstrap-arm-api17.zip.sha256
- `libtermux-bootstrap.so`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/libtermux-bootstrap.so
- `libtermux-bootstrap.so.sha256`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/libtermux-bootstrap.so.sha256
- `apt-repo.tar.gz`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/apt-repo.tar.gz
- `audit.txt`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/audit.txt
- `smoke-report.txt`: https://github.com/Patrick-9936/termux-packages-android4/releases/download/bootstrap-api17-v0.3/smoke-report.txt

Green CI: https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51409575973

## 4. Static audit / RUNPATH summary

- 134 bootstrap ELFs, 40 shipped `.so`; all ELF32 ARM; notes API17/API16.
- `DT_RUNPATH`/`RPATH` `/data/data/com.termux/files/usr/lib`: 134/134 bootstrap ELFs, 156/156 ELFs in 65 pool debs (also 167/167 ELFs in 87 raw/cache debs during build).
- `DT_HASH` SysV hash present on every ELF (audit enforces).
- Strong undefined symbols: **NONE** unresolved.
- Weak informational only: `__cxa_type_match`, `__libc_current_sigrtmax`, `__libc_current_sigrtmin`.
- 326 SYMLINKS entries, 0 malformed, 0 dangling after pruning busybox service links.

## 5. Second stage behavior

`/data/data/com.termux/files/usr/etc/termux/bootstrap/termux-bootstrap-second-stage.sh`:
1. exports `PREFIX`, `LD_LIBRARY_PATH`, `PATH`, `ANDROID__BUILD_VERSION_SDK` (default 17), umask 077;
2. creates lock symlink and base apt/dpkg dirs;
3. runs each `var/lib/dpkg/info/*.postinst configure` in `/` with dpkg env vars (currently `termux-exec.postinst`; nano postinst gracefully skips missing update-alternatives);
4. runs `termux-exec-ld-preload-lib setup -v` explicitly (sets primary `libtermux-exec-ld-preload.so`);
5. runs `dpkg --configure -a` (statuses already installed; harmless);
6. logs and exits 0 on all paths.

## 6. Remaining limits / untested on device

- Runtime shell login and package install on SM-T110 not yet observed; use `docs/device-smoke-test.sh`.
- Unsigned repo (`[trusted=yes]`), no gpgv/keyring.
- Not shipped: termux-am, termux-am-socket, psmisc (upstream tarball gone), busybox services logger symlinks removed (targets absent termux-services), gpgv, apt-transport-tor, ca-certificates-java, git, util-linux, ed, debianutils, dos2unix, inetutils, net-tools, patch is shipped, command-not-found, termux-api.
- No libandroid-compat preload injected in v0.3; main integration repacks login/preload separately.
- C++/libc++_shared relies on API17 header patches + libandroid-support shims; confirm runtime on Dalvik/API17.
- CI cache note: `.built-packages` markers skip already-built package versions; bump overlay `TERMUX_PKG_REVISION` or pass `force_rebuild=true` to rebuild all.
