#!/usr/bin/env python3
"""Do the files in a kernel output dir belong to one build?

  check-outdir.py <output dir>

The gates read vmlinux (type data), vmlinux.symvers, .config and the release string, while the file
that gets flashed is arch/arm64/boot/Image. An interrupted or repeated build can leave an older
Image next to newer files. This ties them together:
  1. Image is exactly what objcopy makes of vmlinux (the kernel's own recipe for arm64);
  2. the export table inside the Image (names, CRCs, licence class, namespace) is vmlinux.symvers;
  3. the kernel banner in the Image carries include/config/kernel.release;
  4. the configuration embedded in the Image is .config.
Prints the Image's sha256. Exit status 1 on any mismatch.
"""
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # also under python3 -I
import kimage  # noqa: E402

# The IPv6 NAT patch of the feature set rewrites the embedded copy on purpose (it shows the option
# as off to userspace that reads /proc/config.gz); the kernel itself is built with it on.
DISPLAY_ONLY = {"CONFIG_IP6_NF_NAT": ("y", "n")}       # option: (.config, embedded)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    image_path = out / "arch/arm64/boot/Image"
    need = [image_path, out / "vmlinux", out / "vmlinux.symvers", out / ".config", out / "include/config/kernel.release"]
    missing = [str(p) for p in need if not p.is_file()]
    if missing:
        sys.exit("missing: " + ", ".join(missing))
    image = image_path.read_bytes()
    bad = []

    with tempfile.TemporaryDirectory() as tmp:
        again = Path(tmp) / "Image"
        subprocess.run(["llvm-objcopy", "-O", "binary", "-R", ".note", "-R", ".note.gnu.build-id", "-R", ".comment", "-S",
                        str(out / "vmlinux"), str(again)], check=True)
        same = again.read_bytes() == image
    print(f"Image is objcopy of vmlinux: {'yes' if same else 'NO'}")
    if not same:
        bad.append("Image was not made from this vmlinux")

    secs = kimage.elf_sections(out / "vmlinux")
    symvers = kimage.read_symvers(out / "vmlinux.symvers")
    n_gpl = sum(1 for v in symvers.values() if v[1])
    n_plain = len(symvers) - n_gpl
    load = secs[".head.text"][0]
    try:
        if secs["__ksymtab"][2] != kimage.ENTRY * n_plain or secs["__ksymtab_gpl"][2] != kimage.ENTRY * n_gpl:
            raise ValueError("the symbol table sections of vmlinux do not have the size vmlinux.symvers implies")
        table = kimage.walk_exports(image, secs["__ksymtab"][0] - load, n_plain, n_gpl)
        differ = sorted(n for n in symvers.keys() | table.keys() if symvers.get(n) != table.get(n))
        print(f"export table inside the Image: {len(table)} symbols, {len(differ)} differ from vmlinux.symvers ({len(symvers)})")
        if differ:
            bad.append(f"the Image's exports differ from vmlinux.symvers: {' '.join(differ[:6])}")
    except (ValueError, KeyError, IndexError) as e:
        print(f"export table inside the Image: cannot be read ({e})")
        bad.append("the Image's export table does not match vmlinux.symvers")

    release = (out / "include/config/kernel.release").read_text().strip()
    real = [b for b in kimage.banners(image) if " #" in b and b.split(" #")[1][:1].isdigit()]
    print(f"release {release}; banner: {real[0] if real else 'none found'}")
    if not real or any(kimage.release_of(b) != release for b in kimage.banners(image)):
        bad.append("a kernel banner in the Image does not carry the release in kernel.release")

    config = kimage.parse_config((out / ".config").read_text())
    try:
        embedded = kimage.embedded_config(image)
    except ValueError as e:
        embedded = None
        print(f"embedded configuration: {e}")
    if embedded is None:
        print("embedded configuration: none that can be read (CONFIG_IKCONFIG off?)")
        bad.append("the Image carries no embedded configuration to compare with .config")
    else:
        differ = sorted(n for n in config.keys() | embedded.keys() if config.get(n) != embedded.get(n))
        shown = [n for n in differ if DISPLAY_ONLY.get(n) == (config.get(n), embedded.get(n))]
        real_diff = [n for n in differ if n not in shown]
        print(f"embedded configuration: {len(embedded)} options, {len(real_diff)} differ from .config"
              + (f" (not counted: {', '.join(shown)} is shown as off on purpose)" if shown else ""))
        if real_diff:
            bad.append("the embedded configuration differs from .config: "
                       + " ".join(f"{n}:{config.get(n, 'unset')}/{embedded.get(n, 'unset')}" for n in real_diff[:8]))

    print(f"sha256 {hashlib.sha256(image).hexdigest()}  {image_path}")
    if bad:
        for b in bad:
            print(f"FAIL: {b}")
        sys.exit(1)
    print("the files of this output dir belong to one build")


if __name__ == "__main__":
    main()
