#!/usr/bin/env python3
"""Interface check for kernel modules that replace stock ones in vendor_boot (arm64 ELF .ko, Linux 6.1).

A rebuilt module can only stand in for Samsung's if neither the loader nor the other stock modules can
tell the difference:
  imports  every symbol it imports (__versions) has the CRC the stock module had, so the MODVERSIONS
           check passes against the same providers; nothing new is imported
  exports  every symbol it still exports has the stock CRC and license, so the stock modules built
           against it keep loading; an export may only go away if no stock module imports it, and none
           may be added (a duplicate export makes the load fail)
  layout   .gnu.linkonce.this_module (struct module) has the stock size
  modinfo  name, depends, alias, softdep, import_ns and license are unchanged, so the ramdisk's
           modules.dep, modules.alias and modules.softdep stay valid; vermagic matches after the release
           string (with MODVERSIONS the loader ignores the release)
A failed load in vendor_boot's first stage stops the boot, so the check is strict on purpose.

  ko_abi.py dump <stock dir> <module> [<module> ...] [--scan <dir> ...] [--note <text>] > reference.json
      records the interface of the named stock modules (<stock dir>/<module>.ko) and, for each of their
      exports, the stock modules in <stock dir> and every --scan dir that import it
  ko_abi.py check <reference.json> <new dir>
      compares <new dir>/<module>.ko with the reference for every module in it; exit 0 = drop-in
      replacement, 1 = not, 2 = usage or file error
Run with python3 -I; standard library only.
"""
import json
import os
import struct
import sys

STRICT_MODINFO = ('name', 'depends', 'alias', 'softdep', 'import_ns', 'license')
LIST_MODINFO = ('alias', 'softdep', 'import_ns')


class Ko:
    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            self.b = f.read()
        b = self.b
        if b[:4] != b'\x7fELF' or b[4] != 2 or b[5] != 1:
            raise ValueError(f'{path}: not a little-endian ELF64 file')
        (shoff,) = struct.unpack_from('<Q', b, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', b, 0x3A)
        self.sh = []
        for i in range(shnum):
            name, typ, _flags, _addr, off, size, link, _info, _align, _entsize = struct.unpack_from(
                '<IIQQQQIIQQ', b, shoff + i * shentsize)
            self.sh.append({'name': name, 'type': typ, 'off': off, 'size': size, 'link': link})
        for s in self.sh:
            s['n'] = self._str(self.sh[shstrndx]['off'], s['name'])
        self.by = {s['n']: s for s in self.sh}
        self._syms = None

    def _str(self, base, idx):
        end = self.b.index(b'\0', base + idx)
        return self.b[base + idx:end].decode('latin-1')

    def _data(self, name):
        s = self.by.get(name)
        return b'' if s is None else self.b[s['off']:s['off'] + s['size']]

    def symbols(self):
        if self._syms is None:
            st = next(s for s in self.sh if s['type'] == 2)  # SHT_SYMTAB
            strtab = self.sh[st['link']]['off']
            self._syms = []
            for i in range(st['size'] // 24):
                name, _info, _other, shndx, value, _size = struct.unpack_from('<IBBHQQ', self.b, st['off'] + i * 24)
                self._syms.append((self._str(strtab, name), shndx, value))
        return self._syms

    def imports(self):
        """__versions: struct modversion_info {unsigned long crc; char name[56];}"""
        d, out = self._data('__versions'), {}
        for o in range(0, len(d) - 63, 64):
            name = d[o + 8:o + 64].split(b'\0', 1)[0].decode()
            out[name] = '%#010x' % (struct.unpack_from('<Q', d, o)[0] & 0xffffffff)
        return out

    def exports(self):
        """name -> [crc, 'gpl' or ''] from the __crc_<sym> labels in __kcrctab / __kcrctab_gpl"""
        out = {}
        for name, shndx, value in self.symbols():
            if name.startswith('__crc_') and 0 < shndx < 0xff00:
                sec = self.sh[shndx]
                crc = struct.unpack_from('<I', self.b, sec['off'] + value)[0]
                out[name[6:]] = ['%#010x' % crc, 'gpl' if 'gpl' in sec['n'] else '']
        for name, shndx, _value in self.symbols():  # an export without a CRC still counts
            if name.startswith('__ksymtab_') and not name.startswith('__ksymtab_strings') and shndx:
                out.setdefault(name[len('__ksymtab_'):], [None, ''])
        return out

    def undefined(self):
        return sorted({n for n, shndx, _v in self.symbols() if shndx == 0 and n})

    def modinfo(self):
        out = {}
        for item in self._data('.modinfo').split(b'\0'):
            if b'=' in item:
                k, v = item.decode('latin-1').split('=', 1)
                out.setdefault(k, []).append(v)
        return out

    def interface(self):
        mi = self.modinfo()
        vm = (mi.get('vermagic') or [''])[0]
        info = {k: sorted(mi.get(k, [])) if k in LIST_MODINFO else mi.get(k, []) for k in STRICT_MODINFO}
        s = self.by.get('.gnu.linkonce.this_module')
        return {
            'this_module_size': None if s is None else s['size'],
            'vermagic_flags': vm.split(' ', 1)[1] if ' ' in vm else vm,
            'modinfo': info,
            'imports': self.imports(),
            'exports': self.exports(),
            'undefined': self.undefined(),
        }


def kos(d):
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith('.ko'))


def dump(argv):
    opts = {'--scan': [], '--note': []}
    pos, key = [], None
    for a in argv:
        if a in opts:
            key = a
        elif key:
            opts[key].append(a)
            key = None
        else:
            pos.append(a)
    if len(pos) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    stock_dir, names = pos[0], pos[1:]
    scanned = {}
    for d in [stock_dir] + opts['--scan']:
        for p in kos(d):
            scanned.setdefault(os.path.basename(p)[:-3], Ko(p))
    ref = {'note': ' '.join(opts['--note']), 'scanned_modules': len(scanned), 'modules': {}}
    for n in names:
        k = Ko(os.path.join(stock_dir, n + '.ko'))
        iface = k.interface()
        iface['importers'] = {
            sym: sorted(m for m, o in scanned.items() if m != n and sym in o.undefined())
            for sym in iface['exports']}
        ref['modules'][n] = iface
    json.dump(ref, sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


def check(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.isdir(argv[1]):
        raise OSError(f'{argv[1]}: no such folder')
    with open(argv[0]) as f:
        ref = json.load(f)
    print(f'reference: {os.path.basename(argv[0])} ({ref.get("note", "")})')
    failed = 0
    for n, want in sorted(ref['modules'].items()):
        path = os.path.join(argv[1], n + '.ko')
        bad, note = [], []
        if not os.path.isfile(path):
            print(f'== {n}.ko: MISSING')
            failed += 1
            continue
        got = Ko(path).interface()
        if got['vermagic_flags'] != want['vermagic_flags']:
            bad.append(f'vermagic flags "{got["vermagic_flags"]}", stock "{want["vermagic_flags"]}"')
        if got['this_module_size'] != want['this_module_size']:
            bad.append(f'struct module size {got["this_module_size"]}, stock {want["this_module_size"]}')
        for k in STRICT_MODINFO:
            if got['modinfo'].get(k, []) != want['modinfo'].get(k, []):
                bad.append(f'modinfo {k} {got["modinfo"].get(k)}, stock {want["modinfo"].get(k)}')
        gi, wi = got['imports'], want['imports']
        for s in sorted(set(gi) & set(wi)):
            if gi[s] != wi[s]:
                bad.append(f'import {s} CRC {gi[s]}, stock {wi[s]}')
        for s in sorted(set(gi) - set(wi)):
            bad.append(f'new import {s} {gi[s]}')
        dropped = sorted(set(wi) - set(gi))
        if dropped:
            note.append('no longer imports ' + ' '.join(dropped))
        for s in sorted(set(got['undefined']) - set(want['undefined']) - set(gi)):
            bad.append(f'new undefined symbol without a CRC: {s}')
        ge, we = got['exports'], want['exports']
        for s in sorted(set(ge) & set(we)):
            if ge[s] != we[s]:
                bad.append(f'export {s} {ge[s]}, stock {we[s]}')
        for s in sorted(set(ge) - set(we)):
            bad.append(f'new export {s}')
        for s in sorted(set(we) - set(ge)):
            users = want['importers'].get(s, [])
            if users:
                bad.append(f'export {s} removed, but imported by {", ".join(users)}')
            else:
                note.append(f'export {s} removed (no stock module imports it)')
        same_i = sum(1 for s in set(gi) & set(wi) if gi[s] == wi[s])
        same_e = sum(1 for s in set(ge) & set(we) if ge[s] == we[s])
        print(f'== {n}.ko: imports {same_i}/{len(wi)} stock CRCs, exports {same_e}/{len(we)} stock CRCs,'
              f' struct module {got["this_module_size"]}, depends {",".join(got["modinfo"].get("depends", [])) or "-"}')
        for x in note:
            print('   note: ' + x)
        for x in bad:
            print('   FAIL: ' + x)
        failed += bool(bad)
    total = len(ref['modules'])
    print(f'RESULT: {"PASS" if not failed else "FAIL"} - {total - failed} of {total} modules are drop-in'
          ' replacements for the stock ones')
    return 1 if failed else 0


def main(argv):
    try:
        if len(argv) > 1 and argv[1] == 'dump':
            return dump(argv[2:])
        if len(argv) > 1 and argv[1] == 'check':
            return check(argv[2:])
    except (OSError, ValueError, KeyError, StopIteration) as e:
        print(f'error: {e}', file=sys.stderr)
        return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
