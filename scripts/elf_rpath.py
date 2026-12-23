#!/usr/bin/env python3
"""Minimal pure-Python ELF dynamic-section reader for DT_RUNPATH/DT_RPATH checks."""
import struct

TARGET_RUNPATH = '/data/data/com.termux/files/usr/lib'
DT_NULL = 0
DT_RPATH = 15
DT_RUNPATH = 29
DT_NEEDED = 1
PT_LOAD = 1
PT_DYNAMIC = 2


def _cstr(buf, off):
    if off < 0 or off >= len(buf):
        return ''
    end = buf.find(b'\x00', off)
    if end < 0:
        end = len(buf)
    return buf[off:end].decode('utf-8', 'replace')


def get_runpaths(data):
    """Return list of (tag_name, value) for DT_RUNPATH/DT_RPATH entries."""
    if len(data) < 52 or data[:4] != b'\x7fELF':
        return []
    ei_class = data[4]
    ei_data = data[5]
    if ei_data != 1:  # little-endian only for Android arm
        return []
    try:
        if ei_class == 1:
            e_phoff, = struct.unpack_from('<I', data, 28)
            e_phentsize, e_phnum = struct.unpack_from('<HH', data, 42)
            ph_fmt = '<IIIIIIII'
            dyn_fmt = '<iI'
        elif ei_class == 2:
            e_phoff, = struct.unpack_from('<Q', data, 32)
            e_phentsize, e_phnum = struct.unpack_from('<HH', data, 54)
            ph_fmt = '<IIQQQQQQ'
            dyn_fmt = '<qQ'
        else:
            return []
        ph_size = struct.calcsize(ph_fmt)
        dyn_size = struct.calcsize(dyn_fmt)
        loads = []
        dyn_off = dyn_size_file = None
        dyn_entries = None
        for i in range(e_phnum):
            off = e_phoff + i * e_phentsize
            if off + ph_size > len(data):
                break
            vals = struct.unpack_from(ph_fmt, data, off)
            if ei_class == 1:
                p_type, p_offset, p_vaddr, _paddr, p_filesz, p_memsz, _flags, _align = vals
            else:
                p_type, _flags, p_offset, p_vaddr, _paddr, p_filesz, p_memsz, _align = vals
            if p_type == PT_LOAD:
                loads.append((p_vaddr, p_offset, p_filesz))
            elif p_type == PT_DYNAMIC:
                dyn_off = p_offset
                dyn_size_file = p_filesz
        if dyn_off is None:
            return []

        def vaddr_to_off(addr):
            for vaddr, foff, filesz in loads:
                if vaddr <= addr < vaddr + filesz:
                    return foff + (addr - vaddr)
            return None

        entries = []
        pos = dyn_off
        limit = min(len(data), dyn_off + dyn_size_file) if dyn_size_file else len(data)
        while pos + dyn_size <= limit:
            d_tag, d_val = struct.unpack_from(dyn_fmt, data, pos)
            pos += dyn_size
            if d_tag == DT_NULL:
                break
            entries.append((d_tag, d_val))
        strtab_addr = None
        wanted = []
        for d_tag, d_val in entries:
            if d_tag == 5:  # DT_STRTAB
                strtab_addr = d_val
            elif d_tag in (DT_RPATH, DT_RUNPATH, DT_NEEDED):
                wanted.append((d_tag, d_val))
        if strtab_addr is None:
            return []
        strtab_off = vaddr_to_off(strtab_addr)
        if strtab_off is None:
            return []
        out = []
        for d_tag, d_val in wanted:
            if d_tag == DT_RUNPATH:
                name = 'RUNPATH'
            elif d_tag == DT_RPATH:
                name = 'RPATH'
            else:
                name = 'NEEDED'
            out.append((name, _cstr(data, strtab_off + d_val)))
        return out
    except Exception:
        return []


def has_target_runpath(data, target=TARGET_RUNPATH):
    for _tag, val in get_runpaths(data):
        # Accept exact match or a colon-separated list containing the exact path.
        if target in val.split(':'):
            return True
    return False


def get_needed(data):
    return [v for tag, v in get_runpaths(data) if tag == 'NEEDED']


def get_rpath_entries(data):
    return [(tag, v) for tag, v in get_runpaths(data) if tag in ('RUNPATH', 'RPATH')]


def bad_needed(data):
    return [n for n in get_needed(data) if n.startswith('/') or '/' in n]
