#!/usr/bin/env python3
"""Swap kernel modules inside the dlkm ramdisk of a vendor_boot image (header v4, SM-A556B).

    python3 -I dlkm_swap.py IMAGE MODULES_DIR OUTPUT [--firmware NAME] [--scan DIR ...]

Every MODULES_DIR/<name>.ko replaces lib/modules/<name>.ko in the dlkm fragment; it must already be
there exactly once. Two checks come first, and anything but a pass stops it:
  firmware  the modules are for the firmware named in MODULES_DIR/README.txt (written by collect.sh)
            or by --firmware; IMAGE must be that firmware's vendor_boot: each module it replaces must
            be the stock one, by its sha256 in stock-<firmware>.json next to this file. So modules
            built for one firmware cannot go into another's vendor_boot, nor into an image whose
            modules were changed before (start from the unchanged image)
  modules   ko_abi.py (next to this file) checks them against the image's own modules: each against
            the one it replaces, the rest of the dlkm ramdisk (and every --scan DIR, e.g. the modules
            of vendor_dlkm) as their importers and for the kernel's CRCs

Nothing else changes: the other fragments (platform, recovery), dtb and bootconfig are copied byte
for byte, the header and the fragment table only get the new sizes and offsets, and the dlkm archive
keeps every other entry, the order, modes, owners and times. modules.dep, .alias, .load and .softdep
stay as they are, which the checks above make safe. The result is re-read and compared with IMAGE
before anything is written; the output is zero-padded to the partition size, 64 MiB. Samsung's
signature and the AVB footer behind the image are not copied (the bootloader is unlocked and vbmeta
verification is off). OUTPUT must not exist yet. Needs the lz4 command (legacy format, like
Samsung's and the TWRP project's ramdisks). Exit 0 = written, 1 = refused, 2 = usage or file error;
nothing is written unless it exits 0.
"""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ in the builder checkout
sys.path.insert(0, HERE)        # python3 -I leaves this folder out
import ko_abi  # noqa: E402

PARTITION_SIZE = 64 * 1048576   # vendor_boot of the SM-A556B
MAGIC = b"VNDRBOOT"
HEADER_SIZE = 2128
ENTRY_SIZE = 108
DLKM = 3
LZ4_LEGACY = b"\x02\x21\x4c\x18"
TYPES = {1: "platform", 2: "recovery", 3: "dlkm"}


class SwapError(Exception):
    pass


def up(n, a):
    return (n + a - 1) // a * a


def parse(image):
    if image[:8] != MAGIC or len(image) < HEADER_SIZE:
        raise SwapError("not a vendor_boot image")
    version, page = struct.unpack_from("<II", image, 8)
    ramdisk_size, = struct.unpack_from("<I", image, 24)
    header_size, dtb_size = struct.unpack_from("<II", image, 2096)
    table_size, entries, entry_size, bootconfig_size = struct.unpack_from("<IIII", image, 2112)
    if version != 4 or header_size != HEADER_SIZE or entry_size != ENTRY_SIZE or table_size != entries * ENTRY_SIZE:
        raise SwapError("unsupported vendor_boot header")
    pos, starts = up(HEADER_SIZE, page), []
    for size in (ramdisk_size, dtb_size, table_size, bootconfig_size):
        starts.append(pos)
        pos += up(size, page)
    rd, dtb, table, bc = starts
    if pos > len(image):
        raise SwapError("the image is cut off")
    frags, expected = [], 0
    for i in range(entries):
        entry = image[table + i * ENTRY_SIZE:table + (i + 1) * ENTRY_SIZE]
        size, offset, kind = struct.unpack_from("<III", entry)
        if offset != expected:
            raise SwapError("fragment %d does not follow the one before" % i)
        expected += size
        frags.append({"type": kind, "entry": entry, "data": image[rd + offset:rd + offset + size]})
    if expected != ramdisk_size:
        raise SwapError("the fragment table does not cover the ramdisk section")
    return {"header": image[:HEADER_SIZE], "page": page, "frags": frags,
            "dtb": image[dtb:dtb + dtb_size], "bootconfig": image[bc:bc + bootconfig_size], "end": pos}


def build(vb, frags):
    ramdisks, table = b"", b""
    for f in frags:
        table += struct.pack("<II", len(f["data"]), len(ramdisks)) + f["entry"][8:]
        ramdisks += f["data"]
    header = bytearray(vb["header"])
    struct.pack_into("<I", header, 24, len(ramdisks))
    return b"".join(p + bytes(up(len(p), vb["page"]) - len(p))
                    for p in (bytes(header), ramdisks, vb["dtb"], table, vb["bootconfig"]))


def lz4(args, data):
    run = subprocess.run(["lz4"] + args, input=data, capture_output=True, check=False)
    if run.returncode or not run.stdout:
        raise SwapError("lz4 %s failed: %s" % (" ".join(args), run.stderr.decode(errors="replace").strip()))
    return run.stdout


def cpio_entries(archive):
    """[(name, fields, data, raw)] of a newc archive up to and including TRAILER!!!, and the end offset."""
    out, pos = [], 0
    while True:
        try:
            if archive[pos:pos + 6] != b"070701":
                raise ValueError("no newc header")
            fields = [int(archive[pos + 6 + 8 * i:pos + 14 + 8 * i], 16) for i in range(13)]
            size, namesize = fields[6], fields[11]
            name = archive[pos + 110:pos + 110 + namesize - 1].decode()
        except ValueError as e:              # UnicodeDecodeError is a ValueError too
            raise SwapError("damaged cpio archive at offset %d (%s)" % (pos, e)) from None
        start = up(pos + 110 + namesize, 4)
        end = up(start + size, 4)
        out.append((name, fields, archive[start:start + size], archive[pos:end]))
        pos = end
        if name == "TRAILER!!!":
            return out, pos


def cpio_entry(name, fields, data):
    # lowercase hex like Android's own archives, so an unchanged entry comes out byte-identical
    raw = b"070701" + b"".join(b"%08x" % v for v in fields) + name.encode() + b"\0"
    raw += bytes(up(len(raw), 4) - len(raw)) + data
    return raw + bytes(up(len(raw), 4) - len(raw))


def norm(name):
    return "/".join(p for p in name.split("/") if p not in ("", "."))


def read_dlkm(vb):
    dlkm = [f for f in vb["frags"] if f["type"] == DLKM]
    if len(dlkm) != 1:
        raise SwapError("expected one dlkm fragment, found %d" % len(dlkm))
    old = dlkm[0]["data"]
    if old[:4] != LZ4_LEGACY:
        raise SwapError("the dlkm ramdisk is not legacy LZ4")
    archive = lz4(["-dc"], old)
    entries, end = cpio_entries(archive)
    if archive[end:].strip(b"\0"):
        raise SwapError("unexpected data after the cpio trailer")
    return archive, entries, end


def image_modules(entries):
    """{name: data} of the modules right in lib/modules of the dlkm archive (regular files)"""
    out = {}
    for name, fields, data, _raw in entries:
        path = norm(name)
        if (path.startswith("lib/modules/") and path.endswith(".ko") and "/" not in path[12:]
                and fields[1] & 0o170000 == 0o100000):
            out.setdefault(path[12:-3], data)
    return out


def firmware_of(mdir, given):
    """the firmware the modules are for: --firmware, else the first line of the README.txt collect.sh
    writes ("SM-A556B firmware <NAME>: ...")"""
    if given:
        return given
    try:
        with open(os.path.join(mdir, "README.txt"), encoding="utf-8", errors="replace") as f:
            m = re.match(r"SM-A556B firmware ([A-Z0-9]+):", f.readline())
    except OSError:
        m = None
    if not m:
        raise SwapError("%s/README.txt does not say which firmware these modules are for: pass --firmware" % mdir)
    return m.group(1)


def firmware_check(fw, image_mods, modules):
    """Problems that make IMAGE something other than firmware fw's vendor_boot with its stock modules."""
    path = os.path.join(HERE, "stock-%s.json" % fw)
    if not re.fullmatch(r"[A-Z0-9]+", fw) or not os.path.isfile(path):
        raise SwapError("no reference for firmware %s (%s)" % (fw, path))
    with open(path) as f:
        stock = json.load(f)["modules"]
    bad = []
    for n in sorted(modules):
        want = stock.get(n[:-3], {}).get("sha256")
        have = image_mods.get(n[:-3])
        got = hashlib.sha256(have).hexdigest() if have is not None else None
        if want is None:
            bad.append("%s is not in stock-%s.json, so nothing ties it to %s" % (n, fw, fw))
        elif got != want:
            bad.append("/lib/modules/%s is %s, not the stock one of %s (%s)" % (n, got[:16] if got else "missing", fw, want[:16]))
    return bad


def precheck(entries, modules, mdir, scan_dirs, label):
    stock = {n: ko_abi.Ko("%s:/lib/modules/%s.ko" % (label, n), d) for n, d in image_modules(entries).items()}
    scan = {}
    for d in scan_dirs:
        for n, k in ko_abi.load_dir(d).items():
            scan.setdefault(n, k)
    ref = ko_abi.reference(stock, [n[:-3] for n in modules], scan)
    new = {n[:-3]: ko_abi.Ko(os.path.join(mdir, n), data) for n, data in modules.items()}
    return ko_abi.compare(ref, new), len(stock), len(scan)


def swap(vb, archive, entries, end, modules):
    tail = archive[end:]
    targets = {"lib/modules/" + n: n for n in modules}
    hits = {}
    for name, _f, _d, _r in entries:
        if norm(name) in targets:
            hits[norm(name)] = hits.get(norm(name), 0) + 1
    for path in targets:
        if hits.get(path) != 1:
            raise SwapError("/%s is in the dlkm ramdisk %d times, expected once" % (path, hits.get(path, 0)))
    new_archive = b""
    for name, fields, data, raw in entries:
        if norm(name) in targets:
            fields = list(fields)
            fields[6] = len(modules[targets[norm(name)]])
            raw = cpio_entry(name, fields, modules[targets[norm(name)]])
        new_archive += raw
    # keep the zero padding behind the trailer the way it was: the stock dlkm archive ends on a
    # 256-byte boundary, so pad to the largest power of two the old length is a multiple of
    if tail:
        align = next((a for a in (4096, 2048, 1024, 512, 256, 128, 64, 32, 16, 8)
                      if len(archive) % a == 0 and len(tail) < a), 4)
        new_archive += bytes(up(len(new_archive), align) - len(new_archive))
    packed = lz4(["-l", "-12", "--favor-decSpeed", "-c"], new_archive)
    if lz4(["-dc"], packed) != new_archive:
        raise SwapError("the recompressed dlkm ramdisk does not unpack to the same archive")
    frags = [dict(f, data=packed) if f["type"] == DLKM else f for f in vb["frags"]]
    return build(vb, frags), new_archive


def verify(image, out, modules, archive, new_archive):
    """Re-read the result and list every difference to IMAGE. Returns a list of problems."""
    a, b = parse(image), parse(out)
    bad = []
    ha, hb = bytearray(a["header"]), bytearray(b["header"])
    ha[24:28] = hb[24:28] = b"\0\0\0\0"
    if ha != hb or a["page"] != b["page"]:
        bad.append("header differs beyond the ramdisk size")
    if [f["entry"][8:] for f in a["frags"]] != [f["entry"][8:] for f in b["frags"]]:
        bad.append("fragment types, names or board ids differ")
    for fa, fb in zip(a["frags"], b["frags"]):
        if fa["type"] != DLKM and fa["data"] != fb["data"]:
            bad.append("%s ramdisk differs" % TYPES.get(fa["type"], fa["type"]))
    if a["dtb"] != b["dtb"] or a["bootconfig"] != b["bootconfig"]:
        bad.append("dtb or bootconfig differs")
    new_dlkm = [f for f in b["frags"] if f["type"] == DLKM][0]["data"]
    if lz4(["-dc"], new_dlkm) != new_archive:
        raise SwapError("the dlkm ramdisk in the written image does not unpack to the new archive")
    ea, _ = cpio_entries(archive)
    eb, _ = cpio_entries(new_archive)
    if [e[0] for e in ea] != [e[0] for e in eb]:
        bad.append("dlkm entry names or order differ")
    targets = {"lib/modules/" + n for n in modules}
    changed = []
    for (na, fa, da, _), (_nb, fb, db, _) in zip(ea, eb):
        if fa[:6] + fa[7:] != fb[:6] + fb[7:]:      # every cpio field except the file size
            bad.append("/%s: mode, owner, time or other cpio fields differ" % norm(na))
        if da != db:
            changed.append(norm(na))
            if norm(na) not in targets:
                bad.append("/%s changed but is not one of the new modules" % norm(na))
    held = {norm(e[0]): e[2] for e in eb}
    for n, data in sorted(modules.items()):
        if held.get("lib/modules/" + n) != data:
            bad.append("/lib/modules/%s does not hold the new module" % n)
    return bad, changed, len(ea)


def write(out, dst):
    """Write out to dst through dst.part; on any failure nothing is left behind. Returns the exit code."""
    tmp, made = dst + ".part", False
    try:
        with open(tmp, "xb") as f:
            made = True
            f.write(out)
            f.flush()
            os.fsync(f.fileno())
        if os.path.lexists(dst):
            raise SwapError("%s appeared while writing" % dst)
        os.replace(tmp, dst)
        made = False
    except (OSError, SwapError) as e:
        print("error: %s: %s; nothing written" % (type(e).__name__, e), file=sys.stderr)
        return 2
    finally:
        if made:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    print("output  %s  %s" % (hashlib.sha256(out).hexdigest(), dst))
    return 0


def main(argv):
    args, scan_dirs, firmware, it = [], [], None, iter(argv[1:])
    for a in it:
        if a == "--scan":
            scan_dirs.append(next(it, ""))
        elif a == "--firmware":
            firmware = next(it, "")
        else:
            args.append(a)
    if len(args) != 3 or "" in scan_dirs or firmware == "":
        print(__doc__, file=sys.stderr)
        return 2
    src, mdir, dst = args
    for p in (dst, dst + ".part"):
        if os.path.lexists(p):
            print("error: %s exists already; nothing written" % p, file=sys.stderr)
            return 2
    try:
        with open(src, "rb") as f:
            image = f.read()
        if len(image) > PARTITION_SIZE:
            raise SwapError("IMAGE has %d bytes, more than the %d of the vendor_boot partition" % (len(image), PARTITION_SIZE))
        modules = {}
        for n in sorted(os.listdir(mdir)):
            if n.endswith(".ko"):
                with open(os.path.join(mdir, n), "rb") as f:
                    modules[n] = f.read()
        if not modules:
            raise SwapError("no .ko files in %s" % mdir)
        fw = firmware_of(mdir, firmware)
        vb = parse(image)
        archive, entries, end = read_dlkm(vb)
        fw_bad = firmware_check(fw, image_modules(entries), modules)
        (lines, failed), n_stock, n_scan = precheck(entries, modules, mdir, scan_dirs, os.path.basename(src))
        print("firmware %s (%s): %s" % (fw, "--firmware" if firmware else "README.txt",
                                        "FAIL" if fw_bad else "the image holds its stock modules"))
        print("\n".join("  FAIL: " + x for x in fw_bad) or "  " + ", ".join(sorted(modules)))
        print("check against the modules of %s (%d in its dlkm ramdisk%s):"
              % (src, n_stock, ", %d more from --scan" % n_scan if scan_dirs else ""))
        print("\n".join("  " + x for x in lines))
        if fw_bad or failed:
            print("refused: %s; nothing written" % " and ".join(
                (["IMAGE is not the stock vendor_boot of %s" % fw] if fw_bad else []) +
                (["the new modules are not drop-in replacements for this image's own"] if failed else [])))
            return 1
        out, new_archive = swap(vb, archive, entries, end, modules)
        if len(out) > PARTITION_SIZE:
            raise SwapError("the new image (%d bytes) does not fit the %d bytes of the vendor_boot partition"
                            % (len(out), PARTITION_SIZE))
        out += bytes(PARTITION_SIZE - len(out))
        bad, changed, total = verify(image, out, modules, archive, new_archive)
    except Exception as e:  # nothing is written before this point
        print("error: %s: %s; nothing written" % (type(e).__name__, e), file=sys.stderr)
        return 2
    vb = parse(out)
    print("input   %s  %s" % (hashlib.sha256(image).hexdigest(), src))
    for f in vb["frags"]:
        print("  %-8s %9d bytes%s" % (TYPES.get(f["type"], f["type"]), len(f["data"]),
                                      "  (new)" if f["type"] == DLKM else "  (same as input)"))
    print("  dlkm archive: %d entries, changed: %s" % (total - 1, ", ".join(os.path.basename(c) for c in changed) or "none"))
    for n in sorted(modules):
        print("    %s  %s" % (hashlib.sha256(modules[n]).hexdigest()[:16], n))
    print("  %.1f MiB used of %.0f MiB" % (vb["end"] / 1048576, len(out) / 1048576))
    for b in bad:
        print("FAIL: " + b)
    if bad:
        print("nothing written")
        return 1
    return write(out, dst)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
