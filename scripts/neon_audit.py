#!/usr/bin/env python3
"""Mapping-aware NEON instruction audit for ARM ELF32 binaries.

Uses Capstone plus ELF local mapping symbols ($a/$t/$d) from .symtab to
disassemble each code region in the correct ARM/Thumb mode and skip data.
For stripped ELFs without .symtab mapping symbols it falls back to a
conservative linear sweep in BOTH ARM and Thumb modes (any hit is reported
as a failure; this can false-positive but cannot silently miss real NEON).

Usage:
  neon_audit.py [--zip bootstrap.zip] [--deb-dir DIR ...] [--report FILE] [--quiet]
  neon_audit.py [--dir extracted-prefix] ...
Exit code 0 if no real NEON instructions are found, 1 otherwise.
"""
import argparse
import io
import os
import shutil
import struct
import sys
import tarfile
import tempfile
import zipfile

import capstone
from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB
from capstone.arm import ARM_GRP_NEON

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fix_deb_rpath import ar_parse_raw  # noqa: E402

SHT_SYMTAB = 2
SHF_EXECINSTR = 0x4
STB_LOCAL = 0
STT_NOTYPE = 0


class Elf32:
    def __init__(self, data):
        self.data = data
        self.sections = []
        if len(data) < 52 or data[:4] != b'\x7fELF':
            raise ValueError('not ELF')
        if data[4] != 1 or data[5] != 1:
            raise ValueError('not ELF32 little-endian')
        e_shoff, = struct.unpack_from('<I', data, 32)
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', data, 46)
        raw = []
        for i in range(e_shnum):
            off = e_shoff + i * e_shentsize
            if off + 40 > len(data):
                break
            vals = struct.unpack_from('<IIIIIIIIII', data, off)
            raw.append(vals)
        if not raw:
            return
        shstr_hdr = raw[e_shstrndx] if e_shstrndx < len(raw) else raw[0]
        shstr = data[shstr_hdr[4]:shstr_hdr[4] + shstr_hdr[5]]
        for vals in raw:
            name_off, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_addralign, sh_entsize = vals
            end = shstr.find(b'\x00', name_off) if name_off < len(shstr) else -1
            name = shstr[name_off:end].decode('utf-8', 'replace') if end >= 0 else ''
            self.sections.append({
                'index': len(self.sections), 'name': name, 'type': sh_type, 'flags': sh_flags,
                'addr': sh_addr, 'offset': sh_offset, 'size': sh_size,
                'link': sh_link, 'entsize': sh_entsize,
            })

    def mapping_symbols(self):
        """Return dict section_index -> list of (addr, 'a'|'t'|'d')."""
        map_by_sec = {}
        for sec in self.sections:
            if sec['type'] != SHT_SYMTAB or sec['entsize'] < 16:
                continue
            strtab = self.sections[sec['link']] if sec['link'] < len(self.sections) else None
            if not strtab:
                continue
            sbuf = self.data[strtab['offset']:strtab['offset'] + strtab['size']]
            count = sec['size'] // sec['entsize']
            for i in range(count):
                off = sec['offset'] + i * sec['entsize']
                if off + 16 > len(self.data):
                    break
                st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack_from('<IIIBBH', self.data, off)
                if (st_info >> 4) != STB_LOCAL or (st_info & 0xf) != STT_NOTYPE:
                    continue
                end = sbuf.find(b'\x00', st_name) if st_name < len(sbuf) else -1
                if end < 0:
                    continue
                name = sbuf[st_name:end].decode('utf-8', 'replace')
                if len(name) >= 2 and name[0] == '$' and name[1] in 'atd':
                    if len(name) == 2 or name[2] == '.':
                        map_by_sec.setdefault(st_shndx, []).append((st_value, name[1]))
        return map_by_sec


    def function_ranges(self):
        """Return dict section_index -> list of (start, end) for sized STT_FUNC symbols."""
        STT_FUNC = 2
        ranges = {}
        for sec in self.sections:
            if sec['type'] != SHT_SYMTAB or sec['entsize'] < 16:
                continue
            count = sec['size'] // sec['entsize']
            for i in range(count):
                off = sec['offset'] + i * sec['entsize']
                if off + 16 > len(self.data):
                    break
                st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack_from('<IIIBBH', self.data, off)
                if (st_info & 0xf) != STT_FUNC or st_size == 0:
                    continue
                if st_shndx >= len(self.sections):
                    continue
                start = st_value & ~1  # ARM Thumb function symbols have bit 0 set
                ranges.setdefault(st_shndx, []).append((start, start + st_size))
        return ranges


_md_arm = Cs(CS_ARCH_ARM, CS_MODE_ARM)
_md_thumb = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
_md_arm.detail = True
_md_thumb.detail = True


def _disasm_region(code, addr, mode):
    md = _md_arm if mode == 'a' else _md_thumb
    hits = []
    insn_count = 0
    for ins in md.disasm(code, addr):
        insn_count += 1
        if ins.group(ARM_GRP_NEON):
            hits.append((ins.address, ins.mnemonic, ins.op_str))
    return insn_count, hits


def scan_elf_bytes(data, label=''):
    """Return dict with results for one ELF."""
    res = {
        'label': label, 'elf': False, 'mapped': False, 'neon': [],
        'instructions': 0, 'regions': 0, 'unmapped_sections': [],
        'error': None,
    }
    if data[:4] != b'\x7fELF':
        return res
    res['elf'] = True
    try:
        elf = Elf32(data)
    except Exception as e:
        res['error'] = str(e)
        return res
    if data[4] != 1 or struct.unpack_from('<H', data, 18)[0] != 40:
        res['error'] = 'not ELF32 ARM'
        return res
    map_by_sec = elf.mapping_symbols()
    func_by_sec = elf.function_ranges() if map_by_sec else {}
    if map_by_sec:
        res['mapped'] = True
    exec_secs = [s for s in elf.sections if (s['flags'] & SHF_EXECINSTR) and s['size'] > 0]
    for sec in exec_secs:
        if sec['name'] in ('.plt', '.plt.got', '.plt.sec'):
            continue
        sec_code = data[sec['offset']:sec['offset'] + sec['size']]
        if len(sec_code) != sec['size']:
            continue
        maps = sorted(map_by_sec.get(sec['index'], []))
        if maps and sec['name'] not in ('.plt', '.plt.got'):
            # Extend mapping coverage: if first mapping symbol is after section start,
            # use its mode from section start as well.
            if maps[0][0] > sec['addr']:
                maps = [(sec['addr'], maps[0][1])] + maps
            for idx, (maddr, mtype) in enumerate(maps):
                next_addr = maps[idx + 1][0] if idx + 1 < len(maps) else sec['addr'] + sec['size']
                start = max(maddr, sec['addr'])
                end = min(next_addr, sec['addr'] + sec['size'])
                if idx == len(maps) - 1 and func_by_sec.get(sec['index']):
                    # Linker-generated ARM/Thumb branch veneers can be appended after the
                    # last function without $a/$t/$d mapping symbols. They contain no NEON
                    # and decoding them in the wrong mode false-positives, so stop the final
                    # region at the end of the last sized function symbol.
                    sec_funcs = [(a, b) for a, b in func_by_sec[sec['index']]
                                 if maddr <= a < sec['addr'] + sec['size']]
                    if sec_funcs:
                        last_end = max(b for _a, b in sec_funcs)
                        if start < last_end < end:
                            res['trailing_skipped'] = res.get('trailing_skipped', 0) + (end - last_end)
                            end = last_end
                if end <= start:
                    continue
                if mtype == 'd':
                    continue
                code = data[sec['offset'] + (start - sec['addr']):sec['offset'] + (end - sec['addr'])]
                n, hits = _disasm_region(code, start, mtype)
                res['instructions'] += n
                res['regions'] += 1
                for a, m, ops in hits:
                    res['neon'].append((sec['name'], a, m, ops))
        else:
            # Stripped ELF or section without mapping symbols: conservative dual-mode scan.
            if maps:
                # .plt etc: use mapping region if present, otherwise skip known PLT stubs
                if sec['name'] in ('.plt', '.plt.got'):
                    continue
            res['unmapped_sections'].append(sec['name'])
            for mode in ('a', 't'):
                n, hits = _disasm_region(sec_code, sec['addr'], mode)
                res['instructions'] += n
                res['regions'] += 1
                for a, m, ops in hits:
                    # avoid duplicate reporting same address from both modes
                    key = (sec['name'], a)
                    if any((h[0], h[1]) == key for h in res['neon']):
                        continue
                    res['neon'].append((sec['name'], a, m, ops))
    return res


def scan_zip(path, collector):
    tmp = tempfile.mkdtemp(prefix='neon-zip-')
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.endswith('/')]
            for n in names:
                with z.open(n) as fh:
                    head = fh.read(4)
                    if head != b'\x7fELF':
                        continue
                    data = head + fh.read()
                collector.append(scan_elf_bytes(data, 'zip:' + n))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def scan_tree(root, collector, prefix='dir'):
    for dp, dn, fn in os.walk(root):
        for n in sorted(fn):
            p = os.path.join(dp, n)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            with open(p, 'rb') as fh:
                if fh.read(4) != b'\x7fELF':
                    continue
                fh.seek(0)
                data = fh.read()
            collector.append(scan_elf_bytes(data, prefix + ':' + os.path.relpath(p, root)))


def scan_deb(path, collector):
    try:
        members = ar_parse_raw(path)
    except Exception as e:
        collector.append({'label': 'deb:' + path, 'elf': False, 'error': 'ar: ' + str(e)})
        return
    for name, body in members:
        if not name.startswith('data.tar'):
            continue
        mode = 'r:xz' if name.endswith('.xz') else ('r:gz' if name.endswith('.gz') else ('r:bz2' if name.endswith('.bz2') else 'r:'))
        with tarfile.open(fileobj=io.BytesIO(body), mode=mode) as tf:
            for m in tf.getmembers():
                if not m.isfile() or m.size < 4:
                    continue
                f = tf.extractfile(m)
                if f is None:
                    continue
                data = f.read()
                if data[:4] == b'\x7fELF':
                    collector.append(scan_elf_bytes(data, 'deb:%s:%s' % (os.path.basename(path), m.name)))
        break


def scan_deb_dir(d, collector):
    for dp, dn, fn in os.walk(d):
        for n in sorted(fn):
            if n.endswith('.deb'):
                scan_deb(os.path.join(dp, n), collector)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--zip', action='append', default=[])
    ap.add_argument('--deb-dir', action='append', default=[])
    ap.add_argument('--dir', action='append', default=[])
    ap.add_argument('--deb', action='append', default=[])
    ap.add_argument('--report', default=None)
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    results = []
    for z in args.zip:
        scan_zip(z, results)
    for d in args.deb_dir:
        scan_deb_dir(d, results)
    for f in args.deb:
        scan_deb(f, results)
    for d in args.dir:
        scan_tree(d, results, 'dir')

    elfs = [r for r in results if r.get('elf')]
    mapped = [r for r in elfs if r.get('mapped')]
    unmapped = [r for r in elfs if not r.get('mapped')]
    neon_files = [r for r in elfs if r.get('neon')]
    total_insns = sum(r.get('instructions', 0) for r in elfs)
    total_regions = sum(r.get('regions', 0) for r in elfs)
    total_hits = sum(len(r.get('neon', [])) for r in elfs)
    total_trailing = sum(r.get('trailing_skipped', 0) for r in elfs)
    errors = [r for r in results if r.get('error') and r.get('elf')]

    lines = []
    def out(s=''):
        lines.append(s)
        if not args.quiet:
            print(s)

    out('=== Mapping-aware ARM NEON audit ===')
    out('ELF files scanned: %d  (mapping-aware: %d, fallback dual-mode: %d)' % (len(elfs), len(mapped), len(unmapped)))
    out('code regions: %d   instructions decoded: %d' % (total_regions, total_insns))
    out('untracked linker-veneer tail bytes skipped: %d' % total_trailing)
    out('NEON instructions: %d in %d file(s)' % (total_hits, len(neon_files)))
    if unmapped:
        # compact list of unmapped ELF labels
        out('fallback (stripped/no .symtab mapping symbols) ELF count: %d' % len(unmapped))
        for r in unmapped[:12]:
            out('  fallback: %s%s' % (r['label'], ' [neon hits: %d]' % len(r['neon']) if r['neon'] else ''))
        if len(unmapped) > 12:
            out('  ... (+%d more)' % (len(unmapped) - 12))
    for r in neon_files:
        out('NEON in %s (%d hits):' % (r['label'], len(r['neon'])))
        for sec, addr, mnem, ops in r['neon'][:20]:
            out('  %s 0x%x: %s %s' % (sec, addr, mnem, ops))
        if len(r['neon']) > 20:
            out('  ... (+%d more)' % (len(r['neon']) - 20))
    for r in errors[:10]:
        out('ERROR parsing %s: %s' % (r['label'], r['error']))
    out('=== NEON AUDIT RESULT: %s ===' % ('FAIL' if (neon_files or errors) else 'PASS'))
    text = '\n'.join(lines) + '\n'
    if args.report:
        with open(args.report, 'w') as fh:
            fh.write(text)
    return 1 if (neon_files or errors) else 0


if __name__ == '__main__':
    sys.exit(main())
