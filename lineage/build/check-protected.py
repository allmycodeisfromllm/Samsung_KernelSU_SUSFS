#!/usr/bin/env python3
"""The two symbol lists that govern unsigned modules (android/abi_gki_*, kernel/module/gki_module.c).

  check-protected.py <baseline out dir> <modified out dir>

LineageOS signs its GKI modules with a key made for one build, so a rebuilt kernel sees them as
unsigned. An unsigned module may not export a "protected" symbol, and may use only "unprotected"
symbols of signed modules. So the modified kernel must have
  1. no protected symbol at all: none in the generated list, and none compiled in (the array
     gki_protected_exports_symbols in vmlinux takes 0 bytes);
  2. the baseline's list of unprotected symbols: same generated list, same array size in vmlinux.
Exit status 1 otherwise.
"""
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # also under python3 -I
import kimage  # noqa: E402

PROTECTED = "include/generated/gki_module_protected_exports.h"
UNPROTECTED = "include/generated/gki_module_unprotected.h"


def names(path):
    return len(re.findall(r'"[^"\n]*"', path.read_text())) if path.is_file() else None


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    base, mod = Path(sys.argv[1]), Path(sys.argv[2])
    arrays = ("gki_protected_exports_symbols", "gki_unprotected_symbols")
    b, m = kimage.symbol_sizes(base / "vmlinux", arrays), kimage.symbol_sizes(mod / "vmlinux", arrays)
    bad = []

    listed, compiled = names(mod / PROTECTED), m.get(arrays[0])
    print(f"protected symbols: {listed if listed is not None else 'no generated list'} listed, "
          f"{compiled if compiled is not None else 'no such array'} bytes of names in the kernel "
          f"(baseline: {names(base / PROTECTED)} listed, {b.get(arrays[0])} bytes)")
    if listed != 0 or compiled != 0:
        bad.append("the modified kernel still protects exports: the ROM's GKI modules (rfkill, bluetooth ...) would be refused")

    same = (base / UNPROTECTED).is_file() and (mod / UNPROTECTED).is_file() \
        and (base / UNPROTECTED).read_bytes() == (mod / UNPROTECTED).read_bytes()
    print(f"unprotected symbols: generated lists {'identical' if same else 'DIFFERENT or missing'} "
          f"({names(mod / UNPROTECTED)} names); in the kernels {b.get(arrays[1])} and {m.get(arrays[1])} bytes")
    if not same or b.get(arrays[1]) is None or b.get(arrays[1]) != m.get(arrays[1]):
        bad.append("the list of symbols unsigned modules may use differs from the baseline's")

    for line in bad:
        print(f"FAIL: {line}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
