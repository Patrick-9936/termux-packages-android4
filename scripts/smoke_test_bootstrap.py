#!/usr/bin/env python3
"""CI static/structural smoke test for API17 bootstrap, APT repo, and JNI .so."""
import argparse
import gzip
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elf_rpath import TARGET_RUNPATH, get_runpaths, has_target_runpath  # noqa: E402

PREFIX = '/data/data/com.termux/files/usr'
EXPECTED_REPO_URL = 'https://patrick-9936.github.io/termux-packages-android4/apt'


def check(cond, msg, errors):
    if cond:
        print('  OK   ' + msg)
        return True
    print('  FAIL ' + msg)
    errors.append(msg)
    return False


def parse_stanzas(text):
    out = []
    cur = {}
    key = None
    for line in text.splitlines():
        if not line.strip():
            if cur:
                out.append(cur)
                cur = {}
            key = None
            continue
        if line[0] in ' \t' and key:
            cur[key] += '\n' + line
        elif ':' in line:
            k, v = line.split(':', 1)
            key = k.strip()
            cur[key] = v.strip()
    if cur:
        out.append(cur)
    return out


def resolve_symlink(links, start, depth=0):
    """Resolve a path relative to prefix through SYMLINKS map + extracted files."""
    if depth > 40:
        return None
    if start in links:
        tgt = links[start]
        if tgt.startswith(PREFIX + '/'):
            nxt = tgt[len(PREFIX) + 1:]
        elif tgt.startswith('/'):
            return ('external', tgt)
        else:
            nxt = os.path.normpath(os.path.join(os.path.dirname(start), tgt))
        return resolve_symlink(links, nxt, depth + 1)
    return ('file', start)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--zip', required=True)
    ap.add_argument('--apt-repo', required=True, help='directory containing apt/ (dists + pool)')
    ap.add_argument('--api-exports', required=True)
    ap.add_argument('--so', default=None)
    ap.add_argument('--remote-base', default=EXPECTED_REPO_URL)
    ap.add_argument('--report', default='smoke-report.txt')
    args = ap.parse_args()

    lines = []
    errors = []

    def out(s=''):
        lines.append(s)
        print(s)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from elf_rpath import TARGET_RUNPATH

    out('=== Termux API17 bootstrap smoke test ===')
    tmp = tempfile.mkdtemp(prefix='smoke-bootstrap-')
    try:
        zpath = args.zip
        out('[*] zip: %s (%d bytes)' % (zpath, os.path.getsize(zpath)))
        with open(zpath, 'rb') as fh:
            zbytes = fh.read()
        sha = hashlib.sha256(zbytes).hexdigest()
        out('    sha256: ' + sha)
        z = zipfile.ZipFile(io.BytesIO(zbytes))
        names = z.namelist()
        check('SYMLINKS.txt' in names, 'SYMLINKS.txt at zip root', errors)
        check(not any(n.startswith('./') or n.startswith('/') for n in names), 'zip entries prefix-relative', errors)
        out('[*] zip entries: %d' % len(names))

        ss_rel = 'etc/termux/bootstrap/termux-bootstrap-second-stage.sh'
        zi = z.getinfo(ss_rel) if ss_rel in names else None
        check(zi is not None, 'second-stage script present in zip', errors)
        if zi is not None:
            mode = (zi.external_attr >> 16) & 0o7777
            check(mode == 0o700, 'second-stage zip mode is 0700 (got %o)' % mode, errors)
            ss = z.read(ss_rel).decode('utf-8', 'replace')
            check(ss.startswith('#!/data/data/com.termux/files/usr/bin/sh'), 'second-stage uses /usr/bin/sh shebang', errors)
            check('LD_LIBRARY_PATH' in ss, 'second-stage sets LD_LIBRARY_PATH', errors)
            check('termux-exec-ld-preload-lib' in ss, 'second-stage configures termux-exec', errors)
            check('*.postinst' in ss and 'configure' in ss, 'second-stage runs postinst configure', errors)
            check('exit 0' in ss, 'second-stage exits 0', errors)

        z.extractall(tmp)
        # SYMLINKS validation
        links = {}
        bad_lines = 0
        for line in open(os.path.join(tmp, 'SYMLINKS.txt'), errors='replace'):
            line = line.rstrip('\n')
            if not line:
                continue
            if '\u2190' not in line:
                bad_lines += 1
                continue
            tgt, lnk = line.split('\u2190', 1)
            rel = lnk[2:] if lnk.startswith('./') else lnk
            links[rel] = tgt
        check(bad_lines == 0, 'SYMLINKS.txt well formed (%d links)' % len(links), errors)
        broken = []
        external = []
        for rel in sorted(links):
            kind, val = resolve_symlink(links, rel)
            if kind == 'external':
                external.append((rel, val))
                continue
            if not os.path.exists(os.path.join(tmp, val)):
                broken.append((rel, links[rel], val))
        check(len(broken) == 0, 'all symlinks resolve inside bootstrap (broken: %d)' % len(broken), errors)
        for b in broken[:10]:
            out('    broken: %r' % (b,))
        if external:
            out('    external symlinks (informational): %d' % len(external))

        # login / pkg checks
        login_txt = open(os.path.join(tmp, 'bin/login'), errors='replace').read()
        check('export LD_LIBRARY_PATH="' + PREFIX + '/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' in login_txt,
              'bin/login exports LD_LIBRARY_PATH prefix/lib early', errors)
        check(login_txt.startswith('#!' + PREFIX + '/bin/'), 'bin/login has prefix shebang', errors)
        pkg_txt = open(os.path.join(tmp, 'bin/pkg'), errors='replace').read()
        check(pkg_txt.startswith('#!' + PREFIX + '/bin/sh'), 'bin/pkg has prefix shebang', errors)
        check('@TERMUX_PREFIX@' not in pkg_txt, 'bin/pkg has no unsubstituted prefix placeholder', errors)
        src_list = open(os.path.join(tmp, 'etc/apt/sources.list'), errors='replace').read()
        check(EXPECTED_REPO_URL in src_list and 'stable main' in src_list,
              'etc/apt/sources.list points to API17 repo', errors)
        cert_path = os.path.join(tmp, 'etc/tls/cert.pem')
        check(os.path.isfile(cert_path) and os.path.getsize(cert_path) > 100 and
              'BEGIN CERTIFICATE' in open(cert_path, errors='replace').read(4096),
              'etc/tls/cert.pem contains CA certificates', errors)
        for d in ['var/lib/apt/lists/partial', 'var/cache/apt/archives/partial', 'var/lib/dpkg/info', 'tmp']:
            check(os.path.isdir(os.path.join(tmp, d)), 'directory present: ' + d, errors)
        ca_checks = [
            ('curl/libcurl CA bundle', [PREFIX + '/etc/tls/cert.pem'], ['bin/curl', 'lib/libcurl.so']),
            ('openssl CA dir', [PREFIX + '/etc/tls'], ['bin/openssl', 'lib/libssl.so.1.1', 'lib/libcrypto.so.1.1']),
        ]
        for label, needles, files in ca_checks:
            found_needle = None
            found_file = None
            for relf in files:
                p = os.path.join(tmp, relf)
                if not os.path.isfile(p):
                    continue
                data = open(p, 'rb').read()
                for needle in needles:
                    if needle.encode() in data:
                        found_needle = needle
                        found_file = relf
                        break
                if found_needle:
                    break
            check(found_needle is not None, '%s baked in %s (%s)' % (label, found_file or 'none', found_needle or 'missing'), errors)

        # dpkg status validation
        status_txt = open(os.path.join(tmp, 'var/lib/dpkg/status'), errors='replace').read()
        stanzas = parse_stanzas(status_txt)
        pkgs = set()
        bad_st = 0
        for st in stanzas:
            if not st.get('Package') or st.get('Status') != 'install ok installed':
                bad_st += 1
            else:
                pkgs.add(st['Package'])
                if not os.path.isfile(os.path.join(tmp, 'var/lib/dpkg/info', st['Package'] + '.list')):
                    bad_st += 1
        check(bad_st == 0 and len(pkgs) > 0, 'dpkg status valid (%d packages)' % len(pkgs), errors)

        # Shell syntax checks using host dash/bash where available
        dash = shutil.which('dash') or shutil.which('sh')
        bash = shutil.which('bash')
        syntax_ok = 0
        syntax_bad = []
        for dp, dn, fn in os.walk(tmp):
            for n in fn:
                p = os.path.join(dp, n)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                try:
                    with open(p, 'rb') as fh:
                        head = fh.read(256)
                except OSError:
                    continue
                if not head.startswith(b'#!'):
                    continue
                first = head.split(b'\n', 1)[0].decode('utf-8', 'replace')
                interp = os.path.basename(first.split()[0]) if first else ''
                shell = None
                if interp in ('sh', 'dash') and dash:
                    shell = dash
                elif interp == 'bash' and bash:
                    shell = bash
                if not shell:
                    continue
                if shell == dash and b'bash' in head:
                    continue
                r = subprocess.run([shell, '-n', p], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if r.returncode == 0:
                    syntax_ok += 1
                else:
                    syntax_bad.append((os.path.relpath(p, tmp), r.stderr.decode('utf-8', 'replace')[:200]))
        check(len(syntax_bad) == 0, 'shell scripts syntax check via dash/bash -n (ok=%d, bad=%d)' % (syntax_ok, len(syntax_bad)), errors)
        for rel, err in syntax_bad[:10]:
            out('    syntax fail %s: %s' % (rel, err.strip().splitlines()[0] if err.strip() else err))

        # IN-DEPTH ELF RUNPATH check in extracted bootstrap
        elfs = []
        missing_rp = []
        for dp, dn, fn in os.walk(tmp):
            for n in fn:
                p = os.path.join(dp, n)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                with open(p, 'rb') as fh:
                    data = fh.read()
                if data[:4] == b'\x7fELF':
                    elfs.append(os.path.relpath(p, tmp))
                    if not has_target_runpath(data):
                        missing_rp.append((os.path.relpath(p, tmp), get_runpaths(data)))
        check(len(missing_rp) == 0 and len(elfs) > 0,
              'all %d bootstrap ELFs have RUNPATH/ RPATH %s' % (len(elfs), TARGET_RUNPATH), errors)
        for rel, rps in missing_rp[:10]:
            out('    missing RUNPATH: %s %r' % (rel, rps))

        # Coreutils API17 regression guard: gnulib cross-configuration on
        # Android <21 can emit a local `strtod` trampoline (bionic maps strtold
        # to the strtod symbol) that recurses into rpl_strtod and overflows the
        # stack in sleep/timeout/tail -s/seq. The rebuilt binary must not define
        # a local `strtod`/`strtold` symbol; gnulib's rpl_strtod (if present)
        # must resolve to libc strtod as UND.
        coreutils_path = os.path.join(tmp, 'bin/coreutils')
        if os.path.isfile(coreutils_path):
            rs = subprocess.run(['readelf', '-sW', coreutils_path], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
            defined_bad = []
            strtod_und = False
            rpl_defined = False
            for line in rs.stdout.splitlines():
                parts = line.split()
                if len(parts) < 8 or ':' not in parts[0]:
                    continue
                # Num: Value Size Type Bind Vis Ndx Name
                name = parts[7].split('@')[0]
                if name not in ('strtod', 'strtold', 'rpl_strtod', 'rpl_strtold'):
                    continue
                typ = parts[3]
                bind = parts[4]
                ndx = parts[6]
                if ndx == 'UND':
                    if name == 'strtod' and bind == 'GLOBAL':
                        strtod_und = True
                elif typ == 'FUNC' and bind in ('GLOBAL', 'WEAK', 'LOCAL'):
                    if name in ('strtod', 'strtold'):
                        defined_bad.append('%s@%s' % (name, parts[1]))
                    if name.startswith('rpl_strtod'):
                        rpl_defined = True
            check(not defined_bad,
                  'bin/coreutils defines no local strtod/strtold wrappers (%s)' % (defined_bad or 'ok'), errors)
            if rpl_defined:
                check(strtod_und, 'bin/coreutils rpl_strtod resolves libc strtod (UND), no recursion', errors)
            else:
                check(strtod_und, 'bin/coreutils imports libc strtod (UND)', errors)
            sl_links = links
            check(sl_links.get('bin/sleep') == 'coreutils' and sl_links.get('bin/timeout') == 'coreutils',
                  'bin/sleep and bin/timeout are coreutils symlinks', errors)
        else:
            check(False, 'bin/coreutils present for strtod symbol check', errors)

        # audit_bootstrap.py must pass
        audit_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'audit_bootstrap.py')
        audit_report = args.report + '.audit'
        r = subprocess.run([sys.executable, audit_py, zpath, '--api-exports', args.api_exports,
                            '--report', audit_report, '--quiet'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        check(r.returncode == 0, 'audit_bootstrap.py PASS', errors)

        # JNI .so check
        if args.so:
            so = open(args.so, 'rb').read()
            check(so[:4] == b'\x7fELF' and so[4] == 1 and so[18:20] == b'\x28\x00',
                  'libtermux-bootstrap.so is ELF32 ARM', errors)
            check(b'Java_com_termux_app_TermuxInstaller_getZip' in so,
                  'libtermux-bootstrap.so exports JNI getZip symbol', errors)
            check(zbytes in so, 'libtermux-bootstrap.so embeds exact bootstrap zip bytes', errors)
            out('    libtermux-bootstrap.so: %d bytes, sha256 %s' % (len(so), hashlib.sha256(so).hexdigest()))

        # APT repo checks
        repo_root = args.apt_repo
        dists = os.path.join(repo_root, 'dists', 'stable')
        release_path = os.path.join(dists, 'Release')
        check(os.path.isfile(release_path), 'APT Release present', errors)
        rel_lines = open(release_path, errors='replace').read().splitlines()
        rel_sha = {}
        in_sha = False
        for line in rel_lines:
            if line.startswith('SHA256:'):
                in_sha = True
                continue
            if in_sha:
                if line.startswith(' ') and len(line.split()) == 3:
                    h, size, path = line.split()
                    rel_sha[path] = (h, int(size))
                else:
                    in_sha = False
        check(len(rel_sha) >= 4, 'Release has SHA256 entries (%d)' % len(rel_sha), errors)
        for rp, (h, size) in sorted(rel_sha.items()):
            fp = os.path.join(dists, rp)
            if not os.path.isfile(fp):
                errors.append('Release path missing on disk: ' + rp)
                continue
            blob = open(fp, 'rb').read()
            if hashlib.sha256(blob).hexdigest() != h or len(blob) != size:
                errors.append('Release hash/size mismatch: ' + rp)
        check(all(not e.startswith('Release ') for e in errors), 'Release SHA256/size entries match files', errors)

        pool_pkgs = {}
        arm_pkgs = set()
        all_pkgs = set()
        for arch in ('arm', 'all'):
            pf = os.path.join(dists, 'main', 'binary-' + arch, 'Packages.gz')
            if not os.path.isfile(pf):
                if arch == 'all':
                    continue
                check(False, 'Packages.gz present for ' + arch, errors)
                continue
            stanzas_p = parse_stanzas(gzip.open(pf, 'rt', errors='replace').read())
            out('[*] Packages[%s]: %d stanzas' % (arch, len(stanzas_p)))
            for st in stanzas_p:
                for k in ('Package', 'Version', 'Architecture', 'Filename', 'Size', 'SHA256'):
                    if k not in st:
                        errors.append('Packages[%s] stanza missing %s: %r' % (arch, k, st.get('Package')))
                fn = st.get('Filename', '')
                dp = os.path.join(repo_root, fn)
                if not os.path.isfile(dp):
                    errors.append('pool file missing: ' + fn)
                    continue
                blob = open(dp, 'rb').read()
                if len(blob) != int(st.get('Size', '-1')) or hashlib.sha256(blob).hexdigest() != st.get('SHA256'):
                    errors.append('pool size/sha mismatch: ' + fn)
                if not has_target_runpath(blob) and blob[:4] != b'\x7fELF':
                    # check inside deb via helper below (validation done with fix_deb_rpath --check)
                    pass
                pool_pkgs[st['Package']] = fn
                (arm_pkgs if arch == 'arm' else all_pkgs).add(st['Package'])
        check(len(pool_pkgs) >= len(pkgs), 'APT repo has at least all bootstrap packages (%d pool, %d bootstrap)' % (
            len(pool_pkgs), len(pkgs)), errors)
        missing_in_repo = sorted(pkgs - set(pool_pkgs))
        check(not missing_in_repo, 'every bootstrap package is in APT repo (missing: %s)' % (missing_in_repo or 'none'), errors)

        # Verify deb structure and RUNPATH inside every pool deb
        dpkg_deb = shutil.which('dpkg-deb')
        if dpkg_deb:
            bad_debs = []
            for fn in sorted(set(pool_pkgs.values())):
                dp = os.path.join(repo_root, fn)
                r = subprocess.run([dpkg_deb, '--info', dp], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                if r.returncode != 0:
                    bad_debs.append((fn, r.stderr.decode()[:120]))
                    continue
                r = subprocess.run([dpkg_deb, '--contents', dp], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                if r.returncode != 0:
                    bad_debs.append((fn, r.stderr.decode()[:120]))
            check(not bad_debs, 'dpkg-deb validates all %d pool .debs' % len(set(pool_pkgs.values())), errors)
            for b in bad_debs[:5]:
                out('    bad deb: %r' % (b,))
        else:
            out('  WARN dpkg-deb not installed; skipping dpkg-deb validation')

        # fix_deb_rpath expects a directory containing *.deb; our pool is nested, so validate all pool debs directly
        deb_dirs = set()
        for relfn in pool_pkgs.values():
            deb_dirs.add(os.path.dirname(os.path.join(repo_root, relfn)))
        rr = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                          'fix_deb_rpath.py'), '--check'] + sorted(deb_dirs),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        all_ok = (rr.returncode == 0)
        if not all_ok:
            out(rr.stdout[-2000:])
        check(all_ok, 'all pool .deb ELFs have RUNPATH/ RPATH %s' % TARGET_RUNPATH, errors)

        # Remote repo reachability (informational content is verified after gh-pages publish)
        if args.remote_base:
            curl = shutil.which('curl')
            if curl:
                for path in ['dists/stable/Release', 'dists/stable/main/binary-arm/Packages.gz']:
                    url = args.remote_base.rstrip('/') + '/' + path
                    r = subprocess.run([curl, '-fsIL', '--max-time', '30', url], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
                    check(r.returncode == 0, 'remote URL reachable: ' + url, errors)

        out('')
        if errors:
            out('=== SMOKE RESULT: FAIL (%d errors) ===' % len(errors))
            for e in errors[:50]:
                out('  ERROR: ' + e)
        else:
            out('=== SMOKE RESULT: PASS ===')
        with open(args.report, 'w') as fh:
            fh.write('\n'.join(lines) + '\n')
        return 1 if errors else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
