# termux-packages-android4 — Termux 0.118.3 on SM-T110 (Android 4.2.2 / API 17 / armv7)

API-17 rebuild of the Termux bootstrap and a usable APT path for Android 4.2.2 (Samsung SM-T110, armv7, Dalvik).

## Published artifacts (v0.1)

GitHub Release: https://github.com/Patrick-9936/termux-packages-android4/releases/tag/bootstrap-api17-v0.1

| Asset | Size | SHA-256 |
|---|---|---|
| `bootstrap-arm-api17.zip` | 13,119,565 | `aa9507de421ac253c7ab5ea38873f602a6ceea6f5a4b8db133045701d6606927` |
| `libtermux-bootstrap.so` | 13,125,140 | `7ef850682450482122b465c331036f1a77280fae2a15611a41e365525f6867b7` |
| `apt-repo.tar.gz` | 13,894,243 | `5ba969b4f09ba612b2725ad7e4216147d92bbba86350fc87640cb35a0df4b4b3` |
| `audit.txt` | 1,407 | `7067f200e6240be88f698cf3a456e0fe8471d49a79e64eaf6c3c545376012ba8` |

- Green CI run (build + repo + bootstrap + `.so` + audit): https://github.com/Patrick-9936/termux-packages-android4/actions/runs/51384778497
- APT repository (GitHub Pages): https://patrick-9936.github.io/termux-packages-android4/apt
  - `dists/stable/Release`, `dists/stable/main/binary-arm/Packages.gz`, `binary-all/Packages.gz`, `pool/main/.../*.deb`
  - Sources entry baked into the bootstrap:
    `deb [trusted=yes] https://patrick-9936.github.io/termux-packages-android4/apt stable main`

## Bootstrap contents (37 packages)

apt, bash, bzip2, ca-certificates, coreutils, curl, dash, diffutils, dpkg, findutils, gawk, grep, gzip, less, libandroid-glob, libandroid-support, libbz2, libc++, libcurl, libgmp, libiconv, liblzma, libmpfr, libnghttp2, ncurses, openssl, pcre, procps, readline, sed, tar, termux-core, termux-exec, termux-licenses, termux-tools, xz-utils, zlib.

Layout matches `TermuxInstaller.java` from Termux 0.118.3:
- `SYMLINKS.txt` at zip root, lines `<target>←./<path>` (1,028 symlinks)
- entries are prefix-relative (no leading `./`); executable paths under `bin/`, `libexec/`, `lib/apt/methods/`
- `bin/sh` -> `dash`, `bin/bash`, `bin/apt`, `bin/apt-get`, `bin/dpkg`, `bin/pkg`, `bin/login`, `bin/env`
- `etc/apt/sources.list`, `var/lib/dpkg/status`, `var/lib/dpkg/info/*` registered for all 37 packages
- `libexec/installed-tests/` (termux-core / termux-exec ASan test binaries) intentionally stripped from bootstrap
- no `etc/termux/bootstrap/termux-bootstrap-second-stage.sh`: Termux 0.118.3 skips the second stage cleanly; package postinst scripts are stored in `var/lib/dpkg/info/*.postinst` but not executed

## App integration

Replace native library inside the Termux 0.118.3 APK at:

```
lib/armeabi-v7a/libtermux-bootstrap.so
```

`TermuxInstaller.loadZipBytes()` calls `System.loadLibrary("termux-bootstrap")` and `Java_com_termux_app_TermuxInstaller_getZip` returns the embedded `bootstrap-arm-api17.zip` bytes. The stub is ELF32 ARM, PIE shared object, no `DT_NEEDED` dependencies, SysV+GNU hash, built with NDK r20 `armv7a-linux-androideabi17-clang`.

See [INTEGRATION.md](INTEGRATION.md) for the full handoff notes.

## What was fixed for API 17

- `ci/build-inner.sh`: builds packages for `TERMUX_PKG_API_LEVEL=17` with NDK r20 (32-bit arm wrappers only), runs container as root, overlays packages/NDK patches, links `libandroid-support` into every cross-built package, supports `rm-list.txt` and replacement `TERMUX_PKG_DEPENDS` in overlays.
- `overlay/ndk-patches/`:
  - `sys-wait.h.patch` (wait3), `zz-api17-termios-inlines.patch` (TCSAFLUSH duplicate)
  - `zz-api17-cxx-headers.patch`: exposes API-17-incompatible declarations needed by NDK r20 libc++ headers and shimmed functions (`getline/getdelim`, `dprintf`-adjacent headers, `stpcpy/stpncpy`, `execvpe/fexecve`, `mknodat`, `mkfifo` side, `wcstof/wcstoll/wcstoull`, `iswblank`, `uselocale/newlocale/freelocale/duplocale`, `log2/log2f/log2l`, `strtoll_l/strtoull_l/strtold_l`, `at_quick_exit/quick_exit`, `posix_openpt`, `getauxval`).
- `overlay/packages/libandroid-support/api17_compat.c` + `build.sh.append`: runtime shims `mbtowc/wctomb/localeconv/getdelim/getline/dprintf/vdprintf/stpcpy/stpncpy/mkfifo/getauxval/__cxa_thread_atexit_impl/at_quick_exit/quick_exit/wcstof/wcstoll/wcstoull/strtoll_l/strtoull_l/strtold_l/log2/log2f/log2l/mknodat/execvpe/fexecve/posix_openpt/getentropy/major/minor`, linked with `-lm` (rev 17).
- `overlay/packages/openssl/zz-api17-armcap.patch`: skip `getauxval` probing on `__ANDROID_API__ < 18`, use SIGILL probing.
- Dead upstream URL overrides: zlib (`zlib.net/fossils`), procps (`downloads.sourceforge.net`), pcre (SourceForge), dpkg (`snapshot.debian.org`).
- Package trims/overrides: `ca-certificates` (no Java keystore / java subpackage), apt (no gpgv, no apt-transport-tor; sources.list points to this repo), termux-tools (no termux-am/psmisc), pcre `--disable-cpp`, libgmp `--disable-cxx`, dash stat64/signal patches.

## Static ELF audit (v0.1)

`scripts/audit_bootstrap.py` on `bootstrap-arm-api17.zip`:

- 135 ELF files; 40 shipped shared libraries
- `.note.android.ident`: API 17 (134), API 16 (1)
- **No unresolved strong symbols** against API-17 system libs + shipped libs + executable dynsym exports
- 1,028 symlinks, 0 malformed; all targets resolve within bootstrap/prefix
- Remaining informational weak undefined symbols: `__cxa_type_match`, `__libc_current_sigrtmax`, `__libc_current_sigrtmin` (weak ABI symbols, harmless if absent)
- `audit.txt` in the release is the exact CI report: `=== RESULT: PASS ===`

## Build

Workflow: `.github/workflows/build-test.yml` (`build-api17`, inputs `packages`, `api_level=17`). Example:

```
gh workflow run build-test.yml -R Patrick-9936/termux-packages-android4 --ref main \
  -f packages="libandroid-support" -f api_level=17
```

Local assembly scripts: `scripts/prune_debs.py`, `scripts/make_apt_repo.py`, `scripts/make_bootstrap.py`, `scripts/audit_bootstrap.py`, `scripts/termux_bootstrap_stub.c` (copied to `ci/` for container build), `ci/make_bootstrap_so.sh`.

## Known limits / not yet verified on tablet

- Not run on real SM-T110 hardware yet; all checks are CI build + static ELF audit + archive/HTTP structure checks.
- No on-device `apt update` / `pkg install` run yet (repo metadata/HTTP and SHA-256 verified from CI; local apt test blocked by Termux prefix layout).
- Unsigned APT repo (`[trusted=yes]`); no `gpgv`/`termux-keyring` in bootstrap.
- Not included: `termux-am`, `termux-am-socket`, `psmisc`, `busybox`, `gpgv`, `apt-transport-tor`, `ca-certificates-java`, `ed`, `debianutils`, `dos2unix`, `inetutils`, `nano`, `net-tools`, `patch`, `unzip`, `util-linux`, `termux-api`; `command-not-found` is a bash recommend and is absent.
- `termux-exec` preload symlink is present (`lib/libtermux-exec-ld-preload.so`), but its `postinst` is not executed because no second-stage script is shipped.
- C++ works because the NDK r20 headers are patched and shims are linked globally; this is an ABI/header compatibility shim layer, verify runtime behavior on Dalvik/API17 bionic.
