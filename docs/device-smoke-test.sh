#!/data/data/com.termux/files/usr/bin/sh
# Device smoke test for API17 Termux bootstrap (SM-T110 / Android 4.2.2).
# Run inside Termux on the tablet after first launch / app repack:
#   sh ~/device-smoke-test.sh
# Writes a report to ~/device-smoke-report.txt and prints it.

REPORT="${HOME:-/data/data/com.termux/files/home}/device-smoke-report.txt"
: > "$REPORT" 2>/dev/null || REPORT="/data/data/com.termux/files/usr/tmp/device-smoke-report.txt"
exec > "$REPORT" 2>&1

PREFIX=/data/data/com.termux/files/usr
export PATH="$PREFIX/bin:/system/bin:$PATH"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

fail=0
say() { echo "$*"; }
section() { echo; echo "=== $* ==="; }
run_check() {
	desc="$1"; shift
	echo "--- $desc"
	echo "$ $*"
	"$@"
	rc=$?
	if [ $rc -eq 0 ]; then echo "RESULT: OK ($desc)"; else echo "RESULT: FAIL rc=$rc ($desc)"; fail=$((fail+1)); fi
}

echo "Termux API17 device smoke test"
echo "date: $(date 2>/dev/null)"
echo "uname: $(uname -a 2>/dev/null)"
echo "id: $(id 2>/dev/null)"
echo "getprop ro.build.version.sdk: $(getprop ro.build.version.sdk 2>/dev/null || echo unknown)"
echo "getprop ro.product.cpu.abi: $(getprop ro.product.cpu.abi 2>/dev/null || echo unknown)"
echo "PREFIX=$PREFIX"
echo "LD_LIBRARY_PATH=$LD_LIBRARY_PATH"
echo "SHELL=$SHELL TERM=$TERM"

section "Core bootstrap binaries"
run_check "bash --version" "$PREFIX/bin/bash" --version
run_check "dash -c echo" "$PREFIX/bin/dash" -c 'echo dash-ok'
run_check "coreutils ls" "$PREFIX/bin/coreutils" --version
run_check "coreutils sleep 0.1" "$PREFIX/bin/sleep" 0.1
run_check "coreutils sleep 1" "$PREFIX/bin/sleep" 1
run_check "coreutils timeout 1 true" "$PREFIX/bin/timeout" 1 "$PREFIX/bin/true"
run_check "coreutils timeout 1 sleep 5" sh -c "$PREFIX/bin/timeout 1 $PREFIX/bin/sleep 5; rc=\$?; echo timeout-rc=\$rc; [ \"\$rc\" -eq 124 ]"
run_check "coreutils seq 0.1 0.1 0.3" sh -c "$PREFIX/bin/seq 0.1 0.1 0.3 | tr '\\n' ' ' | grep -q '0.1 0.2 0.3'"
run_check "coreutils tail -s 0.1" sh -c "printf 'x\\n' | $PREFIX/bin/tail -s 0.1 -n 1 >/dev/null"
run_check "coreutils sort -g" sh -c "printf '2\\n1.5\\n' | $PREFIX/bin/sort -g | tr '\\n' ' ' | grep -q '1.5 2 '"
run_check "coreutils date" "$PREFIX/bin/date" +%Y
run_check "coreutils stat" "$PREFIX/bin/stat" -c %s "$PREFIX/bin/bash"
run_check "coreutils kill -0" "$PREFIX/bin/kill" -0 $$
run_check "coreutils pwd" "$PREFIX/bin/pwd"
run_check "coreutils realpath" "$PREFIX/bin/realpath" "$PREFIX/bin/bash"
run_check "coreutils nproc" "$PREFIX/bin/nproc"
run_check "coreutils mktemp" sh -c "f=\$($PREFIX/bin/mktemp $PREFIX/tmp/devsmoke.XXXXXX) && [ -f \"\$f\" ] && rm -f \"\$f\""
run_check "apt --version" "$PREFIX/bin/apt" --version
run_check "dpkg --version" "$PREFIX/bin/dpkg" --version
run_check "pkg help" "$PREFIX/bin/pkg" help
run_check "second-stage lock" ls -l "$PREFIX/etc/termux/bootstrap/termux-bootstrap-second-stage.sh" "$PREFIX/etc/termux/bootstrap/termux-bootstrap-second-stage.sh.lock"
run_check "termux-exec preload libs" ls -l "$PREFIX/lib/libtermux-exec-ld-preload.so" "$PREFIX/lib/libtermux-exec.so" 2>/dev/null

section "RUNPATH / linker sanity"
if command -v readelf >/dev/null 2>&1; then
	run_check "bash RUNPATH" sh -c "readelf -d $PREFIX/bin/bash | grep -E 'RUNPATH|RPATH'"
	run_check "apt RUNPATH" sh -c "readelf -d $PREFIX/bin/apt | grep -E 'RUNPATH|RPATH'"
else
	say "readelf not installed; skipping RUNPATH print (expected $PREFIX/lib)"
fi
say "login LD_LIBRARY_PATH line:"
grep -n LD_LIBRARY_PATH "$PREFIX/bin/login" 2>/dev/null || true

section "APT repository update"
run_check "apt update" "$PREFIX/bin/apt" update
run_check "apt cache policy bash" "$PREFIX/bin/apt-cache" policy bash

section "Package install test (nano patch unzip busybox if available)"
for pkg in nano unzip patch busybox; do
	if "$PREFIX/bin/apt-cache" show "$pkg" >/dev/null 2>&1; then
		run_check "pkg install $pkg" "$PREFIX/bin/pkg" install -y "$pkg"
	else
		say "SKIP $pkg: not in configured APT repository"
	fi
done

section "Installed commands (if present)"
for cmd in nano unzip patch busybox; do
	if [ -x "$PREFIX/bin/$cmd" ]; then
		run_check "$cmd --help/version" "$PREFIX/bin/$cmd" --help
	else
		say "SKIP $cmd: not installed/present"
	fi
done

section "CA / TLS"
run_check "cert.pem" sh -c "ls -l $PREFIX/etc/tls/cert.pem && head -1 $PREFIX/etc/tls/cert.pem"
run_check "curl version" "$PREFIX/bin/curl" --version

echo
if [ $fail -eq 0 ]; then
	echo "=== DEVICE SMOKE RESULT: PASS ==="
else
	echo "=== DEVICE SMOKE RESULT: FAIL ($fail checks) ==="
fi
echo "Report saved to: $REPORT"
exit 0
