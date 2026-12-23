#!/usr/bin/env python3
"""Assemble an armv7 API17 Termux bootstrap zip from locally built .debs.

Layout matches Termux 0.118.3 TermuxInstaller expectations:
  * entries are relative to $PREFIX (no leading ./)
  * SYMLINKS.txt at zip root with lines: <target>\u2190.<linkpath>
  * var/lib/dpkg/{status,info/*} registered for apt/dpkg
"""
import argparse
import gzip
import hashlib
import io
import os
import re
import shutil
import sys
import tarfile
import tempfile
import zipfile
import stat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_apt_repo import parse_ar, parse_control_from_deb  # noqa: E402
from prune_debs import vercmp  # noqa: E402
from elf_rpath import TARGET_RUNPATH, has_target_runpath  # noqa: E402

PREFIX_REL = 'data/data/com.termux/files/usr'


def read_control_members(path):
    """Return dict of control tar member basename -> bytes."""
    members = dict(parse_ar(path))
    out = {}
    for name in ('control.tar.gz', 'control.tar.xz', 'control.tar'):
        if name in members:
            raw = members[name]
            mode = 'r:gz' if name.endswith('.gz') else ('r:xz' if name.endswith('.xz') else 'r:')
            with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tf:
                for m in tf.getmembers():
                    if m.isfile():
                        out[os.path.basename(m.name)] = tf.extractfile(m).read()
            break
    return out


def data_member(path):
    """Extract (name, bytes) of data.tar.* from a .deb."""
    members = dict(parse_ar(path))
    for name in ('data.tar.xz', 'data.tar.gz', 'data.tar.bz2', 'data.tar'):
        if name in members:
            return name, members[name]
    raise RuntimeError('no data.tar in ' + path)


def dep_names(fields):
    names = []
    for key in ('Depends', 'Pre-Depends'):
        val = fields.get(key, '')
        if not val:
            continue
        for part in val.split(','):
            part = part.strip()
            if not part:
                continue
            alt = part.split('|')[0].strip()
            m = re.match(r'([A-Za-z0-9+_.\-]+)', alt)
            if m:
                names.append(m.group(1))
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--deb-dir', required=True)
    ap.add_argument('--out-zip', required=True)
    ap.add_argument('--roots', default='apt,bash,dash,termux-tools,ca-certificates,busybox,nano,patch,unzip')
    default_second_stage = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bootstrap-second-stage.sh')
    ap.add_argument('--second-stage-script', default=default_second_stage)
    ap.add_argument('--no-second-stage', action='store_true')
    args = ap.parse_args()

    debs = {}
    info = {}
    for fn in sorted(os.listdir(args.deb_dir)):
        if not fn.endswith('.deb'):
            continue
        p = os.path.join(args.deb_dir, fn)
        try:
            fields, d = parse_control_from_deb(p)
        except Exception as e:
            print('WARN: skip %s: %s' % (fn, e), file=sys.stderr)
            continue
        pkg = d.get('Package')
        if not pkg:
            continue
        ver = d.get('Version', '0')
        if pkg in debs:
            old_ver = info[pkg][1].get('Version', '0')
            if vercmp(ver, old_ver) <= 0:
                continue
        debs[pkg] = p
        info[pkg] = (fields, d)

    roots = [r.strip() for r in args.roots.split(',') if r.strip()]
    missing_roots = [r for r in roots if r not in debs]
    if missing_roots:
        print('ERROR: required root packages not built: %s' % ', '.join(missing_roots), file=sys.stderr)
        print('available: %s' % ', '.join(sorted(debs)), file=sys.stderr)
        return 1

    # Dependency closure.
    selected = []
    seen = set()
    queue = list(roots)
    missing_deps = set()
    while queue:
        pkg = queue.pop(0)
        if pkg in seen:
            continue
        if pkg not in debs:
            missing_deps.add(pkg)
            continue
        seen.add(pkg)
        selected.append(pkg)
        fields, d = info[pkg]
        for dep in dep_names(d):
            if dep not in seen:
                queue.append(dep)
    selected.sort()
    if missing_deps:
        print('WARN: unresolved dependencies not in deb dir: %s' % ', '.join(sorted(missing_deps)), file=sys.stderr)
    print('[*] packages in bootstrap (%d): %s' % (len(selected), ', '.join(selected)))

    tmp = tempfile.mkdtemp(prefix='bootstrap-')
    try:
        rootfs = os.path.join(tmp, 'rootfs')
        prefix = os.path.join(rootfs, PREFIX_REL)
        os.makedirs(prefix, exist_ok=True)
        os.makedirs(os.path.join(prefix, 'var/lib/dpkg/info'), exist_ok=True)
        status_entries = []
        file_lines_all = []

        for pkg in selected:
            deb = debs[pkg]
            fields, d = info[pkg]
            name, raw = data_member(deb)
            mode = 'r:xz' if name.endswith('.xz') else ('r:gz' if name.endswith('.gz') else ('r:bz2' if name.endswith('.bz2') else 'r:'))
            with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tf:
                members = tf.getmembers()
                for m in members:
                    # Safety: refuse absolute or escaping members.
                    n = m.name.lstrip('./')
                    if n.startswith('/') or '..' in n.split('/'):
                        if m.name not in ('.', './'):
                            raise RuntimeError('unsafe tar member %r in %s' % (m.name, pkg))
                for m in members:
                    if m.name in ('.', './'):
                        continue
                    try:
                        # Termux debs legitimately contain absolute symlinks into the fixed prefix.
                        tf.extract(m, rootfs, set_attrs=True, numeric_owner=False, filter='fully_trusted')
                    except TypeError:
                        tf.extract(m, rootfs, set_attrs=True, numeric_owner=False)
                # dpkg .list
                list_lines = []
                for m in members:
                    nm = m.name
                    if nm in ('.', './'):
                        list_lines.append('/.')
                        continue
                    nm = re.sub(r'^\./', '/', nm)
                    if not nm.startswith('/'):
                        nm = '/' + nm
                    list_lines.append(nm)
                with open(os.path.join(prefix, 'var/lib/dpkg/info', pkg + '.list'), 'w') as fh:
                    fh.write('\n'.join(list_lines) + '\n')

            # md5sums of extracted regular files from this package.
            md5_lines = []
            with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tf:
                for m in tf.getmembers():
                    if not m.isfile():
                        continue
                    rel = m.name.lstrip('./')
                    p = os.path.join(rootfs, rel)
                    if os.path.isfile(p) and not os.path.islink(p):
                        h = hashlib.md5()
                        with open(p, 'rb') as f:
                            for chunk in iter(lambda: f.read(1 << 20), b''):
                                h.update(chunk)
                        md5_lines.append('%s  %s' % (h.hexdigest(), rel))
            md5_lines.sort()
            with open(os.path.join(prefix, 'var/lib/dpkg/info', pkg + '.md5sums'), 'w') as fh:
                fh.write('\n'.join(md5_lines) + '\n')

            # control metadata and maintainer scripts
            cm = read_control_members(deb)
            for extra in ('conffiles', 'postinst', 'preinst', 'postrm', 'prerm', 'triggers'):
                if extra in cm:
                    with open(os.path.join(prefix, 'var/lib/dpkg/info', pkg + '.' + extra), 'wb') as fh:
                        fh.write(cm[extra])
            # status stanza: control file verbatim + Status
            ctrl = cm.get('control', b'').decode('utf-8', 'replace')
            # Strip any existing Status field.
            ctrl = '\n'.join(l for l in ctrl.splitlines() if not l.lower().startswith('status:'))
            status_entries.append(ctrl.rstrip('\n') + '\nStatus: install ok installed\n')

        with open(os.path.join(prefix, 'var/lib/dpkg/status'), 'w') as fh:
            fh.write('\n'.join(status_entries))

        # Drop termux-core/termux-exec installed-test payloads (ASan binaries etc);
        # they are not needed at runtime and reference libasan symbols unavailable on API17.
        tests_dir = os.path.join(prefix, 'libexec', 'installed-tests')
        if os.path.isdir(tests_dir):
            shutil.rmtree(tests_dir)

        # Ensure base directories exist.
        for d in [
            'etc/apt/apt.conf.d', 'etc/apt/preferences.d', 'etc/apt/sources.list.d',
            'var/cache/apt/archives/partial', 'var/lib/apt/lists/partial',
            'var/lib/dpkg/alternatives', 'var/lib/dpkg/triggers',
            'var/lib/dpkg/updates', 'var/log/apt', 'tmp',
        ]:
            os.makedirs(os.path.join(prefix, d), exist_ok=True)
        for f in ['var/lib/dpkg/available']:
            p = os.path.join(prefix, f)
            if not os.path.exists(p):
                open(p, 'w').close()
        if 'apt' in selected and not os.path.exists(os.path.join(prefix, 'etc/apt/sources.list')):
            raise RuntimeError('apt package did not install etc/apt/sources.list')

        # Bootstrap second-stage script at the exact path Termux 0.118.3 runs.
        if args.second_stage_script and not args.no_second_stage:
            if not os.path.exists(args.second_stage_script):
                raise RuntimeError('second-stage script not found: ' + args.second_stage_script)
            dest = os.path.join(prefix, 'etc/termux/bootstrap/termux-bootstrap-second-stage.sh')
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(args.second_stage_script, dest)
            os.chmod(dest, 0o700)

        # Verify every ELF in the bootstrap has the exact Termux lib RUNPATH.
        missing_rpath = []
        for dp, dn, fn in os.walk(prefix):
            for n in fn:
                p = os.path.join(dp, n)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                with open(p, 'rb') as fh:
                    head = fh.read(4)
                if head != b'\x7fELF':
                    continue
                with open(p, 'rb') as fh:
                    data = fh.read()
                if not has_target_runpath(data):
                    missing_rpath.append(os.path.relpath(p, prefix))
        if missing_rpath:
            raise RuntimeError('ELF(s) missing RUNPATH %s: %s' % (TARGET_RUNPATH, ', '.join(missing_rpath[:20])))

        # Prune dangling symlinks (e.g. busybox service links pointing at termux-services
        # which is not part of this minimal bootstrap) so every SYMLINKS entry resolves.
        def _resolve_link(cur, depth=0):
            if depth > 40:
                return None
            if cur in link_map:
                target = link_map[cur]
                if target.startswith(PREFIX_REL + '/'):
                    nxt = target[len(PREFIX_REL) + 1:]
                elif target.startswith('/'):
                    return None
                else:
                    nxt = os.path.normpath(os.path.join(os.path.dirname(cur), target))
                return _resolve_link(nxt, depth + 1)
            return cur

        link_map = {}
        for dp, dn, fn in os.walk(prefix):
            for n in list(dn) + list(fn):
                p = os.path.join(dp, n)
                if os.path.islink(p):
                    link_map[os.path.relpath(p, prefix)] = os.readlink(p)
        for rel in list(link_map):
            resolved = _resolve_link(rel)
            if resolved is None or not os.path.lexists(os.path.join(prefix, resolved)):
                print('[*] prune dangling symlink: %s -> %s' % (rel, link_map[rel]))
                os.unlink(os.path.join(prefix, rel))

        # Collect symlinks -> SYMLINKS.txt, remove symlinks from tree.
        symlinks = []
        for dp, dn, fn in os.walk(prefix):
            for n in list(dn) + list(fn):
                p = os.path.join(dp, n)
                if os.path.islink(p):
                    rel = os.path.relpath(p, prefix)
                    target = os.readlink(p)
                    symlinks.append('%s\u2190./%s' % (target, rel))
                    os.unlink(p)
        symlinks.sort()
        with open(os.path.join(prefix, 'SYMLINKS.txt'), 'w') as fh:
            fh.write('\n'.join(symlinks) + '\n')

        # Build deterministic zip.
        out_zip = os.path.abspath(args.out_zip)
        os.makedirs(os.path.dirname(out_zip), exist_ok=True)
        if os.path.exists(out_zip):
            os.unlink(out_zip)
        entries = []
        for dp, dn, fn in os.walk(prefix):
            for d in sorted(dn):
                p = os.path.join(dp, d)
                entries.append((p, os.path.relpath(p, prefix) + '/', True))
            for n in sorted(fn):
                p = os.path.join(dp, n)
                entries.append((p, os.path.relpath(p, prefix), False))
        entries.sort(key=lambda x: x[1])
        with zipfile.ZipFile(out_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            # SYMLINKS.txt first, like stock bootstrap.
            for p, arc, isdir in entries:
                if arc == 'SYMLINKS.txt':
                    zi = zipfile.ZipInfo.from_file(p, arc)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.external_attr = (0o100644 << 16)
                    with open(p, 'rb') as fh:
                        zf.writestr(zi, fh.read())
            for p, arc, isdir in entries:
                if arc == 'SYMLINKS.txt':
                    continue
                zi = zipfile.ZipInfo.from_file(p, arc)
                zi.compress_type = zipfile.ZIP_DEFLATED
                if isdir:
                    zi.external_attr = (0o40755 << 16) | 0x10
                    zf.writestr(zi, b'')
                else:
                    if arc == 'etc/termux/bootstrap/termux-bootstrap-second-stage.sh':
                        mode = 0o100700
                    elif arc.startswith('bin/') or arc.startswith('libexec/'):
                        mode = 0o100755
                    else:
                        mode = 0o100644
                    zi.external_attr = (mode << 16)
                    with open(p, 'rb') as fh:
                        zf.writestr(zi, fh.read())
        sha = hashlib.sha256(open(out_zip, 'rb').read()).hexdigest()
        size = os.path.getsize(out_zip)
        print('[*] wrote %s  size=%d  sha256=%s  files=%d  symlinks=%d' % (out_zip, size, sha, len(entries), len(symlinks)))
        with open(out_zip + '.sha256', 'w') as fh:
            fh.write('%s  %s\n' % (sha, os.path.basename(out_zip)))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
