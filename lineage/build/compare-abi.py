#!/usr/bin/env python3
"""Can modules built for the baseline kernel load into the modified one?

  compare-abi.py <baseline out dir> <modified out dir> [--config-reviewed FILE] [--no-modules]

Compares what the module loader checks, and the settings it cannot check:
  1. vmlinux.symvers of both builds: no baseline export may disappear or change its CRC
     (CONFIG_MODVERSIONS), licence class or namespace, whether a locally built module uses it or
     not (the ROM's modules come from another compiler and may import symbols the local ones do not).
  2. The baseline's modules (make-modules.sh on the baseline): every symbol each module imports from
     vmlinux, with the CRC it was built against (from its .mod.c), against the modified kernel's
     exports; and every symbol a module exports against the modified kernel's new exports. The
     baseline itself has to be complete: every module of modules.order, every import resolvable.
  3. The vermagic flags.
  4. The configuration: any option that changed between =m and =y or lost its =m (the ROM's copy of
     that module would meet a kernel that has the code built in, or expects none), and options that
     change how compiled module code behaves without showing in any CRC (CONFIG_HZ and the like).
     With --config-reviewed FILE every other difference has to be listed in FILE as well, as the
     line it is in the modified .config ("CONFIG_X=y") or as "CONFIG_X is not set".

Exit status 0 only if nothing was found. --no-modules accepts a baseline without built modules
(then 2 is skipped, which is not enough to trust an Image).
"""
import re
import sys
from pathlib import Path

# Compiled into module code or its calling convention; a change is invisible to CRCs and vermagic.
SILENT = """HZ NR_CPUS SMP PREEMPT PREEMPT_BUILD PREEMPT_RT PREEMPT_DYNAMIC MODVERSIONS MODULE_UNLOAD
MODULE_SIG MODULE_SIG_FORCE MODULE_SIG_PROTECT MODULE_SIG_ALL MODULE_ALLOW_BTF_MISMATCH DEBUG_INFO_BTF
DEBUG_INFO_BTF_MODULES CFI_CLANG CFI_PERMISSIVE SHADOW_CALL_STACK LTO_CLANG LTO_CLANG_THIN LTO_CLANG_FULL
LTO_NONE KASAN KASAN_GENERIC KASAN_SW_TAGS KASAN_HW_TAGS ARM64_PTR_AUTH ARM64_PTR_AUTH_KERNEL ARM64_BTI
ARM64_BTI_KERNEL ARM64_MTE ARM64_4K_PAGES ARM64_16K_PAGES ARM64_64K_PAGES ARM64_VA_BITS ARM64_PA_BITS
PGTABLE_LEVELS RANDOMIZE_BASE RELOCATABLE UNWIND_PATCH_PAC_INTO_SCS DYNAMIC_FTRACE DYNAMIC_FTRACE_WITH_REGS
FUNCTION_TRACER JUMP_LABEL TRIM_UNUSED_KSYMS UNUSED_KSYMS_WHITELIST STACKPROTECTOR STACKPROTECTOR_STRONG
STACKPROTECTOR_PER_TASK ARM64_LSE_ATOMICS ARM64_USE_LSE_ATOMICS CPU_BIG_ENDIAN CC_OPTIMIZE_FOR_SIZE
CC_OPTIMIZE_FOR_PERFORMANCE INIT_STACK_ALL_ZERO INIT_STACK_ALL_PATTERN INIT_STACK_NONE""".split()


def symvers(path):
    table = {}
    for line in path.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        crc, name, _mod, kind = parts[:4]
        ns = parts[4] if len(parts) > 4 else ""
        table[name] = (int(crc, 16), kind, ns)
    return table


def config(path):
    cfg = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line)
        if m:
            cfg[m.group(1)] = m.group(2)
    return cfg


def module_imports(out):
    """({module path: {symbol: crc}}, [.mod.c files without a version table]) from what modpost wrote."""
    entry = re.compile(r'\{\s*(0x[0-9a-fA-F]+),\s*"([^"]+)"\s*\}')
    mods, untabled = {}, []
    for modc in sorted(out.rglob("*.mod.c")):
        text = modc.read_text()
        start = text.find("____versions")
        if start < 0:
            untabled.append(str(modc.relative_to(out)))
            continue
        mods[str(modc.relative_to(out))[: -len(".mod.c")] + ".ko"] = {
            name: int(crc, 16) for crc, name in entry.findall(text[start:])
        }
    return mods, untabled


def vermagic(out):
    f = out / "include/generated/utsrelease.h"
    rel = re.search(r'"([^"]+)"', f.read_text()).group(1) if f.exists() else "?"
    cfg = config(out / ".config")
    flags = ["SMP"] if cfg.get("CONFIG_SMP") == "y" else []
    if cfg.get("CONFIG_PREEMPT_BUILD") == "y" or cfg.get("CONFIG_PREEMPT") == "y":
        flags.append("preempt")
    elif cfg.get("CONFIG_PREEMPT_RT") == "y":
        flags.append("preempt_rt")
    if cfg.get("CONFIG_MODULE_UNLOAD") == "y":
        flags.append("mod_unload")
    if cfg.get("CONFIG_MODVERSIONS") == "y":
        flags.append("modversions")
    return rel, " ".join(flags)


def some(names, limit=40):
    names = list(names)
    return " ".join(names[:limit]) + (" ..." if len(names) > limit else "")


def read_reviewed(path):
    lines = set()
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line.startswith("CONFIG_"):
            lines.add(line)
        elif line and not line.startswith("#"):
            sys.exit(f"{path}: cannot read the line '{line}'")
    return lines


def main():
    args = [a for a in sys.argv[1:] if a != "--no-modules"]
    allow_no_modules = "--no-modules" in sys.argv[1:]
    reviewed = None
    if "--config-reviewed" in args:
        i = args.index("--config-reviewed")
        if i + 1 >= len(args):
            sys.exit(__doc__)
        reviewed = read_reviewed(args[i + 1])
        args = args[:i] + args[i + 2:]
    if len(args) != 2:
        sys.exit(__doc__)
    base, mod = Path(args[0]), Path(args[1])
    fail = []
    bs, ms = symvers(base / "vmlinux.symvers"), symvers(mod / "vmlinux.symvers")
    for label, table in (("baseline", bs), ("modified", ms)):
        if "module_layout" not in table:
            fail.append(f"the {label} vmlinux.symvers is empty or damaged (no module_layout among its {len(table)} entries)")
    removed = sorted(set(bs) - set(ms))
    added = sorted(set(ms) - set(bs))
    crc_changed = sorted(n for n in bs.keys() & ms.keys() if bs[n][0] != ms[n][0])
    kind_changed = sorted(n for n in bs.keys() & ms.keys() if bs[n][1] != ms[n][1])
    ns_changed = sorted(n for n in bs.keys() & ms.keys() if bs[n][2] != ms[n][2])

    print(f"== exports of vmlinux: baseline {len(bs)}, modified {len(ms)}")
    print(f"   removed {len(removed)}, added {len(added)}, CRC changed {len(crc_changed)}, "
          f"licence class changed {len(kind_changed)}, namespace changed {len(ns_changed)}")
    for title, names in (("removed", removed), ("CRC changed", crc_changed),
                         ("licence class changed", kind_changed), ("namespace changed", ns_changed)):
        if names:
            print(f"   {title}: {some(names)}")
    if added:
        print(f"   added: {some(added, 60)}")
    altered = sorted(set(removed + crc_changed + kind_changed + ns_changed))
    if altered:
        fail.append(f"{len(altered)} baseline export(s) removed or changed (CRC, licence class or namespace): {some(altered, 8)}")

    mods, untabled = module_imports(base)
    if untabled:
        fail.append(f"{len(untabled)} baseline module(s) carry no version table: {some(untabled, 6)}")
    order = base / "modules.order"
    if mods and not order.exists():
        fail.append("the baseline has modules but no modules.order, so their completeness cannot be checked")
    elif order.exists():
        listed = [re.sub(r"\.(ko|o)$", "", line.strip()) + ".ko" for line in order.read_text().splitlines() if line.strip()]
        absent = [m for m in listed if m not in mods]
        if absent:
            fail.append(f"{len(absent)} of the {len(listed)} modules in the baseline's modules.order have no usable .mod.c "
                        f"(interrupted module build?): {some(absent, 6)}")
    if mods:
        used = {}
        for m, imps in mods.items():
            for name, crc in imps.items():
                used.setdefault(name, []).append((m, crc))
        from_vmlinux = {n for n in used if n in bs}
        stale = sorted({m for n in from_vmlinux for m, crc in used[n] if crc != bs[n][0]})
        print(f"\n== baseline modules: {len(mods)} modules, {len(used)} distinct imports, "
              f"{len(from_vmlinux)} of them from vmlinux")
        if stale:
            fail.append(f"{len(stale)} baseline module(s) disagree with the baseline's own vmlinux.symvers "
                        f"(stale module build, rebuild them): {some(stale, 6)}")
        bad = {}
        for n in sorted(from_vmlinux):
            why = None
            if n not in ms:
                why = "no longer exported"
            elif ms[n][0] != bs[n][0]:
                why = f"CRC {bs[n][0]:#010x} -> {ms[n][0]:#010x}"
            elif ms[n][1] != bs[n][1]:
                why = f"{bs[n][1]} -> {ms[n][1]}"
            elif ms[n][2] != bs[n][2]:
                why = f"namespace '{bs[n][2]}' -> '{ms[n][2]}'"
            if why:
                bad[n] = why
        hit = sorted({m for n in bad for m, _ in used[n]})
        print(f"   imports the modified kernel does not satisfy: {len(bad)} symbols, {len(hit)} modules affected")
        for n, why in bad.items():
            users = sorted(m for m, _ in used[n])
            print(f"   {n}: {why}; used by {len(users)}: {some((Path(u).name for u in users), 6)}")
        if bad:
            fail.append(f"{len(hit)} baseline module(s) import {len(bad)} symbol(s) the modified kernel does not provide unchanged")
        unused_changes = [n for n in removed + crc_changed if n not in from_vmlinux]
        print(f"   changed or removed exports that no baseline module imports: {len(unused_changes)}")
        # a module that exports a symbol the kernel now exports itself is refused ("exports duplicate symbol")
        full = base / "Module.symvers"
        if full.exists():
            owner = {}
            for line in full.read_text().splitlines():
                parts = line.split("\t")
                if len(parts) >= 4 and parts[2] != "vmlinux":
                    owner[parts[1]] = parts[2]
            orphans = sorted(n for n in used if n not in bs and n not in owner)
            if orphans:
                fail.append(f"{len(orphans)} import(s) of baseline modules are provided neither by the baseline kernel "
                            f"nor by a baseline module (damaged baseline?): {some(orphans, 6)}")
            clash = sorted(n for n in added if n in owner)
            print(f"   exports of baseline modules: {len(owner)}; now also exported by the modified vmlinux: {len(clash)}")
            for n in clash:
                print(f"   DUPLICATE {n}: exported by {owner[n]}.ko and by the modified kernel")
            if clash:
                fail.append(f"{len({owner[n] for n in clash})} baseline module(s) export a symbol the modified kernel now exports itself")
        else:
            fail.append("the baseline has modules but no Module.symvers, so duplicate exports cannot be checked")
    else:
        print("\n== baseline modules: none built (run make-modules.sh on the baseline for the import check)")
        if not allow_no_modules:
            fail.append("no baseline modules to check imports against (pass --no-modules to accept that)")

    (brel, bflags), (mrel, mflags) = vermagic(base), vermagic(mod)
    print(f"\n== vermagic: baseline '{brel} {bflags}', modified '{mrel} {mflags}'")
    print(f"   flags {'identical' if bflags == mflags else 'DIFFER'} (with CRCs present the loader ignores the release part)")
    if bflags != mflags:
        fail.append("vermagic flags differ")

    bc, mc = config(base / ".config"), config(mod / ".config")
    flips = sorted(n for n in bc.keys() & mc.keys() if {bc[n], mc[n]} == {"m", "y"})
    lost = sorted(bc.keys() - mc.keys())
    gained = sorted(mc.keys() - bc.keys())
    other = sorted(n for n in bc.keys() & mc.keys() if bc[n] != mc[n] and n not in flips)
    new_m = [n for n in gained if mc[n] == "m"]
    lost_m = [n for n in lost if bc[n] == "m"]
    silent = sorted(n for n in (f"CONFIG_{s}" for s in SILENT) if bc.get(n) != mc.get(n))
    print(f"\n== configuration: {len(gained)} options added, {len(lost)} removed, {len(other)} changed value, {len(flips)} m<->y flips")
    if flips:
        print("   m<->y flips: " + " ".join(f"{n}:{bc[n]}->{mc[n]}" for n in flips))
    if lost:
        print("   removed: " + " ".join(f"{n}(was {bc[n]})" for n in lost))
    if other:
        print("   changed: " + " ".join(f"{n}:{bc[n]}->{mc[n]}" for n in other))
    if gained:
        print("   added: " + " ".join(f"{n}={mc[n]}" for n in gained))
    if flips:
        fail.append(f"{len(flips)} option(s) changed between =m and =y: the ROM's module and the kernel would both carry that code, or neither")
    if lost_m:
        fail.append(f"{len(lost_m)} =m option(s) were removed: {some(lost_m, 8)}")
    if new_m:
        print("   note: new =m options produce modules an Image-only zip does not ship: " + some(new_m, 8))
    if silent:
        fail.append("options that change compiled module code without changing any CRC differ: "
                    + " ".join(f"{n}:{bc.get(n, 'unset')}->{mc.get(n, 'unset')}" for n in silent))
    if reviewed is not None:
        differing = [f"{n}={mc[n]}" for n in gained + other + flips] + [f"{n} is not set" for n in lost]
        unknown = sorted(d for d in differing if d not in reviewed)
        print(f"   {len(differing)} differences, {len(differing) - len(unknown)} of them on the reviewed list")
        if unknown:
            fail.append(f"{len(unknown)} configuration difference(s) not on the reviewed list: {some(unknown, 12)}")

    print()
    if fail:
        for f in fail:
            print(f"FAIL: {f}")
        sys.exit(1)
    print("PASS: nothing found that would stop a baseline module from loading")


if __name__ == "__main__":
    main()
