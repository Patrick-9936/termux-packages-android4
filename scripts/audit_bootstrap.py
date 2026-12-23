#!/usr/bin/env python3
"""Static compatibility audit of a Termux bootstrap tree for Android 4.2.2 (API 17), armv7.

Usage:
  audit_bootstrap.py <prefix-dir|bootstrap.zip> [--api-exports DIR] [--report FILE] [--allow-missing-symbols LIST]

Checks:
  * every ELF is 32-bit ARM, interpreter /system/bin/linker
  * .note.android.ident API level (if present)
  * DT_NEEDED libraries are either API-17 system libs or shipped in <prefix>/lib
  * strong (GLOBAL) undefined dynamic symbols resolve against API-17 system libs
    or libraries shipped in <prefix>/lib (weak undefined symbols are reported only)
  * SYMLINKS.txt entries are well formed (target<-path) and their targets/links look sane
  * bin/sh, bin/bash, bin/dash, bin/coreutils, bin/apt, bin/dpkg exist (warnings)

Exit code 0 when no fatal issues, 1 otherwise.
"""
import argparse
import collections
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

TARGET_RUNPATH = '/data/data/com.termux/files/usr/lib'
SYSTEM_LIBS = ['libc.so', 'libm.so', 'libdl.so', 'liblog.so', 'libandroid.so', 'libz.so']
# Also present in /system/lib on API 17 but not needed by us; accept as resolved system libs.
OPTIONAL_SYSTEM_LIBS = ['libstdc++.so', 'libGLESv1_CM.so', 'libGLESv2.so', 'libEGL.so', 'libOpenSLES.so', 'libjnigraphics.so', 'libandroid.so', 'liblog.so', 'libcutils.so', 'libutils.so', 'libbinder.so', 'libui.so', 'libgui.so', 'libmedia.so', 'libstagefright.so', 'libcamera_client.so', 'libsqlite.so', 'libsonivox.so', 'libexpat.so', 'libz.so', 'libcrypto.so', 'libssl.so', 'libstlport.so', 'libdvm.so', 'libnativehelper.so']

SYM_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_.$]*$')


def read_export_list(path):
    syms = set()
    with open(path, errors='replace') as fh:
        for line in fh:
            s = line.strip()
            if not s or s.startswith('Type'):
                continue
            if SYM_RE.match(s):
                syms.add(s)
    return syms


def load_api_exports(api_dir):
    exports = {}
    for lib in SYSTEM_LIBS:
        p = os.path.join(api_dir, lib + '.txt')
        if os.path.exists(p):
            exports[lib] = read_export_list(p)
    return exports


def elf_dynsyms(path):
    """Return (defined_global, undef_strong, undef_weak) sets."""
    defs, strong, weak = set(), set(), set()
    try:
        out = subprocess.run(['readelf', '--dyn-syms', '-W', path], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return defs, strong, weak
    for line in out.splitlines():
        m = re.match(r'\s*\d+:\s+([0-9a-fA-F]+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*(.*)$', line)
        if not m:
            continue
        value, size, typ, bind, vis, ndx, name = m.groups()
        name = name.strip().split('@')[0]
        if not name or not SYM_RE.match(name):
            continue
        if ndx == 'UND':
            if bind == 'WEAK':
                weak.add(name)
            elif bind == 'GLOBAL':
                strong.add(name)
        else:
            if bind in ('GLOBAL', 'WEAK', 'UNIQUE'):
                defs.add(name)
    return defs, strong, weak


def elf_info(path):
    info = {'needed': [], 'interp': None, 'runpath': None, 'runpaths': [], 'flags': [], 'api': None, 'machine': None, 'class': None, 'type': None, 'has_sysv_hash': False, 'has_gnu_hash': False}
    try:
        out = subprocess.run(['readelf', '-h', path], capture_output=True, text=True, timeout=30).stdout
        for line in out.splitlines():
            if 'Class:' in line:
                info['class'] = line.split(':', 1)[1].strip()
            elif 'Machine:' in line:
                info['machine'] = line.split(':', 1)[1].strip()
            elif 'Type:' in line:
                info['type'] = line.split(':', 1)[1].strip()
        out = subprocess.run(['readelf', '-d', '-W', path], capture_output=True, text=True, timeout=30).stdout
        if '(HASH)' in out:
            info['has_sysv_hash'] = True
        if '(GNU_HASH)' in out:
            info['has_gnu_hash'] = True
        for line in out.splitlines():
            m = re.search(r'\(NEEDED\)\s+Shared library: \[([^\]]+)\]', line)
            if m:
                info['needed'].append(m.group(1))
            if '(RUNPATH)' in line or '(RPATH)' in line:
                info['runpath'] = line.strip()
                m2 = re.search(r'\[([^\]]*)\]', line)
                if m2:
                    info['runpaths'].append(m2.group(1))
        out = subprocess.run(['readelf', '-l', '-W', path], capture_output=True, text=True, timeout=30).stdout
        for line in out.splitlines():
            if 'Requesting program interpreter:' in line:
                info['interp'] = line.split(':', 1)[1].strip().rstrip(']')
        out = subprocess.run(['readelf', '-d', '-W', path], capture_output=True, text=True, timeout=30).stdout
        for tag in ('TEXTREL', 'FLAGS', 'FLAGS_1', 'ANDROID_REL', 'ANDROID_RELA', 'RELR'):
            if '(' + tag + ')' in out:
                info['flags'].append(tag)
        with open(path, 'rb') as fh:
            data = fh.read()
        k = data.find(b'\x08\x00\x00\x00\x84\x00\x00\x00\x01\x00\x00\x00Android\x00')
        if k >= 0 and len(data) >= k + 28:
            info['api'] = int.from_bytes(data[k + 20:k + 24], 'little')
    except Exception as e:
        info['error'] = str(e)
    return info


def is_elf(path):
    try:
        with open(path, 'rb') as fh:
            return fh.read(4) == b'\x7fELF'
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('target')
    ap.add_argument('--api-exports', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'api-exports', '17'))
    ap.add_argument('--report', default='audit-report.txt')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    tmp = None
    zip_modes = {}
    zip_namelist = []
    root = args.target
    if os.path.isfile(args.target) and zipfile.is_zipfile(args.target):
        tmp = tempfile.mkdtemp(prefix='bootstrap-audit-')
        with zipfile.ZipFile(args.target) as z:
            zip_namelist = z.namelist()
            for zi in z.infolist():
                zip_modes[zi.filename] = (zi.external_attr >> 16) & 0o7777
            z.extractall(tmp)
        root = tmp
    if not os.path.isdir(root):
        print('ERROR: target is not a directory or zip:', args.target, file=sys.stderr)
        return 2

    api_exports = load_api_exports(args.api_exports)
    if len(api_exports) < 4:
        print('ERROR: API export lists missing in', args.api_exports, file=sys.stderr)
        return 2
    sys_exports = set()
    for s in api_exports.values():
        sys_exports |= s
    sys_libs = set(SYSTEM_LIBS) | set(OPTIONAL_SYSTEM_LIBS)

    # collect files
    elfs = []
    libs_shipped = set()
    exports_shipped = set()
    files = []
    for dp, dn, fn in os.walk(root):
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                continue
            files.append(p)
            if is_elf(p):
                elfs.append(p)
    libdir = os.path.join(root, 'lib')
    if os.path.isdir(libdir):
        for dp, dn, fn in os.walk(libdir):
            for n in fn:
                if '.so' in n and not os.path.islink(os.path.join(dp, n)):
                    libs_shipped.add(n)
    # TermuxInstaller recreates symlinks from SYMLINKS.txt after extraction; count
    # those lib names as shipped too (e.g. libreadline.so.8 -> libreadline.so.8.0).
    symlinks_file = os.path.join(root, 'SYMLINKS.txt')
    if os.path.exists(symlinks_file):
        for line in open(symlinks_file, errors='replace'):
            if '\u2190' not in line:
                continue
            target, linkpath = line.rstrip('\n').split('\u2190', 1)
            rel = linkpath[2:] if linkpath.startswith('./') else linkpath
            if rel.startswith('lib/') and '.so' in os.path.basename(rel):
                libs_shipped.add(os.path.basename(rel))
    # Include dynamic symbols exported by executables (e.g. bin/bash exports symbols
    # used by its loadable builtins in lib/bash/*.so).
    for p in elfs:
        defs, _, _ = elf_dynsyms(p)
        exports_shipped |= defs
    provided = sys_exports | exports_shipped

    report = []
    fatal = []
    warnings = []
    info_list = []
    unresolved = collections.defaultdict(lambda: collections.defaultdict(list))
    weak_unresolved = collections.defaultdict(lambda: collections.defaultdict(list))

    def w(line=''):
        report.append(line)

    w('=== Termux bootstrap API 17 (Android 4.2.2, armv7) static audit ===')
    w('root: ' + root)
    w('ELF files: %d   total files: %d   shipped shared libs: %d' % (len(elfs), len(files), len(libs_shipped)))
    w('')

    apis = collections.Counter()
    bad_elf = []
    runpath_ok = 0
    for p in sorted(elfs):
        rel = os.path.relpath(p, root)
        inf = elf_info(p)
        info_list.append((rel, inf))
        if inf['class'] != 'ELF32' or 'ARM' not in (inf['machine'] or ''):
            bad_elf.append((rel, inf['class'], inf['machine']))
        if inf['api'] is not None:
            apis[inf['api']] += 1
        elif inf['type'] and 'DYN' in inf['type']:
            pass
        if inf['interp'] and inf['interp'] != '/system/bin/linker':
            warnings.append('%s: unexpected PT_INTERP %s' % (rel, inf['interp']))
        for need in inf['needed']:
            if need in sys_libs:
                continue
            if need in libs_shipped:
                continue
            fatal.append('%s: DT_NEEDED %s not shipped in lib/ and not an API17 system lib' % (rel, need))
        defs, strong, weak = elf_dynsyms(p)
        for s in strong:
            if s not in provided:
                unresolved[s][rel].append(p)
        for s in weak:
            if s not in provided:
                weak_unresolved[s][rel].append(p)
        if any(TARGET_RUNPATH in v.split(':') for v in inf.get('runpaths', [])):
            runpath_ok += 1
        else:
            fatal.append('%s: missing DT_RUNPATH/DT_RPATH %s (has: %s)' % (rel, TARGET_RUNPATH, inf.get('runpaths')))
        if not inf.get('has_sysv_hash'):
            fatal.append('%s: missing DT_HASH (SysV hash required by API17 linker)' % rel)

    for rel, cls, mach in bad_elf:
        fatal.append('%s: not 32-bit ARM ELF (%s, %s)' % (rel, cls, mach))

    w('--- .note.android.ident API levels ---')
    if apis:
        for api, cnt in sorted(apis.items()):
            w('  API %d: %d ELF file(s)' % (api, cnt))
    else:
        w('  (no .note.android.ident notes found)')
    w('')

    w('--- ELF RUNPATH ---')
    w('  ELF files with DT_RUNPATH/DT_RPATH containing %s: %d / %d' % (TARGET_RUNPATH, runpath_ok, len(elfs)))
    w('')

    w('--- undefined strong (GLOBAL) symbols not resolvable on API 17 ---')
    if not unresolved:
        w('  NONE - all strong undefined symbols resolve against API-17 system libs or shipped libs.')
    else:
        for s in sorted(unresolved):
            users = sorted(unresolved[s].keys())
            w('  %s  <- %s%s' % (s, ', '.join(users[:6]), ' (+%d more)' % (len(users) - 6) if len(users) > 6 else ''))
            fatal.append('unresolved symbol %s used by %s' % (s, ', '.join(users[:3])))
    w('')

    w('--- undefined weak symbols not resolvable on API 17 (informational) ---')
    if not weak_unresolved:
        w('  NONE')
    else:
        for s in sorted(weak_unresolved):
            users = sorted(weak_unresolved[s].keys())
            w('  %s  <- %s%s' % (s, ', '.join(users[:6]), ' (+%d more)' % (len(users) - 6) if len(users) > 6 else ''))
    w('')

    # SYMLINKS.txt validation
    symlinks_file = os.path.join(root, 'SYMLINKS.txt')
    w('--- SYMLINKS.txt ---')
    symlink_count = 0
    if not os.path.exists(symlinks_file):
        fatal.append('SYMLINKS.txt missing')
        w('  MISSING')
    else:
        bad = 0
        for i, line in enumerate(open(symlinks_file, errors='replace').read().splitlines(), 1):
            if not line.strip():
                continue
            if '\u2190' not in line:
                bad += 1
                if bad <= 5:
                    w('  malformed line %d: %r' % (i, line[:80]))
                continue
            target, linkpath = line.split('\u2190', 1)
            symlink_count += 1
            if not linkpath.startswith('./bin/') and not linkpath.startswith('./lib/') and not linkpath.startswith('./etc/'):
                pass
            if linkpath.startswith('/') or '..' in linkpath.split('/'):
                bad += 1
                if bad <= 5:
                    w('  suspicious symlink path: %r' % line[:100])
        w('  entries: %d, malformed: %d' % (symlink_count, bad))
        if bad:
            fatal.append('SYMLINKS.txt has %d malformed entries' % bad)
    w('')

    w('--- required bootstrap executables ---')
    for req in ['bin/bash', 'bin/sh', 'bin/dash', 'bin/coreutils', 'bin/apt', 'bin/dpkg', 'bin/login', 'bin/pkg', 'bin/env', 'bin/sed', 'bin/tar', 'bin/gzip', 'lib/libandroid-support.so']:
        p = os.path.join(root, req)
        present = os.path.lexists(p)
        w('  %-28s %s' % (req, 'present' if present else 'MISSING (via SYMLINKS.txt or file)'))
        if not present:
            # maybe it's recreated from SYMLINKS.txt by TermuxInstaller
            found = False
            if os.path.exists(symlinks_file):
                for line in open(symlinks_file, errors='replace'):
                    if line.strip().endswith('\u2190./' + req):
                        found = True
                        break
            if not found and req in ('bin/bash', 'bin/sh', 'bin/apt', 'bin/dpkg', 'bin/coreutils', 'lib/libandroid-support.so'):
                fatal.append('required path missing: ' + req)

    # Second-stage script, login env, apt bits, crypto certs.
    second_stage_rel = 'etc/termux/bootstrap/termux-bootstrap-second-stage.sh'
    second_stage = os.path.join(root, second_stage_rel)
    if not os.path.isfile(second_stage):
        fatal.append('missing second-stage script: ' + second_stage_rel)
        w('  second-stage script          MISSING')
    else:
        ss = open(second_stage, errors='replace').read()
        if 'LD_LIBRARY_PATH' not in ss:
            fatal.append('second-stage script does not set LD_LIBRARY_PATH')
        if 'postinst' not in ss:
            fatal.append('second-stage script does not run postinst scripts')
        if 'termux-exec-ld-preload-lib' not in ss:
            fatal.append('second-stage script does not configure termux-exec')
        if 'exit 0' not in ss:
            fatal.append('second-stage script does not end with exit 0')
        if zip_modes:
            mode = zip_modes.get(second_stage_rel)
            if mode != 0o700:
                fatal.append('second-stage zip mode is %o, expected 700' % (mode if mode is not None else 0))
        w('  second-stage script          present')

    login_path = os.path.join(root, 'bin/login')
    if not os.path.isfile(login_path):
        fatal.append('bin/login missing')
    else:
        login_txt = open(login_path, errors='replace').read()
        if 'LD_LIBRARY_PATH' not in login_txt or TARGET_RUNPATH.replace('/lib', '/lib') not in login_txt:
            fatal.append('bin/login does not export LD_LIBRARY_PATH to %s' % TARGET_RUNPATH)
        if not login_txt.startswith('#!%s/bin/' % '/data/data/com.termux/files/usr'):
            fatal.append('bin/login has unexpected shebang')
        w('  bin/login LD_LIBRARY_PATH   ' + ('ok' if 'LD_LIBRARY_PATH' in login_txt else 'MISSING'))

    dash_path = os.path.join(root, 'bin/dash')
    if os.path.isfile(dash_path):
        _defs, _strong, _weak = elf_dynsyms(dash_path)
        dinf = elf_info(dash_path)
        non_sys = [x for x in dinf['needed'] if x not in set(SYSTEM_LIBS)]
        w('  bin/dash NEEDED             %s (non-system: %s)' % (', '.join(dinf['needed']), ', '.join(non_sys) or 'none'))

    cert_path = os.path.join(root, 'etc/tls/cert.pem')
    if not os.path.isfile(cert_path) or os.path.getsize(cert_path) < 100:
        fatal.append('etc/tls/cert.pem missing or empty')
        w('  etc/tls/cert.pem            MISSING')
    else:
        cert_txt = open(cert_path, errors='replace').read()
        if 'BEGIN CERTIFICATE' not in cert_txt:
            fatal.append('etc/tls/cert.pem has no PEM certificates')
        w('  etc/tls/cert.pem            present (%d bytes)' % os.path.getsize(cert_path))

    for cert_link in ['etc/ssl/certs', 'etc/ssl/cert.pem']:
        if not os.path.lexists(os.path.join(root, cert_link)):
            warnings.append(cert_link + ' not present (CA bundle is etc/tls/cert.pem)')

    sources_path = os.path.join(root, 'etc/apt/sources.list')
    if not os.path.isfile(sources_path):
        fatal.append('etc/apt/sources.list missing')
    else:
        src_txt = open(sources_path, errors='replace').read()
        if 'https://patrick-9936.github.io/termux-packages-android4/apt' not in src_txt:
            fatal.append('etc/apt/sources.list does not point to API17 gh-pages repo')
        w('  etc/apt/sources.list        ' + ('ok' if 'stable main' in src_txt else 'unexpected'))

    for d in ['var/lib/apt/lists/partial', 'var/cache/apt/archives/partial', 'var/lib/dpkg/info', 'tmp']:
        if not os.path.isdir(os.path.join(root, d)):
            fatal.append('missing required directory: ' + d)
    w('  apt/dpkg dirs               ' + ('ok' if os.path.isdir(os.path.join(root, 'var/lib/apt/lists/partial')) else 'MISSING'))

    pkg_path = os.path.join(root, 'bin/pkg')
    if os.path.isfile(pkg_path):
        pkg_txt = open(pkg_path, errors='replace').read()
        if not pkg_txt.startswith('#!/data/data/com.termux/files/usr/bin/sh'):
            fatal.append('bin/pkg has unexpected shebang')
        if '@TERMUX_PREFIX@' in pkg_txt:
            fatal.append('bin/pkg contains unsubstituted @TERMUX_PREFIX@')
        w('  bin/pkg                     present')

    for label, needles, binaries in [
            ('curl/libcurl', ['/data/data/com.termux/files/usr/etc/tls/cert.pem'], ['bin/curl', 'lib/libcurl.so']),
            ('openssl', ['/data/data/com.termux/files/usr/etc/tls'], ['bin/openssl', 'lib/libcrypto.so.1.1', 'lib/libssl.so.1.1'])]:
        found = False
        for binary in binaries:
            bp = os.path.join(root, binary)
            if os.path.isfile(bp):
                data = open(bp, 'rb').read()
                if any(n.encode() in data for n in needles):
                    found = True
                    w('  %-27s CA path baked in (%s)' % (label, binary))
                    break
        if not found:
            warnings.append('%s binaries do not contain expected CA path strings %s' % (label, needles))
            w('  %-27s path-string MISSING' % label)

    w('')

    w('--- warnings (%d) ---' % len(warnings))
    for x in warnings[:60]:
        w('  ' + x)
    if len(warnings) > 60:
        w('  ... (+%d more)' % (len(warnings) - 60))
    w('')
    w('=== RESULT: %s ===' % ('FAIL' if fatal else 'PASS'))
    if fatal:
        for x in fatal[:80]:
            w('FATAL: ' + x)
        if len(fatal) > 80:
            w('... (+%d more fatal issues)' % (len(fatal) - 80))

    text = '\n'.join(report) + '\n'
    with open(args.report, 'w') as fh:
        fh.write(text)
    if not args.quiet:
        print(text)
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if fatal else 0


if __name__ == '__main__':
    sys.exit(main())
