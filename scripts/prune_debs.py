#!/usr/bin/env python3
"""Keep only the newest .deb per package name in a directory (stale cached versions removed)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_apt_repo import parse_control_from_deb  # noqa: E402


def _order(c):
    if c == '~':
        return -1
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _verrevcmp(a, b):
    ia = ib = 0
    while ia < len(a) or ib < len(b):
        first_diff = 0
        while (ia < len(a) and not a[ia].isdigit()) or (ib < len(b) and not b[ib].isdigit()):
            ac = _order(a[ia]) if ia < len(a) and not a[ia].isdigit() else 0
            bc = _order(b[ib]) if ib < len(b) and not b[ib].isdigit() else 0
            if ac != bc:
                return ac - bc
            ia += 1
            ib += 1
        while ia < len(a) and a[ia] == '0':
            ia += 1
        while ib < len(b) and b[ib] == '0':
            ib += 1
        while ia < len(a) and a[ia].isdigit() and ib < len(b) and b[ib].isdigit():
            if first_diff == 0:
                first_diff = ord(a[ia]) - ord(b[ib])
            ia += 1
            ib += 1
        if ia < len(a) and a[ia].isdigit():
            return 1
        if ib < len(b) and b[ib].isdigit():
            return -1
        if first_diff:
            return first_diff
    return 0


def _split_version(v):
    epoch = 0
    if ':' in v:
        e, v = v.split(':', 1)
        try:
            epoch = int(e)
        except ValueError:
            epoch = 0
    if '-' in v:
        upstream, rev = v.rsplit('-', 1)
    else:
        upstream, rev = v, ''
    return epoch, upstream, rev


def vercmp(a, b):
    ea, ua, ra = _split_version(a)
    eb, ub, rb = _split_version(b)
    if ea != eb:
        return -1 if ea < eb else 1
    r = _verrevcmp(ua, ub)
    if r:
        return -1 if r < 0 else 1
    r = _verrevcmp(ra, rb)
    if r:
        return -1 if r < 0 else 1
    return 0


def latest_debs(deb_dir):
    best = {}
    for fn in sorted(os.listdir(deb_dir)):
        if not fn.endswith('.deb'):
            continue
        p = os.path.join(deb_dir, fn)
        try:
            fields, d = parse_control_from_deb(p)
        except Exception as e:
            print('WARN: skip malformed %s: %s' % (fn, e), file=sys.stderr)
            continue
        pkg = d.get('Package')
        ver = d.get('Version', '0')
        if not pkg:
            continue
        if pkg not in best or vercmp(ver, best[pkg][1]) > 0:
            best[pkg] = (p, ver)
    return best


def main():
    if len(sys.argv) != 2:
        print('usage: prune_debs.py <deb-dir>', file=sys.stderr)
        return 2
    d = sys.argv[1]
    best = latest_debs(d)
    keep = {os.path.abspath(v[0]) for v in best.values()}
    removed = 0
    for fn in sorted(os.listdir(d)):
        if not fn.endswith('.deb'):
            continue
        p = os.path.abspath(os.path.join(d, fn))
        if p not in keep:
            os.unlink(p)
            removed += 1
            print('prune:', fn)
    print('[*] kept %d packages, removed %d stale debs' % (len(best), removed))
    return 0


if __name__ == '__main__':
    sys.exit(main())
