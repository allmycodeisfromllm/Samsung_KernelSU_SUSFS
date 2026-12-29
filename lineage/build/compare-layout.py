#!/usr/bin/env python3
"""Which type layouts differ between two kernels?  (what module CRCs may not show)

  compare-layout.py <baseline vmlinux> <modified vmlinux> [--expect FILE] [--show NAME ...]

Reads the .BTF section of both kernels directly and compares every struct, union, enum and typedef
of the baseline with the modified kernel: its size and, per member, name, bit offset, bit-field
width and type. Pointers, embedded types and typedefs are referred to by name (their own entry
shows a change), anonymous structs and unions are expanded in place, function pointers carry their
parameter types, anonymous enums go by their first value. Several definitions may share one name
(file-local structs); all of them are compared, and a further definition of a baseline name counts
as a change too.

Each change is printed with a digest of the definitions that went away and the ones that came
instead, so "the same type changed, but differently" is a different digest.

--expect FILE  the reviewed changes, one per line: "<kind> <name> <digest>  # reason". With this
               option the exit status is 1 unless every change is exactly a listed one.
--show NAME    print the member-level difference of the named types ("task_struct" or "struct task_struct").

A type that changed but is never touched by a prebuilt module does not matter; one that changed and
is used by modules without a CRC change is the dangerous case, so every change needs a look.

Limits: the kernel's type data has one entry per distinct definition, not per source file. If two
files each have their own struct of the same name and the two exchange their definitions, nothing
differs here. Types a module shares with the kernel come from header files, which
compare-headers.py covers. A type no compiled code uses, a macro and the body of an inline function
are not in the type data at all.
"""
import difflib
import hashlib
import mmap
import struct
import sys
from collections import Counter

(INT, PTR, ARRAY, STRUCT, UNION, ENUM, FWD, TYPEDEF, VOLATILE, CONST, RESTRICT, FUNC, FUNC_PROTO,
 VAR, DATASEC, FLOAT, DECL_TAG, TYPE_TAG, ENUM64) = range(1, 20)
QUALIFIER = {VOLATILE: "volatile", CONST: "const", RESTRICT: "restrict"}


def btf_section(path):
    """The raw .BTF section of an ELF64 little-endian file."""
    with open(path, "rb") as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    if mm[:4] != b"\x7fELF" or mm[4] != 2 or mm[5] != 1:
        sys.exit(f"{path}: not a 64-bit little-endian ELF file")
    shoff, = struct.unpack_from("<Q", mm, 0x28)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", mm, 0x3A)

    def section(i):
        name, _type, _flags, _addr, off, size, link = struct.unpack_from("<IIQQQQI", mm, shoff + i * shentsize)
        return name, off, size, link

    if shnum == 0:                      # more than 0xff00 sections: the real count is in section 0
        shnum = section(0)[2]
    if shstrndx == 0xFFFF:
        shstrndx = section(0)[3]
    _, stroff, strsize, _ = section(shstrndx)
    names = mm[stroff:stroff + strsize]
    for i in range(shnum):
        name, off, size, _ = section(i)
        if names[name:names.index(b"\0", name)] == b".BTF":
            return mm[off:off + size]
    sys.exit(f"{path}: no .BTF section (CONFIG_DEBUG_INFO_BTF is needed)")


class Btf:
    def __init__(self, path):
        blob = btf_section(path)
        magic, _ver, _flags, hdr_len, type_off, type_len, str_off, str_len = struct.unpack_from("<HBBIIIII", blob, 0)
        if magic != 0xEB9F:
            sys.exit(f"{path}: bad BTF magic {magic:#x}")
        self.strs = blob[hdr_len + str_off:hdr_len + str_off + str_len]
        self.types = [None]             # id 0 is void
        p, end = hdr_len + type_off, hdr_len + type_off + type_len
        while p < end:
            name_off, info, size = struct.unpack_from("<III", blob, p)
            p += 12
            kind, vlen, kflag = (info >> 24) & 0x1F, info & 0xFFFF, info >> 31
            t = {"kind": kind, "name": self.str(name_off), "size": size, "kflag": kflag}
            if kind == INT:
                t["enc"], = struct.unpack_from("<I", blob, p)
                p += 4
            elif kind == ARRAY:
                t["elem"], _index, t["nelems"] = struct.unpack_from("<III", blob, p)
                p += 12
            elif kind in (STRUCT, UNION):
                t["members"] = [struct.unpack_from("<III", blob, p + 12 * i) for i in range(vlen)]
                p += 12 * vlen
            elif kind == ENUM:
                fmt = "<Ii" if kflag else "<II"
                t["values"] = [struct.unpack_from(fmt, blob, p + 8 * i) for i in range(vlen)]
                p += 8 * vlen
            elif kind == ENUM64:
                raw = [struct.unpack_from("<III", blob, p + 12 * i) for i in range(vlen)]
                t["values"] = [(n, lo | hi << 32) for n, lo, hi in raw]
                p += 12 * vlen
            elif kind == FUNC_PROTO:
                t["params"] = [struct.unpack_from("<II", blob, p + 8 * i)[1] for i in range(vlen)]
                p += 8 * vlen
            elif kind in (VAR, DECL_TAG):
                p += 4
            elif kind == DATASEC:
                p += 12 * vlen
            elif kind not in (PTR, FWD, TYPEDEF, VOLATILE, CONST, RESTRICT, FUNC, FLOAT, TYPE_TAG):
                sys.exit(f"{path}: BTF kind {kind} is not known to this script")
            self.types.append(t)
        self.memo, self.busy = {}, set()

    def str(self, off):
        return self.strs[off:self.strs.index(b"\0", off)].decode() if off else ""

    def ref(self, tid):
        """How a member's type is written: named types by name, anonymous ones expanded."""
        if tid == 0:
            return "void"
        if tid in self.memo:
            return self.memo[tid]
        if tid in self.busy:
            return "<cycle>"
        self.busy.add(tid)
        t = self.types[tid]
        k, name = t["kind"], t["name"]
        if k == INT:
            r = f"{name}/{t['size']}/{t['enc'] & 0xFF}bit/enc{t['enc'] >> 24}"
        elif k == FLOAT:
            r = f"{name}/{t['size']}"
        elif k == PTR:
            r = "*" + self.ref(t["size"])
        elif k == ARRAY:
            r = f"{self.ref(t['elem'])}[{t['nelems']}]"
        elif k in (STRUCT, UNION):
            kw = "struct" if k == STRUCT else "union"
            r = f"{kw} {name}" if name else f"{kw} {{{'; '.join(self.layout(tid))}}}"
        elif k in (ENUM, ENUM64):
            r = f"enum {name}" if name else f"enum {{{'; '.join(self.layout(tid))}}}"
        elif k == FWD:
            r = ("union " if t["kflag"] else "struct ") + name
        elif k == TYPEDEF:
            r = name
        elif k in QUALIFIER:
            r = f"{QUALIFIER[k]} {self.ref(t['size'])}"
        elif k == TYPE_TAG:
            r = f"tag:{name} {self.ref(t['size'])}"
        elif k == FUNC_PROTO:
            r = f"fn({', '.join(self.ref(p) for p in t['params'])}) -> {self.ref(t['size'])}"
        else:
            r = f"kind{k} {name}"
        self.busy.discard(tid)
        self.memo[tid] = r
        return r

    def layout(self, tid):
        """One line per layout fact of a struct, union or enum; the first line is its size."""
        t = self.types[tid]
        lines = [f"size {t['size']}"]
        if t["kind"] in (STRUCT, UNION):
            for name_off, mtype, off in t["members"]:
                bits = off >> 24 if t["kflag"] else 0
                bit = off & 0xFFFFFF if t["kflag"] else off
                where = f"+{bit // 8}" + (f".{bit % 8}" if bit % 8 else "")
                lines.append(f"{where} {self.str(name_off) or '(anonymous)'}{f' :{bits}' if bits else ''}  {self.ref(mtype)}")
        else:
            lines += [f"{self.str(n)} = {v}" for n, v in t["values"]]
        return lines

    def entities(self):
        """{"struct x": {definition, ...}} for every named struct, union, enum and typedef, and for
        every anonymous enum under the name of its first value."""
        out = {}
        for tid in range(1, len(self.types)):
            t = self.types[tid]
            k, name = t["kind"], t["name"]
            if k in (STRUCT, UNION) and name:
                key, body = ("struct " if k == STRUCT else "union ") + name, tuple(self.layout(tid))
            elif k in (ENUM, ENUM64):
                first = self.str(t["values"][0][0]) if t["values"] else "empty"
                key, body = "enum " + (name or f"(anonymous:{first})"), tuple(self.layout(tid))
            elif k == TYPEDEF and name:
                key, body = "typedef " + name, (self.ref(t["size"]),)
            else:
                continue
            out.setdefault(key, set()).add(body)
        return out


def sizes(defs):
    got = sorted({d[0][5:] for d in defs if d and d[0].startswith("size ")})
    return "/".join(got) if got else "-"


def digest(before, after):
    """Names one particular change: the definitions that went away and the ones that came instead."""
    h = hashlib.sha256()
    for part in (before, after):
        for body in part:
            h.update("\n".join(body).encode() + b"\0")
        h.update(b"\1")
    return h.hexdigest()[:16]


def read_reviewed(path):
    """{"struct x": digest} from lines "<name> <digest>  # why"."""
    reviewed = {}
    with open(path) as f:
        for n, line in enumerate(f, 1):
            words = line.split("#")[0].split()
            if not words:
                continue
            if len(words) < 3 or not all(c in "0123456789abcdef" for c in words[-1]) or len(words[-1]) != 16:
                sys.exit(f"{path}:{n}: expected '<kind> <name> <16 hex digits>  # reason'")
            reviewed[" ".join(words[:-1])] = words[-1]
    return reviewed


def main():
    args = sys.argv[1:]
    show, reviewed = [], None
    if "--expect" in args:              # first: its value must not be taken for a --show name
        i = args.index("--expect")
        if i + 1 >= len(args):
            sys.exit(__doc__)
        reviewed = read_reviewed(args[i + 1])
        args = args[:i] + args[i + 2:]
    if "--show" in args:
        i = args.index("--show")
        show, args = args[i + 1:], args[:i]
    if len(args) != 2:
        sys.exit(__doc__)
    base, mod = Btf(args[0]).entities(), Btf(args[1]).entities()
    none = set()
    change = {}                         # name -> (definitions only the baseline has, only the modified has)
    for n in sorted(base):
        before, after = sorted(base[n] - mod.get(n, none)), sorted(mod.get(n, none) - base[n])
        if before or after:
            change[n] = (before, after)
    new = sorted(mod.keys() - base.keys())
    kinds = Counter(n.split()[0] for n in base)
    print(f"baseline types: {len(base)} ({', '.join(f'{c} {k}s' for k, c in sorted(kinds.items()))}); "
          f"changed: {len(change)}, only in modified: {len(new)}")
    for n, (before, after) in change.items():
        tag = f"  [{digest(before, after)}]"
        if n not in mod:
            print(f"  {n}: gone{tag}")
        elif not before:
            print(f"  {n}: another definition of this name appeared, the baseline's are intact{tag}")
        elif n.startswith("typedef "):
            print(f"  {n}: {before[0][0]} -> {after[0][0] if after else '-'}{tag}")
        else:
            same = " (same size, members or values changed)" if after and sizes(before) == sizes(after) else ""
            print(f"  {n}: size {sizes(before)} -> {sizes(after) if after else 'no such definition any more'}{same}{tag}")
    if new:
        print("only in modified: " + ", ".join(new[:200]) + (" ..." if len(new) > 200 else ""))
    for n in show:
        key = n if n in base or n in mod else next((f"{k} {n}" for k in ("struct", "union", "enum", "typedef")
                                                    if f"{k} {n}" in base or f"{k} {n}" in mod), n)
        before, after = change.get(key, ([], []))
        print(f"\n--- {key}")
        if key not in change:
            print("identical" if key in base else "not in the baseline")
        for i in range(max(len(before), len(after))):
            old = list(before[i]) if i < len(before) else []
            cur = list(after[i]) if i < len(after) else []
            for line in difflib.unified_diff(old, cur, "baseline", "modified", lineterm="", n=1):
                print(line)
    if reviewed is not None:
        bad = False
        for n, (before, after) in change.items():
            d = digest(before, after)
            if n not in reviewed:
                print(f"NOT REVIEWED: {n} {d}")
                bad = True
            elif reviewed[n] != d:
                print(f"CHANGED IN ANOTHER WAY than the reviewed one: {n} is now {d}, reviewed was {reviewed[n]}")
                bad = True
        unused = sorted(set(reviewed) - set(change))
        if unused:
            print("on the reviewed list but unchanged in this kernel: " + ", ".join(unused))
        if bad:
            sys.exit(1)
        print("every change is exactly a reviewed one")


if __name__ == "__main__":
    main()
