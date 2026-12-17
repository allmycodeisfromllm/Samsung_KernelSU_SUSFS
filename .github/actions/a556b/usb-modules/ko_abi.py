#!/usr/bin/env python3
"""Interface check for kernel modules that replace stock ones in vendor_boot (arm64 ELF .ko, Linux 6.1).

A rebuilt module can only stand in for Samsung's if the loader and the other stock modules accept it as
they accept the stock one:
  imports  every symbol it uses has a __versions entry, as in every stock module (the loader refuses a
           module without the section and skips the CRC check of a missing entry), with the CRC the
           stock module had, so the MODVERSIONS check passes against the same providers; so does
           module_layout, which the loader checks against the kernel's struct module. A new import
           (code the option switches on) must come, with the CRC the stock modules see, from a module
           it already depends on (modules.dep loads that one first) or from the kernel itself (the
           first-stage stock modules import it with that CRC). From a namespace it must be one the
           module imports; modpost refuses anything else at build time, and import_ns is compared
  exports  every symbol it still exports has the stock CRC, license and namespace, so the stock modules
           built against it keep loading; an export may only go away if no stock module imports it (a
           rebuilt one only counts if it still uses it), and none may be added (a duplicate export
           makes the load fail)
  layout   .gnu.linkonce.this_module (struct module) has the stock size
  modinfo  name, depends, alias, softdep, import_ns and license are unchanged, so the ramdisk's
           modules.dep, modules.alias and modules.softdep stay valid; vermagic matches after the release
           string (with MODVERSIONS the loader ignores the release)
A failed load in vendor_boot's first stage stops the boot, so the check is strict on purpose.

  ko_abi.py dump <stock dir> <module> [<module> ...] [--scan <dir> ...] [--note <text>] > reference.json
      records the interface and sha256 of the named stock modules (<stock dir>/<module>.ko), so
      dlkm_swap.py can tell their firmware's vendor_boot from others. <stock dir> holds the
      first-stage modules (vendor_boot's dlkm lib/modules), which all load before Android starts, so
      what they import and none of them exports comes from the kernel. Also recorded: for each export,
      the stock modules in <stock dir> and the --scan dirs (vendor_dlkm) that import it; the exports
      of the modules they depend on; and the kernel's CRCs as the first-stage modules import them
  ko_abi.py check <reference.json> <new dir>
      compares <new dir>/<module>.ko with the reference for every module in it; exit 0 = drop-in
      replacement, 1 = not, 2 = usage or file error, or a crash (never a verdict)
Run with python3 -I; standard library only. dlkm_swap.py uses reference() and compare().
"""
import hashlib
import json
import os
import struct
import sys

STRICT_MODINFO = ('name', 'depends', 'alias', 'softdep', 'import_ns', 'license')
LIST_MODINFO = ('alias', 'softdep', 'import_ns')


class Ko:
    def __init__(self, path, data=None):
        self.path = path
        if data is None:
            with open(path, 'rb') as f:
                data = f.read()
        self.b = b = bytes(data)
        if len(b) < 64 or b[:4] != b'\x7fELF' or b[4] != 2 or b[5] != 1:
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
        self._syms = self._exports = self._undefined = None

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
        """name -> [crc, 'gpl' or '', namespace]: the CRC from the __crc_<sym> label in __kcrctab or
        __kcrctab_gpl, the namespace from the __kstrtabns_<sym> string ('' = none, None = not found)"""
        if self._exports is None:
            ns, out = {}, {}
            for name, shndx, value in self.symbols():
                if name.startswith('__kstrtabns_') and 0 < shndx < 0xff00:
                    ns[name[len('__kstrtabns_'):]] = self._str(self.sh[shndx]['off'], value)
            for name, shndx, value in self.symbols():
                if name.startswith('__crc_') and 0 < shndx < 0xff00:
                    sec = self.sh[shndx]
                    crc = struct.unpack_from('<I', self.b, sec['off'] + value)[0]
                    out[name[6:]] = ['%#010x' % crc, 'gpl' if 'gpl' in sec['n'] else '']
            for name, shndx, _value in self.symbols():  # an export without a CRC still counts
                if name.startswith('__ksymtab_') and not name.startswith('__ksymtab_strings') and shndx:
                    out.setdefault(name[len('__ksymtab_'):], [None, ''])
            for sym, v in out.items():
                v.append(ns.get(sym))
            self._exports = out
        return self._exports

    def undefined(self):
        if self._undefined is None:
            self._undefined = frozenset(n for n, shndx, _v in self.symbols() if shndx == 0 and n)
        return self._undefined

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
            'undefined': sorted(self.undefined()),
        }


def load_dir(d):
    """{module name: Ko} for every .ko file in d"""
    if not os.path.isdir(d):
        raise OSError(f'{d}: no such folder')
    return {f[:-3]: Ko(os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith('.ko')}


def depends(iface):
    return [d for d in ','.join(iface['modinfo'].get('depends', [])).split(',') if d]


def fmt(export):
    crc, lic, ns = export
    return (f'(CRC {crc}, {"GPL-only" if lic else "any license"},'
            f' namespace {(ns or "-") if ns is not None else "unknown"})')


def reference(stock, names, scan=None, note=''):
    """The reference for the named modules. stock: {name: Ko} of the first-stage modules (vendor_boot's
    dlkm lib/modules); scan: {name: Ko} of other stock modules that may import from them."""
    scanned = dict(scan or {})
    scanned.update(stock)
    ref = {'note': note, 'scanned_modules': len(scanned), 'modules': {}}
    for n in names:
        if n not in stock:
            raise ValueError(f'{n}.ko is not among the stock modules')
        iface = stock[n].interface()
        iface['sha256'] = hashlib.sha256(stock[n].b).hexdigest()
        iface['importers'] = {sym: sorted(m for m, o in scanned.items() if m != n and sym in o.undefined())
                              for sym in iface['exports']}
        ref['modules'][n] = iface
    # A new import of a rebuilt module (code the option switches on) is only safe from a module it
    # already depends on, or from the kernel: record their CRCs the way the stock modules see them.
    # Only the first-stage modules count for the kernel's: a later one may import from system_dlkm.
    deps = sorted({d for m in ref['modules'].values() for d in depends(m)})
    missing = [d for d in deps if d not in stock]
    if missing:
        raise ValueError('depended on, but not among the stock modules: ' + ' '.join(missing))
    ref['providers'] = {d: stock[d].exports() for d in deps}
    exported = {s for o in stock.values() for s in o.exports()}
    kernel, clash = {}, set()
    for o in stock.values():
        for s, crc in o.imports().items():
            if s not in exported and kernel.setdefault(s, crc) != crc:
                clash.add(s)
    ref['kernel'] = {s: crc for s, crc in kernel.items() if s not in clash}
    if clash:
        ref['kernel_crc_disagreements'] = sorted(clash)
    return ref


def compare(ref, new):
    """Check the rebuilt modules (new: {name: Ko}) against a reference. Returns the report lines and
    the number of modules that are not drop-in replacements (a missing one counts)."""
    providers, kernel = ref.get('providers', {}), ref.get('kernel', {})
    # on the phone the rebuilt modules take the place of the stock ones among providers and importers
    rebuilt = {n: new[n] for n in ref['modules'] if n in new}
    lines, failed = [], 0
    for n, want in sorted(ref['modules'].items()):
        if n not in rebuilt:
            lines.append(f'== {n}.ko: MISSING')
            failed += 1
            continue
        ko = rebuilt[n]
        got = ko.interface()
        bad, note = [], []
        if got['vermagic_flags'] != want['vermagic_flags']:
            bad.append(f'vermagic flags "{got["vermagic_flags"]}", stock "{want["vermagic_flags"]}"')
        if got['this_module_size'] != want['this_module_size']:
            bad.append(f'struct module size {got["this_module_size"]}, stock {want["this_module_size"]}')
        for k in STRICT_MODINFO:
            if got['modinfo'].get(k, []) != want['modinfo'].get(k, []):
                bad.append(f'modinfo {k} {got["modinfo"].get(k)}, stock {want["modinfo"].get(k)}')
        gi, wi, used = got['imports'], want['imports'], ko.undefined()
        for s in sorted(set(gi) & set(wi)):
            if gi[s] != wi[s]:
                bad.append(f'import {s} CRC {gi[s]}, stock {wi[s]}')
        if 'module_layout' in wi and 'module_layout' not in gi:
            bad.append('no module_layout entry, so the loader would not check the struct module layout')
        import_ns = set(got['modinfo'].get('import_ns', []))
        for s in sorted(set(gi) - set(wi)):
            src, why = None, ('no module it depends on offers it with this CRC, and no first-stage stock module'
                              ' imports it from the kernel with this CRC')
            for d in depends(want):
                e = (rebuilt[d].exports() if d in rebuilt else providers.get(d, {})).get(s)
                if e and e[0] == gi[s]:
                    if not e[2] or e[2] in import_ns:
                        src = d
                        break
                    why = f'{d} offers it in namespace {e[2]}, which the module does not import'
            if src is None and kernel.get(s) == gi[s]:
                src = 'the kernel'
            if src:
                note.append(f'new import {s} {gi[s]} from {src}, the CRC the stock modules use')
            else:
                bad.append(f'new import {s} {gi[s]}: {why}')
        unversioned = sorted(used - set(gi))
        if unversioned and '__versions' not in ko.by:
            bad.append('no __versions section: the loader refuses a module without one')
        elif unversioned:
            bad.append(f'{len(unversioned)} symbol(s) used without a __versions entry, so the loader would not'
                       ' check their CRC: ' + ' '.join(unversioned[:8]) + (' ...' if len(unversioned) > 8 else ''))
        dropped = sorted(set(wi) - set(gi) - used - {'module_layout'})
        if dropped:
            note.append('no longer imports ' + ' '.join(dropped))
        ge, we = got['exports'], want['exports']
        for s in sorted(set(ge) & set(we)):
            if ge[s] != we[s]:
                bad.append(f'export {s} {fmt(ge[s])}, stock {fmt(we[s])}')
        for s in sorted(set(ge) - set(we)):
            bad.append(f'new export {s}')
        for s in sorted(set(we) - set(ge)):
            # a rebuilt importer that no longer uses the symbol does not count
            users = [m for m in want['importers'].get(s, []) if not (m in rebuilt and s not in rebuilt[m].undefined())]
            if users:
                bad.append(f'export {s} removed, but imported by {", ".join(users)}')
            else:
                note.append(f'export {s} removed (no stock module imports it)')
        same_i = sum(1 for s in set(gi) & set(wi) if gi[s] == wi[s])
        same_e = sum(1 for s in set(ge) & set(we) if ge[s] == we[s])
        lines.append(f'== {n}.ko: imports {same_i}/{len(wi)} stock CRCs, exports {same_e}/{len(we)} as stock,'
                     f' struct module {got["this_module_size"]}, depends {",".join(depends(got)) or "-"}')
        lines += ['   note: ' + x for x in note] + ['   FAIL: ' + x for x in bad]
        failed += bool(bad)
    total = len(ref['modules'])
    lines.append(f'RESULT: {"PASS" if not failed else "FAIL"} - {total - failed} of {total} modules are drop-in'
                 ' replacements for the stock ones')
    return lines, failed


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
    if len(pos) < 2 or key:
        print(__doc__, file=sys.stderr)
        return 2
    scan = {}
    for d in opts['--scan']:
        for n, k in load_dir(d).items():
            scan.setdefault(n, k)
    ref = reference(load_dir(pos[0]), pos[1:], scan, ' '.join(opts['--note']))
    json.dump(ref, sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


def check(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[0]) as f:
        ref = json.load(f)
    lines, failed = compare(ref, load_dir(argv[1]))
    print(f'reference: {os.path.basename(argv[0])} ({ref.get("note", "")})')
    print('\n'.join(lines))
    return 1 if failed else 0


def main(argv):
    try:
        if len(argv) > 1 and argv[1] == 'dump':
            return dump(argv[2:])
        if len(argv) > 1 and argv[1] == 'check':
            return check(argv[2:])
    except Exception as e:  # a crash must never read as a verdict (exit 1)
        print(f'ko_abi.py could not run: {e!r}', file=sys.stderr)
        return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
