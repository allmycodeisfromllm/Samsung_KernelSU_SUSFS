#!/usr/bin/env python3
"""Is a published LineageOS a55x nightly still the kernel our baseline build stands for?

  check-nightly.py <baseline out dir> [build date, e.g. 20261216] [--save <dir>]   (default: the newest build)
  check-nightly.py <baseline out dir> --facts <dir>      (the same five checks against facts saved before, offline)

Reads small pieces from LineageOS's servers (the build list, the 0.3 MB build manifest, less than
3 MB of boot.img and the first 256 bytes of vbmeta.img by HTTP range); none of it is stored. It
compares the kernel in the nightly's boot.img with the baseline out dir:
  1. the kernel revision in the nightly's build manifest is the commit the baseline was built from;
  2. the nightly kernel's banner names the same version and commit;
  3. the configuration embedded in the nightly kernel is the baseline's .config, apart from the
     options listed in TOOLCHAIN below, which only describe the compiler that was used;
  4. the nightly kernel's export table, read entry by entry (name, CRC, licence class, namespace),
     is the baseline's vmlinux.symvers: nothing missing, nothing more.
With all four, the modules of that nightly meet the same exports and the same module-relevant
settings in the baseline as in their own kernel, so what the gates find for the baseline's modules
holds for them, as far as CRCs and the configuration can tell. And it looks at one thing the flash
zip relies on:
  5. the nightly's vbmeta.img has verification switched off. The zip exchanges the kernel in the
     boot image and does not recompute the hash in the image's AVB footer, so it no longer fits.
Exit status 0 only if all five hold; 2 if the build could not be read (network, server: nothing is
known about it then), 1 for anything else. A match is noted in <baseline out dir>/nightly-matched.txt
(build date, kernel revision, sha256 of the baseline Image); gates.sh asks for such a note.

LineageOS keeps only the newest three or four builds on its servers. --save <dir> writes what was read
of a nightly that matched into <dir>/<date>/: facts.txt (manifest revision, banner, vbmeta flags, the
checksums of the other two files), config (the configuration stored in its kernel, as it is stored)
and exports (its export table, in the format of vmlinux.symvers). --facts <dir>/<date> makes the same
five checks against such a copy, without the network, and notes a match the same way, marked
"stored-facts". The copy says what the nightly's kernel was when it was read; it cannot say more.
"""
import gzip
import hashlib
import http.client
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # also under python3 -I
import kimage  # noqa: E402

API = "https://download.lineageos.org/api/v2/devices/a55x/builds"
MIRROR = "https://mirrorbits.lineageos.org/full/a55x/{date}/{name}"
KERNEL_PROJECT = "LineageOS/android_kernel_samsung_a55x"
WINDOW = 400_000   # how far the nightly's layout may be shifted against the baseline's

# Options that may differ between the nightly and the baseline: Kconfig fills them in from the
# compiler, linker and pahole it finds, and CONFIG_WERROR is switched off by make-image.sh (it only
# decides whether a compiler warning stops the build). None of them changes what a module sees.
TOOLCHAIN = {
    "CONFIG_CC_VERSION_TEXT": "the compiler's version line",
    "CONFIG_CLANG_VERSION": "compiler version",
    "CONFIG_AS_VERSION": "assembler version (clang's integrated one)",
    "CONFIG_LLD_VERSION": "linker version",
    "CONFIG_PAHOLE_VERSION": "pahole version (only writes the type data)",
    "CONFIG_RUST_IS_AVAILABLE": "a Rust toolchain was found on the build host; its only use is to allow "
                                "CONFIG_RUST, which is off (and would show up here as a difference of its own)",
    "CONFIG_WERROR": "switched off by make-image.sh; no effect on generated code",
}

traffic = []


def unreadable(message):
    """The build could not be read: exit status 2, so that this is not taken for a mismatch (1)."""
    print(f"could not be read: {message}", file=sys.stderr)
    sys.exit(2)


def get(url, first=None, last=None):
    req = urllib.request.Request(url, headers={"User-Agent": "check-nightly"})
    if first is not None:
        req.add_header("Range", f"bytes={first}-{last}")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            if first is not None and r.status != 206:
                unreadable(f"{url}: the server ignored the range request (HTTP {r.status})")
            data = r.read()
    # URLError and HTTPError are OSErrors, and so are timeouts and resets; IncompleteRead is not
    except (OSError, http.client.HTTPException) as e:
        unreadable(f"{url}: {e!r}")
    traffic.append(len(data))
    return data


def remember(base, date, rev, image, how=""):
    """Note the match next to the baseline; gates.sh will not pass a baseline without one."""
    line = f"{date} {rev} {hashlib.sha256(image).hexdigest()}"
    note = base / "nightly-matched.txt"
    known = note.read_text().splitlines() if note.exists() else []
    if not any(k.startswith(line + " ") for k in known):
        with open(note, "a") as f:
            f.write(f"{line} checked {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}{' ' + how if how else ''}\n")


def source_id(release):
    m = re.match(r"^[0-9][0-9.]*-g[0-9a-f]{12}", release)
    return m.group(0) if m else None


def args_of(argv):
    """(baseline out dir, build date or None, --save dir or None, --facts dir or None)"""
    rest, save, facts = list(argv), None, None
    for flag in ("--save", "--facts"):
        if flag in rest:
            k = rest.index(flag)
            if k + 1 >= len(rest):
                sys.exit(__doc__)
            value = Path(rest[k + 1])
            del rest[k:k + 2]
            if flag == "--save":
                save = value
            else:
                facts = value
    if not 1 <= len(rest) <= 2 or (facts and (save or len(rest) != 1)):
        sys.exit(__doc__)
    return Path(rest[0]), (rest[1] if len(rest) == 2 else None), save, facts


def judge(release, config, symvers, k0, rev, found, theirs, why, exports, flags):
    """The five checks on what is known of a nightly's kernel; prints them and returns the failures.
    found: the banners with a build number; theirs: its configuration (None: see why);
    exports: (image offset, plain, GPL-only, table) or the text of the error that stopped reading it."""
    bad = []
    print(f"1. kernel revision in the nightly's manifest: {rev}; baseline release: {release}")
    if not rev or not release.endswith(f"-g{rev[:12]}"):
        bad.append("the nightly is built from another kernel commit: build the baseline from that revision first")
    print("2. nightly banner: " + (found[0] if found else "not found in the bytes read"))
    if not found or any(source_id(kimage.release_of(b)) != release for b in found):
        bad.append("the nightly kernel's banner does not name the baseline's version and commit")
    if not theirs:
        print(f"3. embedded configuration: {why}")
        bad.append("the nightly's embedded configuration could not be read")
    else:
        differ = sorted(n for n in config.keys() | theirs.keys() if config.get(n) != theirs.get(n))
        real = [n for n in differ if n not in TOOLCHAIN]
        print(f"3. embedded configuration: {len(theirs)} options, {len(differ)} differ from the baseline's .config, "
              f"{len(real)} of them not just a description of the toolchain")
        for n in differ:
            mark = "   " if n in TOOLCHAIN else "!! "
            print(f"   {mark}{n}: nightly {theirs.get(n, 'unset')} | baseline {config.get(n, 'unset')}")
        if real:
            bad.append(f"{len(real)} configuration option(s) differ between the nightly and the baseline: {' '.join(real[:8])}")
    if isinstance(exports, str):
        print(f"4. export table: {exports}")
        bad.append("the nightly's export table could not be read")
    else:
        at, n_plain, n_gpl, table = exports
        missing = sorted(symvers.keys() - table.keys())
        extra = sorted(table.keys() - symvers.keys())
        changed = sorted(n for n in symvers.keys() & table.keys() if symvers[n] != table[n])
        where = f"at image offset {at} (baseline {k0})" if at is not None else "as saved"
        print(f"4. export table {where}: {n_plain} + {n_gpl} GPL-only symbols; against the "
              f"baseline's {len(symvers)}: {len(missing)} missing, {len(extra)} more, "
              f"{len(changed)} with another CRC, licence class or namespace")
        for label, names in (("missing in the nightly", missing), ("only in the nightly", extra), ("different", changed)):
            if names:
                print(f"   {label}: {' '.join(names[:12])}{' ...' if len(names) > 12 else ''}")
        if missing or extra or changed:
            bad.append("the nightly's exports are not the baseline's")
    print("5. vbmeta.img: " + ("no whole AVB header in the bytes read" if flags is None else
                               f"flags {flags}: verification {'off' if flags in (2, 3) else 'not switched off'}"))
    if flags not in (2, 3):
        bad.append("the nightly's vbmeta does not switch verification off: a boot image whose kernel was exchanged "
                   "would carry a hash that no longer fits")
    return bad


def symvers_text(table):
    return "".join(f"0x{crc:08x}\t{name}\tvmlinux\t{'EXPORT_SYMBOL_GPL' if gpl else 'EXPORT_SYMBOL'}\t{ns}\n"
                   for name, (crc, gpl, ns) in sorted(table.items()))


def save_facts(target, date, build, rev, banner, ksize, flags, boot_sha, config_text, table, n_plain, n_gpl):
    """What was read of a nightly that matched, for --facts once LineageOS has deleted the build."""
    target = target / date
    if target.exists():
        sys.exit(f"{target} exists already: look at it, and delete it to save the facts again")
    target.mkdir(parents=True)
    exports = symvers_text(table)
    (target / "config").write_text(config_text)
    (target / "exports").write_text(exports)
    lines = [
        f"# The kernel of the LineageOS a55x build {date}, as check-nightly.py read it from LineageOS's servers",
        f"# ({MIRROR.format(date=date, name='')}build-manifest.xml, boot.img and vbmeta.img by HTTP range) when it matched",
        "# a baseline built from the same commit. config and exports are what its kernel itself carries.",
        f"date {date}",
        f"build {build}",
        f"kernel_revision {rev}",
        f"banner {banner}",
        f"kernel_bytes {ksize}",
        f"boot_img_sha256 {boot_sha or 'unknown'}",
        f"vbmeta_flags {flags}",
        f"exports_count {n_plain} {n_gpl}",
        f"config_sha256 {hashlib.sha256(config_text.encode()).hexdigest()}",
        f"exports_sha256 {hashlib.sha256(exports.encode()).hexdigest()}",
        f"read {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
    ]
    (target / "facts.txt").write_text("\n".join(lines) + "\n")
    print(f"saved what was read of the {date} nightly in {target}")


def from_facts(base, release, img, config, symvers, k0, where):
    """The five checks against a nightly's saved copy (--facts)."""
    facts = {}
    for line in (where / "facts.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition(" ")
            facts[key] = value
    need = ("date", "kernel_revision", "banner", "vbmeta_flags", "exports_count", "config_sha256", "exports_sha256")
    lacking = [k for k in need if not facts.get(k)]
    if lacking:
        sys.exit(f"{where}/facts.txt lacks {' '.join(lacking)}")
    config_text = (where / "config").read_text()
    exports_text = (where / "exports").read_text()
    for name, text in (("config", config_text), ("exports", exports_text)):
        if hashlib.sha256(text.encode()).hexdigest() != facts[f"{name}_sha256"]:
            sys.exit(f"{where}/{name} is not the file facts.txt names (sha256 differs): it was changed after it was saved")
    table = kimage.read_symvers(where / "exports")
    n_plain, n_gpl = (int(x) for x in facts["exports_count"].split())
    if sum(1 for gpl in (v[1] for v in table.values()) if gpl) != n_gpl or len(table) != n_plain + n_gpl:
        sys.exit(f"{where}/exports does not hold the {n_plain} + {n_gpl} exports facts.txt counts")
    date = facts["date"]
    print(f"stored facts of the {date} build ({facts.get('build', '?')}), read from LineageOS's servers {facts.get('read', '?')}")
    bad = judge(release, config, symvers, k0, facts["kernel_revision"], [facts["banner"]],
                kimage.parse_config(config_text), "not in the saved copy", (None, n_plain, n_gpl, table),
                int(facts["vbmeta_flags"]) if facts["vbmeta_flags"].isdigit() else None)
    for b in bad:
        print(f"FAIL: {b}")
    if bad:
        sys.exit(1)
    remember(base, date, facts["kernel_revision"], img, "stored-facts")
    print(f"the {date} nightly's kernel, as saved, matches the baseline in commit, configuration and exports; its vbmeta has verification off")


def main():
    base, date, save, facts = args_of(sys.argv[1:])
    release = (base / "include/config/kernel.release").read_text().strip()
    if source_id(release) != release:
        sys.exit(f"{base} is not a baseline: its release {release} is not '<version>-g<commit>'")
    img = (base / "arch/arm64/boot/Image").read_bytes()
    config = kimage.parse_config((base / ".config").read_text())
    symvers = kimage.read_symvers(base / "vmlinux.symvers")
    secs = kimage.elf_sections(base / "vmlinux")
    load = secs[".head.text"][0]
    k0 = secs["__ksymtab"][0] - load
    if facts:
        from_facts(base, release, img, config, symvers, k0, facts)
        return

    try:
        builds = json.loads(get(API))
        files = {f["filename"]: f for b in builds for f in b["files"]}
    except (ValueError, TypeError, KeyError) as e:
        unreadable(f"{API}: not the list of builds it used to be ({e!r})")
    dates = sorted({n.split("-")[2] for n in files if n.endswith("-signed.zip")})
    if not dates:
        unreadable(f"{API}: names no build")
    date = date or dates[-1]
    if date not in dates:
        sys.exit(f"no build {date}; published: {' '.join(dates)}")
    print(f"published builds: {' '.join(dates)}; checking {date}")
    build = next((n for n in files if n.endswith("-signed.zip") and n.split("-")[2] == date), "?")
    boot_sha = next((f.get("sha256") for b in builds for f in b["files"]
                     if f["filename"] == "boot.img" and any(x["filename"] == build for x in b["files"])), None)

    manifest = get(MIRROR.format(date=date, name="build-manifest.xml")).decode()
    m = re.search(r'<project[^>]*name="%s"[^>]*>' % re.escape(KERNEL_PROJECT), manifest)
    rev = re.search(r'revision="([0-9a-f]{40})"', m.group(0)) if m else None
    rev = rev.group(1) if rev else None

    url = MIRROR.format(date=date, name="boot.img")
    head = get(url, 0, 8191)
    if head[:8] != b"ANDROID!":
        sys.exit("boot.img has no Android boot header")
    ksize = int.from_bytes(head[8:12], "little")
    print(f"   boot.img: header v{int.from_bytes(head[40:44], 'little')}, kernel {ksize} bytes (baseline Image {len(img)})")
    if head[4096 + 56:4096 + 60] != b"ARM\x64":
        sys.exit("the kernel in boot.img is not a plain arm64 Image (compressed?): this script cannot read it")

    def piece(lo, hi):
        lo, hi = max(0, lo - WINDOW), min(ksize, hi + WINDOW)
        return lo, get(url, 4096 + lo, 4096 + hi - 1)

    # the embedded configuration (fetched first: it lies in front of the rest)
    c0, c1 = img.find(b"IKCFG_ST"), img.find(b"IKCFG_ED")
    if c0 < 0 or c1 < 0:
        sys.exit("the baseline Image carries no embedded configuration, so there is nothing to find the nightly's by")
    _, chunk_cfg = piece(c0, c1 + 8)
    # the banner the kernel prints lies shortly before the export table
    k1 = secs["__ksymtab_strings"][0] + secs["__ksymtab_strings"][2] - load
    near = [b.start() for b in re.finditer(rb"Linux version ", img) if k0 - 1_000_000 < b.start() < k0]
    origin, chunk = piece(min(near + [k0]), k1)
    found = [b for b in kimage.banners(chunk) + kimage.banners(chunk_cfg) if " #" in b]

    theirs, why = None, "not found in the bytes read (layout shifted by more than the window?)"
    try:
        theirs = kimage.embedded_config(chunk_cfg)
    except ValueError as e:
        why = str(e)
    try:
        exports = kimage.find_exports(chunk, origin, len(symvers))
    except ValueError as e:
        exports = f"{e} (image offsets {origin}-{origin + len(chunk)}; the baseline's is at {k0})"

    # vbmeta: a whole AVB header is 256 bytes: magic "AVB0", major version 1 at byte 4, the flags
    # as a big-endian word at byte 120, 80 reserved zero bytes at its end. Flags 2 = verification
    # off, 3 = verification and hashtree off; any other value is not taken as "off".
    vb = get(MIRROR.format(date=date, name="vbmeta.img"), 0, 255)
    whole = len(vb) == 256 and vb[:4] == b"AVB0" and int.from_bytes(vb[4:8], "big") == 1 and not any(vb[176:256])
    flags = int.from_bytes(vb[120:124], "big") if whole else None

    bad = judge(release, config, symvers, k0, rev, found, theirs, why, exports, flags)
    print(f"read {sum(traffic)} bytes from LineageOS's servers in {len(traffic)} requests"
          f"{'' if save else '; nothing stored'}")
    for b in bad:
        print(f"FAIL: {b}")
    if bad:
        sys.exit(1)
    remember(base, date, rev, img)
    print(f"the {date} nightly's kernel matches the baseline in commit, configuration and exports; its vbmeta has verification off")
    if save:
        s0, s1 = chunk_cfg.find(b"IKCFG_ST"), chunk_cfg.find(b"IKCFG_ED")
        config_text = gzip.decompress(chunk_cfg[s0 + 8:s1]).decode()
        at, n_plain, n_gpl, table = exports
        save_facts(save, date, build, rev, found[0], ksize, flags, boot_sha, config_text, table, n_plain, n_gpl)


if __name__ == "__main__":
    main()
