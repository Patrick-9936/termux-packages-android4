#!/usr/bin/env python3
"""Ensure every ELF inside .deb data.tar.* has DT_RUNPATH/DT_RPATH = API17 Termux lib dir.

Usage:
  fix_deb_rpath.py [--check] <deb-dir>...

Without --check, rewrites only .debs whose ELF files needed patching (patchelf).
With --check, only verifies and exits 1 if any ELF is missing the exact path.
"""
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elf_rpath import TARGET_RUNPATH, get_needed, get_rpath_entries, has_target_runpath  # noqa: E402


def ar_parse_raw(path):
    """Return ordered list of (clean_name, raw_body) from an ar archive."""
    with open(path, 'rb') as fh:
        data = fh.read()
    if not data.startswith(b'!<arch>\n'):
        raise ValueError('not an ar archive: ' + path)
    out = []
    pos = 8
    while pos + 60 <= len(data):
        hdr = data[pos:pos + 60]
        raw_name = hdr[0:16].decode('ascii', 'replace').strip()
        name = raw_name[:-1] if raw_name.endswith('/') else raw_name
        size = int(hdr[48:58].decode('ascii').strip() or '0')
        pos += 60
        body = data[pos:pos + size]
        pos += size + (size & 1)
        out.append((name, body))
    return out


def ar_write(members, out_path):
    tmp = out_path + '.tmp'
    with open(tmp, 'wb') as fh:
        fh.write(b'!<arch>\n')
        for name, body in members:
            arname = name if name.endswith('/') else name + '/'
            if len(arname) > 16:
                raise ValueError('ar member name too long: ' + name)
            hdr = ('%-16s%-12d%-6d%-6d%-8s%-10d`\n' % (
                arname, 0, 0, 0, '100644', len(body))).encode('ascii')
            assert len(hdr) == 60, hdr
            fh.write(hdr)
            fh.write(body)
            if len(body) & 1:
                fh.write(b'\n')
    os.replace(tmp, out_path)


def patchelf_fix_elf(data, tmpdir, set_rpath, needed_fixes):
    fd, tmp = tempfile.mkstemp(prefix='elf-', dir=tmpdir)
    try:
        os.write(fd, data)
        os.close(fd)
        os.chmod(tmp, 0o700)
        args = ['patchelf']
        if set_rpath:
            args += ['--set-rpath', TARGET_RUNPATH]
        fix_args = []
        for old_name, new_name in needed_fixes:
            # patchelf --remove-needed removes the first matching entry; if the correct
            # basename is already present we remove the old relative entry first so the
            # replaced path does not stay duplicated.
            if new_name in get_needed(data) and old_name != new_name:
                fix_args += ['--remove-needed', new_name]
            fix_args += ['--replace-needed', old_name, new_name]
        args += fix_args + [tmp]
        subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with open(tmp, 'rb') as fh:
            return fh.read()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def process_data_tar(raw, mode, tmpdir, check_only):
    """Return (new_bytes_or_None, elfs_scanned, elfs_patched, missing_list)."""
    changed = False
    scanned = 0
    patched = 0
    missing = []
    items = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode=mode) as tf:
        for m in tf.getmembers():
            data = None
            if m.isfile():
                f = tf.extractfile(m)
                data = f.read() if f is not None else b''
                if data[:4] == b'\x7fELF':
                    scanned += 1
                    rp_ok = has_target_runpath(data)
                    needed = get_needed(data)
                    bad_needed = [n for n in needed if '/' in n]
                    if not rp_ok or bad_needed:
                        missing.append((m.name, get_rpath_entries(data), bad_needed))
                        if check_only:
                            items.append((m, data))
                            continue
                        fix_args = []
                        seen_abs = set()
                        for old_name in bad_needed:
                            if old_name in seen_abs:
                                continue
                            seen_abs.add(old_name)
                            fix_args.append((old_name, os.path.basename(old_name)))
                        newdata = patchelf_fix_elf(data, tmpdir, not rp_ok, fix_args)
                        if not has_target_runpath(newdata) or any('/' in n for n in get_needed(newdata)):
                            raise RuntimeError('patchelf failed RUNPATH/NEEDED fix on %s (rpath=%r needed=%r)' % (
                                m.name, get_rpath_entries(newdata), get_needed(newdata)))
                        data = newdata
                        m.size = len(data)
                        patched += 1
                        changed = True
            items.append((m, data))
    if check_only or not changed:
        return None, scanned, patched, missing
    out = io.BytesIO()
    fmt = tarfile.PAX_FORMAT
    if mode == 'r:xz' or mode == 'r:xz:':
        wmode = 'w:xz'
    elif mode == 'r:gz':
        wmode = 'w:gz'
    elif mode == 'r:bz2':
        wmode = 'w:bz2'
    else:
        wmode = 'w'
    with tarfile.open(fileobj=out, mode=wmode, format=fmt) as tf_out:
        for m, data in items:
            if data is not None:
                tf_out.addfile(m, io.BytesIO(data))
            else:
                tf_out.addfile(m)
    return out.getvalue(), scanned, patched, missing


def process_deb(path, check_only, tmpdir):
    members = ar_parse_raw(path)
    data_idx = None
    data_name = None
    for i, (name, _body) in enumerate(members):
        if name.startswith('data.tar'):
            data_idx = i
            data_name = name
            break
    if data_idx is None:
        raise RuntimeError('no data.tar in ' + path)
    if data_name.endswith('.xz'):
        mode = 'r:xz'
    elif data_name.endswith('.gz'):
        mode = 'r:gz'
    elif data_name.endswith('.bz2'):
        mode = 'r:bz2'
    else:
        mode = 'r:'
    raw = members[data_idx][1]
    new_raw, scanned, patched, missing = process_data_tar(raw, mode, tmpdir, check_only)
    if missing and check_only:
        return scanned, 0, missing, False
    if new_raw is not None:
        members[data_idx] = (data_name, new_raw)
        ar_write(members, path)
        return scanned, patched, missing, True
    return scanned, patched, missing, False


def main():
    args = sys.argv[1:]
    check_only = False
    if '--check' in args:
        check_only = True
        args = [a for a in args if a != '--check']
    if not args:
        print('usage: fix_deb_rpath.py [--check] <deb-dir>...', file=sys.stderr)
        return 2
    if not check_only and not shutil.which('patchelf'):
        print('ERROR: patchelf not found in PATH', file=sys.stderr)
        return 2
    tmpdir = tempfile.mkdtemp(prefix='deb-rpath-')
    total_debs = 0
    total_elfs = 0
    total_patched = 0
    changed_debs = 0
    all_missing = []
    try:
        for d in args:
            for fn in sorted(os.listdir(d)):
                if not fn.endswith('.deb'):
                    continue
                p = os.path.join(d, fn)
                total_debs += 1
                scanned, patched, missing, changed = process_deb(p, check_only, tmpdir)
                total_elfs += scanned
                total_patched += patched
                if changed:
                    changed_debs += 1
                if missing and check_only:
                    for name, rps, bad_needed in missing:
                        all_missing.append((fn, name, rps, bad_needed))
                if patched:
                    print('[*] %s: patched %d/%d ELF(s)' % (fn, patched, scanned))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if check_only and all_missing:
        print('ERROR: %d ELF(s) missing RUNPATH %s or having absolute NEEDED:' % (len(all_missing), TARGET_RUNPATH), file=sys.stderr)
        for fn, name, rps, bad_needed in all_missing[:50]:
            print('  %s: %s (rpath: %r, absolute NEEDED: %r)' % (fn, name, rps, bad_needed), file=sys.stderr)
        return 1
    if check_only:
        print('[*] fix_deb_rpath: OK - %d debs, %d ELFs all have RUNPATH/ RPATH %s' % (
            total_debs, total_elfs, TARGET_RUNPATH))
    else:
        print('[*] fix_deb_rpath: scanned %d debs, %d ELFs; patched %d ELFs in %d debs; all now have %s' % (
            total_debs, total_elfs, total_patched, changed_debs, TARGET_RUNPATH))
    return 0


if __name__ == '__main__':
    sys.exit(main())
