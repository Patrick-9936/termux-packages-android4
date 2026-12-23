#!/data/data/com.termux/files/usr/bin/sh
# Termux API17 bootstrap second stage.
# Runs package postinst scripts (notably termux-exec) after TermuxInstaller extracts
# the bootstrap manually. POSIX sh, robust: always exits 0 so the app never deletes
# a working prefix because of a harmless configuration hiccup.

PREFIX="/data/data/com.termux/files/usr"
export TERMUX_PREFIX="$PREFIX"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$PREFIX/bin:/system/bin:${PATH:-/system/bin}"
export ANDROID__BUILD_VERSION_SDK="${ANDROID__BUILD_VERSION_SDK:-17}"
export TERMUX_PACKAGE_ARCH="${TERMUX_PACKAGE_ARCH:-arm}"
umask 077

log() { echo "[*] termux-bootstrap-second-stage: $*"; }

LOCK="$PREFIX/etc/termux/bootstrap/termux-bootstrap-second-stage.sh.lock"
if [ -L "$LOCK" ] || [ -e "$LOCK" ]; then
	log "Already run (lock exists); skipping."
	exit 0
fi
ln -s "termux-bootstrap-second-stage.sh" "$LOCK" 2>/dev/null || true

# Make sure base package manager directories exist.
mkdir -p \
	"$PREFIX/etc/apt/apt.conf.d" \
	"$PREFIX/etc/apt/preferences.d" \
	"$PREFIX/etc/apt/sources.list.d" \
	"$PREFIX/etc/tls" \
	"$PREFIX/var/cache/apt/archives/partial" \
	"$PREFIX/var/lib/apt/lists/partial" \
	"$PREFIX/var/lib/dpkg/alternatives" \
	"$PREFIX/var/lib/dpkg/info" \
	"$PREFIX/var/lib/dpkg/triggers" \
	"$PREFIX/var/lib/dpkg/updates" \
	"$PREFIX/var/log/apt" \
	"$PREFIX/tmp" 2>/dev/null || true
chmod 700 "$PREFIX/tmp" 2>/dev/null || true

if [ ! -f "$PREFIX/var/lib/dpkg/status" ]; then
	: > "$PREFIX/var/lib/dpkg/status" 2>/dev/null || true
fi
if [ ! -f "$PREFIX/var/lib/dpkg/available" ]; then
	: > "$PREFIX/var/lib/dpkg/available" 2>/dev/null || true
fi

# Execute pending postinst configure scripts, like upstream Termux second stage.
for script in "$PREFIX"/var/lib/dpkg/info/*.postinst; do
	[ -f "$script" ] || continue
	pkg="${script##*/}"
	pkg="${pkg%.postinst}"
	log "Running '$pkg' postinst"
	chmod u+x "$script" 2>/dev/null || true
	(
		cd / 2>/dev/null || cd "$PREFIX" || exit 0
		export DPKG_MAINTSCRIPT_PACKAGE="$pkg"
		export DPKG_MAINTSCRIPT_PACKAGE_REFCOUNT="1"
		export DPKG_MAINTSCRIPT_ARCH="$TERMUX_PACKAGE_ARCH"
		export DPKG_MAINTSCRIPT_NAME="postinst"
		export DPKG_MAINTSCRIPT_DEBUG="0"
		export DPKG_RUNNING_VERSION="1.19.7"
		export DPKG_FORCE="security-mac,downgrade"
		export DPKG_ADMINDIR="$PREFIX/var/lib/dpkg"
		"$script" configure
	) || log "postinst '$pkg' returned nonzero (ignored)"
done

# Explicitly configure termux-exec primary LD_PRELOAD library even if its postinst
# was skipped or failed due to missing getprop/ANDROID__BUILD_VERSION_SDK.
if [ -x "$PREFIX/bin/termux-exec-ld-preload-lib" ]; then
	log "Configuring termux-exec primary preload library"
	"$PREFIX/bin/termux-exec-ld-preload-lib" setup -v || log "termux-exec setup returned nonzero (ignored)"
fi

# Let dpkg finish any half-configured state (all bootstrap entries are marked installed).
if [ -x "$PREFIX/bin/dpkg" ]; then
	log "Running dpkg --configure -a"
	"$PREFIX/bin/dpkg" --configure -a || log "dpkg --configure -a returned nonzero (ignored)"
fi

log "Second stage completed successfully."
exit 0
