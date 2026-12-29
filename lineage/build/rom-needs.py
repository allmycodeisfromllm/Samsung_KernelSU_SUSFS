#!/usr/bin/env python3
"""What the drivers of a ROM need from the kernel, written down once, and held against a built kernel.

  rom-needs.py save <title> <dir with *.ko> [more dirs]  > <file>    (on the PC, from a ROM's own module files)
  rom-needs.py check <file> <kernel out dir>                         (exit status 0 only if the kernel fits)

A ROM brings its own drivers (304 files on the A55: vendor_boot, vendor_dlkm, system_dlkm), and the
kernel we flash has to load all of them. The gates compare our kernel with the drivers built here
from the untouched tree, which stand in for LineageOS's own. Our own ROM's drivers were built from
our tree, so three of them differ: with CONFIG_USER_NS on they call the kernel to translate user
numbers (from_kuid, make_kuid, ...), and a kernel without user namespaces would not have those.
This file keeps the real drivers' needs, so a kernel can be held against both ROMs without the
300 files at hand:
  module <name>                   no code built into the kernel may carry that name
  export <symbol>                 a driver exports it, so the kernel may not
  import <symbol> <crc> <gpl> <namespaces>
                                  the kernel has to export it with that CRC; gpl 0 = one of the
                                  drivers that take it is not under a GPL-compatible licence, so
                                  the export may not be GPL-only; namespaces = those all of these
                                  drivers declare ("-" for none): a namespaced export has to be in them
  weak <symbol> <crc> <gpl> <namespaces>
                                  the same for a weak import, which may also be missing
Imports that another driver of the ROM satisfies are left out: they do not depend on the kernel.
The module parser is the one of build/tests/rom-imports.py on the PC.
A list only speaks for kernels built from the commit its drivers were built for (their vermagic
names it): for any other kernel, check says so and fails. A ROM built from another kernel commit
needs a list of its own.
"""
import hashlib
import os
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kimage  # noqa: E402

GPL_OK = {'GPL', 'GPL v2', 'GPL and additional rights', 'Dual BSD/GPL', 'Dual MIT/GPL', 'Dual MPL/GPL'}


class Module:
    def __init__(self, path):
        self.path, self.name = path, os.path.basename(path)
        d = open(path, 'rb').read()
        self.sha256 = hashlib.sha256(d).hexdigest()
        if d[:4] != b'\x7fELF' or d[4] != 2 or d[5] != 1:
            raise ValueError('not a 64-bit little-endian ELF file')
        if struct.unpack_from('<HH', d, 16) != (1, 183):
            raise ValueError('not a relocatable arm64 object')
        shoff, = struct.unpack_from('<Q', d, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', d, 0x3A)
        secs = []
        for i in range(shnum):
            name, typ, flags, _addr, off, size, link, info, _align, _ent = struct.unpack_from('<IIQQQQIIQQ', d, shoff + i * shentsize)
            secs.append([name, typ, off, size, link, info, flags])

        def text(sec, o):
            start = secs[sec][2] + o
            return d[start:d.index(b'\0', start)].decode('ascii', 'replace')
        names = [text(shstrndx, s[0]) for s in secs]
        by_name = {n: i for i, n in reversed(list(enumerate(names)))}
        # as the loader looks a section up: the first one of that name that is loaded with the module
        loaded = {n: i for i, n in reversed(list(enumerate(names))) if i and secs[i][6] & 2}

        def body(n):
            if n not in by_name:
                return b''
            s = secs[by_name[n]]
            return d[s[2]:s[2] + s[3]]
        self.info = {}
        for item in body('.modinfo').split(b'\0'):
            k, sep, v = item.decode('ascii', 'replace').partition('=')
            if sep:
                self.info.setdefault(k, []).append(v)
        self.versions = {}
        v = body('__versions')
        for o in range(0, len(v) - 63, 64):       # the loader compares the whole field, and takes the first entry of a name
            self.versions.setdefault(v[o + 8:o + 64].split(b'\0')[0].decode(), struct.unpack_from('<Q', v, o)[0])
        self.has_versions = '__versions' in by_name
        self.undefined, self.weak, self.exports = set(), set(), {}
        symtab = [i for i, s in enumerate(secs) if s[1] == 2]
        crc_at, ns_at, sym_at = {}, {}, {}
        for i in symtab:
            s = secs[i]
            for j in range(1, s[3] // 24):
                st_name, st_info, _other, st_shndx, st_value, _size = struct.unpack_from('<IBBHQQ', d, s[2] + j * 24)
                n = text(s[4], st_name)
                sym_at[(i, j)] = (st_shndx, st_value)
                if st_shndx == 0 and n:
                    (self.weak if st_info >> 4 == 2 else self.undefined).add(n)
                elif n.startswith('__crc_') and 0 < st_shndx < len(secs):
                    crc_at[n[6:]] = (names[st_shndx], secs[st_shndx][2] + st_value)
                elif n.startswith('__kstrtabns_') and 0 < st_shndx < len(secs):
                    ns_at[n[12:]] = secs[st_shndx][2] + st_value
        for tab, crcs, gpl in (('__ksymtab', '__kcrctab', False), ('__ksymtab_gpl', '__kcrctab_gpl', True)):
            if tab not in loaded:
                continue
            t = secs[loaded[tab]]
            count = t[3] // 12                     # struct kernel_symbol: three relative offsets
            if t[3] % 12 or crcs not in loaded or secs[loaded[crcs]][3] != 4 * count:
                raise ValueError(f'{tab} has {t[3]} bytes and {crcs} does not hold one CRC for each of its entries')
            rel = {}
            for r in secs:
                if r[1] == 4 and r[5] == loaded[tab]:
                    for j in range(r[3] // 24):
                        r_offset, r_info, addend = struct.unpack_from('<QQq', d, r[2] + j * 24)
                        rel[r_offset] = (r[4], r_info >> 32, addend)

            def string(o):
                shndx, value = sym_at[rel[o][:2]]
                if not 0 < shndx < len(secs):
                    raise ValueError(f'an entry of {tab} points outside the file')
                return text(shndx, value + rel[o][2])
            for k in range(count):
                if 12 * k + 4 not in rel:
                    raise ValueError(f'entry {k} of {tab} names no symbol')
                n = string(12 * k + 4)
                if n in self.exports:
                    raise ValueError(f'exports {n} twice')
                self.exports[n] = (struct.unpack_from('<I', d, secs[loaded[crcs]][2] + 4 * k)[0], gpl,
                                   string(12 * k + 8) if 12 * k + 8 in rel else '')
        by_symbol = {}                             # the same from the symbols the build leaves behind
        for n, (sec, at) in crc_at.items():
            if sec not in ('__kcrctab', '__kcrctab_gpl'):
                raise ValueError(f'__crc_{n} lies in {sec}')
            ns = d[ns_at[n]:d.index(b'\0', ns_at[n])].decode() if n in ns_at else ''
            by_symbol[n] = (struct.unpack_from('<I', d, at)[0], sec == '__kcrctab_gpl', ns)
        if by_symbol and by_symbol != self.exports:
            odd = sorted(n for n in by_symbol.keys() | self.exports.keys() if by_symbol.get(n) != self.exports.get(n))
            raise ValueError(f'its export table and its __crc_ symbols do not agree ({" ".join(odd[:4])})')

    def one(self, key):
        return (self.info.get(key) or [''])[0]


def save(title, dirs):
    mods = []
    for top in dirs:
        for p in sorted(Path(top).rglob('*.ko')):
            mods.append(Module(str(p)))
    if not mods:
        sys.exit(f'no *.ko in {" ".join(dirs)}')
    # one driver can lie in two partitions (vendor_boot and vendor_dlkm hold the same 243): count each content once
    seen, unique = set(), []
    for m in mods:
        if (m.name, m.sha256) not in seen:
            seen.add((m.name, m.sha256))
            unique.append(m)
    bad = [m.name for m in unique if not m.has_versions]
    if bad:
        sys.exit(f'drivers without a table of CRCs: {" ".join(bad)}')
    owner = {}
    for m in unique:
        for sym in m.exports:
            if owner.get(sym, m.name) != m.name:
                sys.exit(f'{sym} is exported by {owner[sym]} and by {m.name}')
            owner[sym] = m.name
    needs = {}   # (kind, symbol, crc) -> [all GPL so far, namespaces declared by all of them]
    for m in unique:
        declared = set(m.info.get('import_ns', []))
        gpl = m.one('license') in GPL_OK
        for kind, syms in (('import', m.undefined | ({'module_layout'} & m.versions.keys())), ('weak', m.weak)):
            for sym in syms:
                if sym in owner and owner[sym] != m.name:
                    continue                                    # another driver of the ROM has it
                if sym not in m.versions:
                    sys.exit(f'{m.name} carries no CRC for its import {sym}')
                key = (kind, sym, m.versions[sym])
                if key in needs:
                    needs[key][0] &= gpl
                    needs[key][1] &= declared
                else:
                    needs[key] = [gpl, set(declared)]
    names = sorted({m.name[:-3].replace('-', '_') if not m.one('name') else m.one('name').replace('-', '_') for m in unique})
    magic = sorted({m.one('vermagic') for m in unique})
    digest = hashlib.sha256('\n'.join(f'{m.name} {m.sha256}' for m in sorted(unique, key=lambda m: (m.name, m.sha256))).encode()).hexdigest()
    print(f'# rom-needs: {title}')
    print(f'# {len(names)} drivers, {len(unique)} files read ({len(mods)} with the copies), sha256 of "<name> <sha256>" lines: {digest}')
    for v in magic:
        print(f'# vermagic: {v}')
    print('# made by lineage/build/rom-needs.py save; see its header for what each line means')
    for n in names:
        print(f'module {n}')
    for sym in sorted(owner):
        print(f'export {sym}')
    for (kind, sym, crc), (gpl, ns) in sorted(needs.items(), key=lambda kv: (kv[0][1], kv[0][0], kv[0][2])):
        print(f'{kind} {sym} 0x{crc:08x} {int(gpl)} {",".join(sorted(ns)) or "-"}')


def check(path, out):
    out = Path(out)
    table = kimage.read_symvers(out / 'vmlinux.symvers')
    cfg = kimage.parse_config((out / '.config').read_text())
    lenient = cfg.get('CONFIG_MODULE_ALLOW_MISSING_NAMESPACE_IMPORTS') == 'y'
    builtin = {os.path.basename(line.strip())[:-3].replace('-', '_')
               for line in open(out / 'modules.builtin') if line.strip().endswith('.ko')}
    release = (out / 'include/config/kernel.release').read_text().strip()
    source = re.match(r'[0-9][0-9.]*-g[0-9a-f]{12}', release)
    title, problems, counts = '?', [], {'module': 0, 'export': 0, 'import': 0, 'weak': 0}
    built_for = set()
    for line in open(path):
        line = line.rstrip('\n')
        if line.startswith('# rom-needs: '):
            title = line[len('# rom-needs: '):]
        if line.startswith('# vermagic: '):
            m = re.match(r'[0-9][0-9.]*-g[0-9a-f]{12}', line[len('# vermagic: '):])
            built_for.add(m.group(0) if m else line[len('# vermagic: '):])
        if not line or line.startswith('#'):
            continue
        f = line.split(' ')
        kind = f[0]
        if kind not in counts:
            sys.exit(f'{path}: cannot read the line "{line}"')
        counts[kind] += 1
        if kind == 'module':
            if f[1] in builtin:
                problems.append(f'the driver {f[1]} has the name of code built into this kernel (the loader would take it as loaded already)')
        elif kind == 'export':
            if f[1] in table:
                problems.append(f'the kernel exports {f[1]}, which a driver of the ROM exports itself (that driver would not load)')
        else:
            sym, crc, gpl, ns = f[1], int(f[2], 16), f[3] == '1', set() if f[4] == '-' else set(f[4].split(','))
            if sym not in table:
                if kind == 'import':
                    problems.append(f'the kernel does not export {sym}, which a driver of the ROM needs')
                continue
            k_crc, k_gpl, k_ns = table[sym]
            if k_crc != crc:
                problems.append(f'{sym}: the kernel exports it with CRC {k_crc:08x}, the ROM\'s driver was built for {crc:08x}')
            if k_gpl and not gpl:
                problems.append(f'{sym}: GPL-only in this kernel, but a driver that takes it is not under a GPL-compatible licence')
            if k_ns and k_ns not in ns and not lenient:
                problems.append(f'{sym}: in the namespace {k_ns} here, which not every driver that takes it declares')
    print(f'{title}: {counts["module"]} drivers, {counts["import"]} imports and {counts["weak"]} weak ones from the kernel, '
          f'{counts["export"]} symbols the drivers export; held against the {len(table)} exports of {out}')
    if not source or built_for != {source.group(0)}:
        print(f'FAIL: the drivers on this list were built for the kernel {" ".join(sorted(built_for)) or "(no vermagic line)"}, '
              f'this kernel is {release}: the list says nothing about it')
        return 1
    for p in problems[:40]:
        print(f'FAIL: {p}')
    if len(problems) > 40:
        print(f'FAIL: ... and {len(problems) - 40} more')
    if not counts['module'] or not counts['import']:
        print(f'FAIL: {path} names no drivers or no imports')
        return 1
    print('every driver of this ROM finds what it needs in this kernel' if not problems else f'{len(problems)} problem(s)')
    return 1 if problems else 0


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == 'save':
        save(sys.argv[2], sys.argv[3:])
    elif len(sys.argv) == 4 and sys.argv[1] == 'check':
        sys.exit(check(sys.argv[2], sys.argv[3]))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
