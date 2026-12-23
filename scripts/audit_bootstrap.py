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
    info = {'needed': [], 'interp': None, 'runpath': None, 'flags': [], 'api': None, 'machine': None, 'class': None, 'type': None}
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
        for line in out.splitlines():
            m = re.search(r'\(NEEDED\)\s+Shared library: \[([^\]]+)\]', line)
            if m:
                info['needed'].append(m.group(1))
            if '(RUNPATH)' in line or '(RPATH)' in line:
                info['runpath'] = line.strip()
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
    root = args.target
    if os.path.isfile(args.target) and zipfile.is_zipfile(args.target):
        tmp = tempfile.mkdtemp(prefix='bootstrap-audit-')
        with zipfile.ZipFile(args.target) as z:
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
        if inf['runpath']:
            warnings.append('%s: has %s' % (rel, inf['runpath']))

    for rel, cls, mach in bad_elf:
        fatal.append('%s: not 32-bit ARM ELF (%s, %s)' % (rel, cls, mach))

    w('--- .note.android.ident API levels ---')
    if apis:
        for api, cnt in sorted(apis.items()):
            w('  API %d: %d ELF file(s)' % (api, cnt))
    else:
        w('  (no .note.android.ident notes found)')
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
