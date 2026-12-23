# termux-packages-android4 — Termux 0.118.3 on SM-T110 (Android 4.2.2 / API 17 / armv7)

API-17 rebuild of the Termux bootstrap and a usable APT path for Android 4.2.2 (Samsung SM-T110, armv7, Dalvik).

## Published artifacts (v0.5 — current)

GitHub Release: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.5

| Asset | Size | SHA-256 |
|---|---:|---|
| `bootstrap-arm-api17.zip` | 16,971,189 | `d92b1b9115618389298557c24fdeec9e3ecfcca089786624ad1c134c7e6890a4` |
| `libtermux-bootstrap.so` | 16,975,380 | `a4294fdb87b51d05c27ef81542082df080b707d0641fe2466702572ec1cd8d3e` |
| `apt-repo.tar.gz` | 16,223,333 | `3e1b85f44c53fa8df51c0d41e360ad89d221142d1751ecfbf29709fae8b7c02c` |
| `audit.txt` | 2,118 | `6c8abd96e5f7b1bc83f02e6b2777f7c4b3909d8b4eda8cf3bc58059b2904827d` |
| `neon-audit.txt` | 274 | `896ace9bcac7657639bb4d004103d1161fde35880eae068ef3fea08a3e30ba51` |
| `smoke-report.txt` | 398 | `4d89ba9cceea1d0fc98a98ab9ed80c16e939d19e2b22df896d1bd16cc722f776` |

- Green CI run (build coreutils rev6, APT repo, bootstrap, no-NEON audit, smoke): https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51460584019
- API17 emulator verification (clean v0.5 bootstrap, manual staging): https://github.com/Patrick-9936/termux-android4-test/actions/runs/51462549470 — all coreutils `sleep 0.1`, `sleep 1`, `timeout 1 true`, `timeout 1` (124) and preload variants pass; `seq 0.1 0.1 0.3`, `printf %.2f`, `date`, `stat`, `kill -0`, `pwd`, `realpath`, `nproc`, `mktemp`, `stdbuf` pass.
- APT repository updated on gh-pages with `coreutils_8.31-6_arm.deb`; Packages/Release hashes verified remotely.
- Bootstrap: **41 packages**, **65 pool debs** (62 arm + 3 all), **134 ELFs** (all RUNPATH, DT_HASH), **326 symlinks**, 0 NEON in mapping-aware audit (446 ELFs scanned incl. debs). `coreutils` 8.31-6 included.

### v0.5 root cause / fix: coreutils `sleep`/`timeout` SIGSEGV (exit 139)

- NDK r20 API17 `<stdlib.h>` aliases `strtold` to the libc `strtod` symbol via `__RENAME_LDBL(strtod, 3, 21)`; API17 libc has no separate `strtold`.
- Coreutils cross-configure sets `HAVE_STRTOLD=0` and guesses `strtod` is non-C99 (`REPLACE_STRTOD=1`). Gnulib then compiles `lib/strtold.c`, whose `strtold` definition is symbol-renamed to `strtod` and whose body calls `rpl_strtod` (macro-renamed `strtod`). This emits a local `strtod` trampoline to `rpl_strtod`; inside `rpl_strtod` the underlying libc `strtod()` call binds to that local trampoline instead of libc, causing infinite recursion -> stack overflow -> SIGSEGV.
- Affected every caller of `cl_strtod`/`rpl_strtod`: `sleep`, `timeout`, `tail -s`, `seq`, `sort -g`, `printf` floats, etc.
- Fix: `overlay/packages/coreutils/build.sh.append` sets `ac_cv_func_strtold=yes` and `gl_cv_func_strtold_works=yes` (bionic header maps `strtold` to `strtod`), preventing gnulib's colliding `lib/strtold.c`; `rpl_strtod` stays enabled and resolves `strtod` as `UND` from libc. Bumped `TERMUX_PKG_REVISION=6`. Added static regression guard in `scripts/smoke_test_bootstrap.py` (no local `strtod`/`strtold` wrapper; `rpl_strtod` must import libc `strtod`) and applet checks in `docs/device-smoke-test.sh`.

## Published artifacts (v0.3 — previous)


GitHub Release: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.3

| Asset | Size | SHA-256 |
|---|---:|---|
| `bootstrap-arm-api17.zip` | 14,088,126 | `1c921e62310995709c068eddc3ae5d8cafa0d76a0a6d57564a51db8eccdac7b5` |
| `libtermux-bootstrap.so` | 14,091,796 | `7e2047c783d4906f00d6a104adfe0fc55e61caf22bbdea71a9de0af70e5a219d` |
| `apt-repo.tar.gz` | 14,707,167 | `3e77b2f5599e146ae8b666d27a26ec025dd8c15683fe335c120ffa90dfb094a1` |
| `audit.txt` | 2,118 | `4991cadf17569b6bf7172fc8bc7164cf5ec3c31f50477734f26764551367d3b8` |
| `smoke-report.txt` | 398 | `04bf8e4e7d89871bd34ebd61c4aa9cb6995026558bac4d2cc9502e54a09ca26b` |

- Green CI run (full rebuild + v0.3 + extras + smoke): https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51409575973
- APT repository (GitHub Pages): https://patrick-9936.github.io/termux-packages-android4/apt
  - `dists/stable/Release`, `dists/stable/main/binary-arm/Packages.gz`, `binary-all/Packages.gz`, `pool/main/.../*.deb`
  - Sources entry baked into the bootstrap:
    `deb [trusted=yes] https://patrick-9936.github.io/termux-packages-android4/apt stable main`

v0.1 (old, missing RUNPATH — do not use): https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.1

## Critical v0.3 fixes

- **DT_RUNPATH on every ELF** — every ELF executable/shared library in the bootstrap and in every pool `.deb` has `RUNPATH [/data/data/com.termux/files/usr/lib]` (matching stock Termux):
  - link time: global `LDFLAGS += -Wl,-rpath,${TERMUX_PREFIX}/lib` in `ci/build-inner.sh` (patches termux `termux_step_setup_toolchain.sh`);
  - `termux-elf-cleaner` v1.8 source patched in `ci/build-inner.sh` to keep `DT_RUNPATH`/`DT_RPATH` (still strips GNU_HASH/version sections for API17);
  - post-build `scripts/fix_deb_rpath.py` uses `patchelf` (prebuilt 0.18.0 fetched into container) to guarantee RUNPATH on prebuilt/exception ELFs (e.g. NDK `libc++_shared.so`) and to normalize absolute `DT_NEEDED` paths (e.g. libtool-generated `/data/data/.../libandroid-support.so` -> `libandroid-support.so`); `libandroid-support.so` now has `DT_SONAME`.
  - Verified counts: **134/134 bootstrap ELFs**, **156/156 ELFs across 65 pool debs** (167/167 ELFs across 87 cached/extra debs). `audit_bootstrap.py` now FAILS if any ELF lacks exact RUNPATH/RPATH or SysV `DT_HASH`; `fix_deb_rpath.py --check` runs in CI before publishing.
- **`bin/login`** exports `LD_LIBRARY_PATH="/data/data/com.termux/files/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"` on line 4, before any exec/preload logic; `dash` only needs `libc.so`/`libdl.so` (verified; also has RUNPATH). No libandroid-compat preload is injected here.
- **Bootstrap second stage** at exact Termux 0.118.3 path `etc/termux/bootstrap/termux-bootstrap-second-stage.sh` (mode 0700 in zip, mode 0700/executable on extraction, POSIX `#!/data/data/com.termux/files/usr/bin/sh`, always `exit 0`):
  - sets `TERMUX_PREFIX`, `LD_LIBRARY_PATH`, `PATH`, `ANDROID__BUILD_VERSION_SDK=17` default, creates lock symlink and apt/dpkg dirs, validates `var/lib/dpkg/status`/`available`;
  - runs every `var/lib/dpkg/info/*.postinst configure` (with dpkg maintainer-script env), including `termux-exec.postinst`; failures are logged and ignored;
  - explicitly runs `termux-exec-ld-preload-lib setup -v`;
  - runs `dpkg --configure -a` and logs but never fails the app.
- **Extra packages** built and added to bootstrap + repo: `busybox` 1.31.1-2, `nano` 4.6, `unzip` 6.0, `patch` 2.7.6 (busybox dead service logger symlinks to absent termux-services removed). Bootstrap now has **41 packages**; repo has 65 pool debs (62 arm + 3 all).

## Bootstrap contents (41 packages)

apt, bash, busybox, bzip2, ca-certificates, coreutils, curl, dash, diffutils, dpkg, findutils, gawk, grep, gzip, less, libandroid-glob, libandroid-support, libbz2, libc++, libcurl, libgmp, libiconv, liblzma, libmpfr, libnghttp2, nano, ncurses, openssl, patch, pcre, procps, readline, sed, tar, termux-core, termux-exec, termux-licenses, termux-tools, unzip, xz-utils, zlib.

Layout matches `TermuxInstaller.java` from Termux 0.118.3:
- `SYMLINKS.txt` at zip root, lines `<target>←./<path>` (326 symlinks, 0 malformed, all resolve — dangling busybox service links pruned)
- entries are prefix-relative (no leading `./`); executable paths under `bin/`, `libexec/`, `lib/apt/methods/`
- `bin/sh` -> `dash`, `bin/bash`, `bin/apt`, `bin/apt-get`, `bin/dpkg`, `bin/pkg`, `bin/login`, `bin/env`, `bin/busybox`, `bin/nano`, `bin/unzip`, `bin/patch`
- `etc/apt/sources.list`, `etc/tls/cert.pem`, `var/lib/dpkg/status` + info for all 41 packages, `var/lib/apt/lists/partial` etc.
- `etc/termux/bootstrap/termux-bootstrap-second-stage.sh` (0700)
- `libexec/installed-tests/` stripped from bootstrap

## App integration

Replace native library inside the Termux 0.118.3 APK at:

```
lib/armeabi-v7a/libtermux-bootstrap.so
```

`TermuxInstaller.loadZipBytes()` calls `System.loadLibrary("termux-bootstrap")` and `Java_com_termux_app_TermuxInstaller_getZip` returns the embedded `bootstrap-arm-api17.zip` bytes. The stub is ELF32 ARM, PIE shared object, no `DT_NEEDED`, `RUNPATH /data/data/com.termux/files/usr/lib`, SysV+GNU hash, built with NDK r20 `armv7a-linux-androideabi17-clang`. See [INTEGRATION.md](INTEGRATION.md).

## CI and verification

Workflow `.github/workflows/build-test.yml` (`build-api17` inputs: `packages`, `api_level=17`, `force_rebuild`, `bootstrap_roots`). The pipeline:
1. builds packages inside termux builder container as root, with overlays/NDK patches; fetches patchelf 0.18.0; rebuilds all deps when `force_rebuild=true`;
2. `fix_deb_rpath.py` post-processes all `.deb`s and validates RUNPATH/no absolute NEEDED;
3. `make_apt_repo.py` refuses debs lacking RUNPATH; builds repo;
4. `make_bootstrap.py` includes second stage, prunes dangling symlinks/tests, validates RUNPATH;
5. builds `libtermux-bootstrap.so` with embedded zip;
6. `audit_bootstrap.py` must PASS (strong symbols, RUNPATH, DT_HASH, second stage, login, certs, sources.list, dirs);
7. `smoke_test_bootstrap.py` must PASS: SYMLINKS resolution, dash/bash `-n` on 69 scripts, dpkg status, CA paths in libcurl/libcrypto, JNI .so embedded bytes, APT Release hashes, Packages/Size/SHA256, dpkg-deb validation of 65 debs, pool ELF RUNPATH, remote Pages reachability.

Static audit v0.3: 134 ELFs (all 32-bit ARM, API16/17 notes), 40 shipped shared libs, **no unresolved strong symbols**, only weak informational `__cxa_type_match`, `__libc_current_sigrtmax`, `__libc_current_sigrtmin`. `audit.txt` + `smoke-report.txt` are in the release and repo (`audit-v0.3.txt`, `smoke-report-v0.3.txt`).

For on-tablet verification use `docs/device-smoke-test.sh` (runs core binaries, login LD_LIBRARY_PATH, apt update, `pkg install` nano/unzip/patch/busybox if available, CA/curl; writes `~/device-smoke-report.txt`).

## Known limits / not yet verified on tablet

- **Not executed on real SM-T110 hardware yet**; all checks are CI builds + static/structural smoke + HTTP checks. `docs/device-smoke-test.sh` is provided for the device run.
- APT `update`/`pkg install` on API17 bionic/Dalvik not run on device yet; CI validates repo metadata, hashes, HTTPS serving, and `.deb` structure; local APT test blocked by Termux prefix layout.
- Unsigned APT repo (`[trusted=yes]`); no `gpgv`/`termux-keyring`.
- Not included: `termux-am`, `termux-am-socket`, `psmisc` (23.2 tarball no longer hosted), `gpgv`, `apt-transport-tor`, `ca-certificates-java`, `git`, `util-linux`, `ed`, `debianutils`, `dos2unix`, `inetutils`, `net-tools`, `command-not-found`, `termux-api`. `pkg`/`login` do not require busybox now that it is included (login preload check `busybox true` works); `pkg` does not require `command-not-found`.
- C++ relies on patched NDK r20 headers + libandroid-support shims + libc++_shared.so (RUNPATH added post-link); runtime behavior to be confirmed on Dalvik/API17 bionic.
- Base bootstrap stays clean: **no `libandroid-compat.so` or compat preload login patch** is included here; main integration injects that in its own repack.
- `termux-exec.postinst` runs in second stage; explicit `termux-exec-ld-preload-lib setup` fallback included; `login` still has stock preload test `busybox true` (works because busybox is in bootstrap).
