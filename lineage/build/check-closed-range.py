#!/usr/bin/env python3
"""Does the area Samsung's bootloader closes to all devices end before memory the kernel gives away?

  check-closed-range.py <baseline out dir> <modified out dir>

The A55's bootloader (sboot.bin of A556BXXSABYI1, the version LineageOS requires) tells the hypervisor
which part of the kernel no device may read or write. It works the part out from the Image itself:
  from  the load address + the VirtualAddress of .text in the Image's PE header
  to    the load address + the target of the Image's first jump (at offset 0, or 4 behind "MZ")
and the hypervisor rounds both ends inwards to 64 KiB. The load address is always a multiple of
64 KiB, so the rounding is the same wherever the kernel lands. The module exynos-s2mpu, which the ROM
loads, switches the ban on.

In a normal Image the first jump goes to primary_entry, a little way into the init memory, and the
closed part ends exactly where the init memory starts. That matters because the kernel gives its init
memory back for general use after the start: if the closed part reached into it, the storage would
sooner or later be told to put a file there, the hypervisor would refuse, and Android would crash some
time after booting. (Found on this phone in December 2026 with a kernel patched by APatch, whose
patcher moves the first jump behind the kernel's data. KPatch-Next does the same.) An emulator does
not show it: it has neither the bootloader nor the hypervisor.

So: the jump has to go to primary_entry, and primary_entry has to lie less than 64 KiB behind
__init_begin. Checked for both kernels; exit status 1 if it does not hold for either.
"""
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # also under python3 -I
import kimage  # noqa: E402

STEP = 0x10000
SYMBOLS = ("_text", "primary_entry", "__init_begin", "__init_end", "_end")


def first_jump(image):
    """Offset of the target of the Image's first jump, found the way the bootloader does."""
    words = struct.unpack_from("<2I", image)
    at = 0 if words[0] >> 26 == 5 else 4
    word = words[at // 4]
    if word >> 26 != 5:
        raise ValueError("no jump in the first 8 bytes of the Image")
    distance = word & 0x3FFFFFF
    if distance & 0x2000000:                       # a negative distance
        distance -= 0x4000000
    return at + distance * 4


def text_start(image):
    """VirtualAddress of the section .text in the Image's PE header."""
    if image[:2] != b"MZ":
        raise ValueError("the Image has no PE header (CONFIG_EFI off?)")
    pe, = struct.unpack_from("<I", image, 0x3C)
    if image[pe:pe + 4] != b"PE\0\0":
        raise ValueError("the Image has no PE header where its start names one")
    count, = struct.unpack_from("<H", image, pe + 6)
    optional, = struct.unpack_from("<H", image, pe + 20)
    for i in range(count):
        entry = pe + 24 + optional + 40 * i
        if image[entry:entry + 8].rstrip(b"\0") == b".text":
            return struct.unpack_from("<I", image, entry + 12)[0]
    raise ValueError("the PE header names no .text section")


def look(out):
    image = (out / "arch/arm64/boot/Image").read_bytes()
    if image[0x38:0x3C] != b"ARMd":
        raise ValueError("not a raw arm64 Image")
    values = kimage.symbol_values(out / "vmlinux", SYMBOLS)
    missing = [n for n in SYMBOLS if n not in values]
    if missing:
        raise ValueError("vmlinux lacks the symbols " + " ".join(missing))
    at = {n: values[n] - values["_text"] for n in SYMBOLS}
    jump, text = first_jump(image), text_start(image)
    closed_from, closed_to = -(-text // STEP) * STEP, jump // STEP * STEP
    print(f"{out.name}: .text starts at {text:#x}, the first jump goes to {jump:#x}, primary_entry is at {at['primary_entry']:#x}")
    print(f"    closed to devices: {closed_from:#x} up to {closed_to:#x}; given back after the start: "
          f"{at['__init_begin']:#x} up to {at['__init_end']:#x}")
    bad = []
    if jump != at["primary_entry"]:
        bad.append("the first jump does not go to primary_entry (an Image changed after the build?)")
    if closed_to > at["__init_begin"]:
        inside = min(closed_to, at["__init_end"]) - at["__init_begin"]
        bad.append(f"the closed part covers {inside // 1024} KiB of the memory the kernel gives back")
    if not 0 < closed_from < closed_to:
        bad.append("the closed part is empty: this is not the layout the bootloader was read for")
    if not bad:
        print(f"    the closed part ends before it; primary_entry could lie {STEP - 1 - (jump - closed_to)} bytes further back")
    return bad


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    failed = False
    for arg in sys.argv[1:]:
        try:
            bad = look(Path(arg))
        except (OSError, ValueError, struct.error) as e:
            bad = [f"cannot be read: {e}"]
        for line in bad:
            print(f"FAIL: {Path(arg).name}: {line}")
            failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
