#!/usr/bin/env python3
"""Build an unsigned flat APT repository (dists/stable + pool) from .deb files.

Designed for Termux packages (Termux layout: prefix=/data/data/com.termux/files/usr,
data.tar.{xz,gz}, control.tar.{gz,xz}). The generated repo works with:
  * termux-packages/scripts/generate-bootstraps.sh --repository <base-url>
  * Termux apt: deb [trusted=yes] <base-url> stable main
"""
import argparse
import gzip
import hashlib
import io
import os
import shutil
import sys
import tarfile
import time
import tempfile


from elf_rpath import TARGET_RUNPATH, has_target_runpath
from fix_deb_rpath import process_deb as _rpath_process_deb


def parse_ar(path):
    """Yield (name, bytes) for each member of a Debian ar archive."""
    with open(path, 'rb') as fh:
        data = fh.read()
    if not data.startswith(b'!<arch>\n'):
        raise ValueError('not an ar archive: ' + path)
    pos = 8
    while pos + 60 <= len(data):
        hdr = data[pos:pos + 60]
        name = hdr[0:16].decode('ascii', 'replace').strip()
        size = int(hdr[48:58].decode('ascii').strip() or '0')
        pos += 60
        body = data[pos:pos + size]
        pos += size + (size & 1)
        if name.endswith('/'):
            name = name[:-1]
        yield name, body


def parse_control_from_deb(path):
    control_data = None
    members = dict(parse_ar(path))
    for name in ('control.tar.gz', 'control.tar.xz', 'control.tar'):
        if name in members:
            raw = members[name]
            mode = 'r:gz' if name.endswith('.gz') else ('r:xz' if name.endswith('.xz') else 'r:')
            try:
                with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tf:
                    for m in tf.getmembers():
                        if m.name in ('./control', 'control'):
                            control_data = tf.extractfile(m).read().decode('utf-8', 'replace')
                            break
            except Exception as e:
                raise RuntimeError('failed reading %s in %s: %s' % (name, path, e))
            break
    if control_data is None:
        raise RuntimeError('no control file in ' + path)
    # Parse RFC822 into ordered list of (key, value)
    fields = []
    key = None
    for line in control_data.splitlines():
        if line.startswith(' ') or line.startswith('\t'):
            if key is not None:
                fields[-1] = (key, fields[-1][1] + '\n' + line)
        elif ':' in line:
            k, v = line.split(':', 1)
            key = k.strip()
            fields.append((key, v.strip()))
    d = {}
    for k, v in fields:
        d.setdefault(k, v)
    return fields, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--deb-dir', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--origin', default='termux-packages-android4')
    ap.add_argument('--label', default='Termux API17 (Android 4.2.2) packages')
    ap.add_argument('--suite', default='stable')
    ap.add_argument('--codename', default='stable')
    ap.add_argument('--component', default='main')
    args = ap.parse_args()

    out = args.out
    if os.path.exists(os.path.join(out, 'dists')):
        shutil.rmtree(os.path.join(out, 'dists'))
    pool_root = os.path.join(out, 'pool', args.component)

    entries = {'arm': [], 'all': []}
    debfiles = sorted(f for f in os.listdir(args.deb_dir) if f.endswith('.deb'))
    if not debfiles:
        print('ERROR: no .deb files in', args.deb_dir, file=sys.stderr)
        return 1

    tmpdir = tempfile.mkdtemp(prefix='apt-repo-rpath-')
    try:
        return _build_repo(args, out, pool_root, entries, debfiles, tmpdir)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _build_repo(args, out, pool_root, entries, debfiles, tmpdir):
    for fn in debfiles:
        src = os.path.join(args.deb_dir, fn)
        _scanned, _patched, missing, _changed = _rpath_process_deb(src, True, tmpdir)
        if missing:
            print('ERROR: %s has %d ELF(s) without RUNPATH %s (e.g. %s)' % (
                fn, len(missing), TARGET_RUNPATH, missing[0][0]), file=sys.stderr)
            return 1
        fields, d = parse_control_from_deb(src)
        pkg = d.get('Package')
        ver = d.get('Version')
        arch = d.get('Architecture', 'arm')
        if not pkg or not ver:
            print('WARN: skipping malformed deb (no Package/Version):', fn, file=sys.stderr)
            continue
        if arch not in entries:
            print('WARN: skipping deb with unsupported arch %r: %s' % (arch, fn), file=sys.stderr)
            continue
        destdir = os.path.join(pool_root, pkg[0], pkg)
        os.makedirs(destdir, exist_ok=True)
        dest = os.path.join(destdir, fn)
        if not (os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(src)):
            shutil.copy2(src, dest)
        with open(dest, 'rb') as fh:
            blob = fh.read()
        rel = os.path.relpath(dest, out).replace(os.sep, '/')

        # Sanitise original fields: drop Filename/Size/checksum fields if present
        skip = {'filename', 'size', 'md5sum', 'sha1', 'sha256', 'status'}
        lines = []
        for k, v in fields:
            if k.lower() in skip:
                continue
            lines.append('%s: %s' % (k, v))
        # Ensure essential fields exist
        present = {k for k, _ in fields}
        if 'Installed-Size' not in present:
            lines.append('Installed-Size: 0')
        if 'Maintainer' not in present:
            lines.append('Maintainer: termux-packages-android4')
        if 'Description' not in present:
            lines.append('Description: %s (API 17 arm rebuild)' % pkg)
        lines.append('Filename: %s' % rel)
        lines.append('Size: %d' % len(blob))
        lines.append('MD5sum: %s' % hashlib.md5(blob).hexdigest())
        lines.append('SHA1: %s' % hashlib.sha1(blob).hexdigest())
        lines.append('SHA256: %s' % hashlib.sha256(blob).hexdigest())
        entries[arch].append((pkg, ver, '\n'.join(lines) + '\n'))

    if not entries['arm']:
        print('ERROR: no arm packages built', file=sys.stderr)
        return 1

    dists = os.path.join(out, 'dists', args.suite)
    index_files = []
    for arch, items in entries.items():
        items.sort(key=lambda x: (x[0], x[1]))
        content = '\n'.join(x[2] for x in items).encode('utf-8')
        base = os.path.join(dists, args.component, 'binary-' + arch)
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, 'Packages'), 'wb') as fh:
            fh.write(content)
        gz = gzip.compress(content, mtime=0)
        with open(os.path.join(base, 'Packages.gz'), 'wb') as fh:
            fh.write(gz)
        rel_dir = '%s/binary-%s/' % (args.component, arch)
        index_files.append((rel_dir + 'Packages', content))
        index_files.append((rel_dir + 'Packages.gz', gz))

    now = time.gmtime()
    date = time.strftime('%a, %d %b %Y %H:%M:%S UTC', now)
    release = [
        'Origin: ' + args.origin,
        'Label: ' + args.label,
        'Suite: ' + args.suite,
        'Codename: ' + args.codename,
        'Date: ' + date,
        'Architectures: ' + ' '.join(sorted(entries.keys())),
        'Components: ' + args.component,
        'Description: Termux packages rebuilt for Android 4.2.2 (API 17), armv7',
        'MD5Sum:',
    ]
    for rel, blob in index_files:
        release.append(' %s %d %s' % (hashlib.md5(blob).hexdigest(), len(blob), rel))
    release.append('SHA256:')
    for rel, blob in index_files:
        release.append(' %s %d %s' % (hashlib.sha256(blob).hexdigest(), len(blob), rel))
    with open(os.path.join(dists, 'Release'), 'w') as fh:
        fh.write('\n'.join(release) + '\n')

    print('[*] repo generated at %s: arm=%d all=%d debs' % (out, len(entries['arm']), len(entries['all'])))
    for pkg, ver, _ in sorted(entries['arm'] + entries['all'], key=lambda x: x[0]):
        print('    %-24s %s' % (pkg, ver))
    return 0


if __name__ == '__main__':
    sys.exit(main())
