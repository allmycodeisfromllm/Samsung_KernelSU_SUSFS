#!/usr/bin/env python3
"""Which KernelSU-Next manager apps does a kernel obey, and is that the choice that was made?

  check-managers.py <out dir> [own|own+official|official]          (default: own)
  check-managers.py --expected <choice> <KernelSU-Next checkout>   print the list a choice stands for

KernelSU-Next's kernel side listens to an app only if the app's certificate is on the list compiled
into it, as 0x<size of the certificate>:<its sha256>, comma separated. That list is one plain string
in the Image. The choices are those of apply-features.sh (MANAGERS):
  own            only the app our builder signs, build/own-certificate.txt
  own+official   that one and the two below
  official       KernelSU-Next's and pershoot's, as the Kbuild of the checked-out commit has it
A kernel with KernelSU-Next has to hold exactly the list of the choice and nothing else that reads
like an entry; a kernel without it must not hold any. Exit status 1 otherwise.
"""
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ENTRY = r"0x[0-9a-f]{1,3}:[0-9a-f]{64}"
LIST = re.compile(rf"{ENTRY}(?:,{ENTRY})*")
# The kernel reads its list with sscanf("%x:%64[^,]"), which takes a size without 0x, in capitals or
# with zeros in front as well. So in the Image everything with 64 hex digits behind a colon counts.
LIKE_AN_ENTRY = re.compile(r"[0-9A-Za-z]*:[0-9A-Fa-f]{64}")
CHOICES = ("own", "own+official", "official")


def own_certificate():
    path = Path(__file__).resolve().parent / "own-certificate.txt"
    lines = [x.strip() for x in path.read_text().splitlines() if x.strip() and not x.lstrip().startswith("#")]
    if len(lines) != 1 or not re.fullmatch(ENTRY, lines[0]) or int(lines[0].split(":")[0], 16) > 1024:
        sys.exit(f"{path} has to hold one line 0x<size>:<sha256> with a size of at most 0x400")
    return lines[0]


def official(checkout):
    """The list upstream's Kbuild has at the commit that is checked out, whatever the working copy says."""
    if not (checkout / ".git").exists():       # else git would answer for the kernel tree around it
        sys.exit(f"{checkout} is no KernelSU-Next checkout")
    git = subprocess.run(["git", "-C", str(checkout), "show", "HEAD:kernel/Kbuild"], capture_output=True, text=True)
    if git.returncode:
        sys.exit(f"{checkout}: {git.stderr.strip()}")
    found = re.findall(r"^KSU_NEXT_MANAGER_LIST := (.*)$", git.stdout, re.M)
    if len(found) != 1 or not LIST.fullmatch(found[0]):
        sys.exit(f"{checkout}: expected one line 'KSU_NEXT_MANAGER_LIST := 0x<size>:<sha256>,...' in kernel/Kbuild, "
                 f"found {found or 'none'}: KernelSU-Next changed it, and this script has to follow")
    return found[0]


def expected(choice, checkout):
    if choice == "own":
        return own_certificate()
    upstream = official(checkout)
    return upstream if choice == "official" else f"{own_certificate()},{upstream}"


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--expected" and args[1] in CHOICES:
        official(Path(args[2]))         # is there still the one Kbuild line that gets replaced?
        print(expected(args[1], Path(args[2])))
        return
    if len(args) not in (1, 2) or (len(args) == 2 and args[1] not in CHOICES):
        sys.exit(__doc__)
    out, choice = Path(args[0]), args[1] if len(args) == 2 else "own"
    try:
        image = (out / "arch/arm64/boot/Image").read_bytes().decode("latin-1")
        config = (out / ".config").read_text()
    except OSError as e:
        sys.exit(f"FAIL: {e}")
    found = LIKE_AN_ENTRY.findall(image)
    has_ksu = re.search(r"^CONFIG_KSU=y$", config, re.M) is not None

    if not has_ksu:
        print(f"no KernelSU-Next in this kernel; certificates of manager apps in the Image: {len(found)}")
        sys.exit("FAIL: a kernel without KernelSU-Next holds a manager's certificate: " + " ".join(found) if found else 0)

    want = expected(choice, (out / "source").resolve() / "KernelSU-Next")
    for item in found:
        whose = "our own app" if item == own_certificate() else "another app" if item in want.split(",") else "AN APP NOBODY CHOSE"
        print(f"obeys {whose}: {item}")
    lists = len(re.findall(rf"(?<![0-9A-Za-z,]){want}\0", image))
    if lists != 1 or found != want.split(","):
        sys.exit(f"FAIL: the Image does not hold exactly the list of the choice '{choice}': {want}")
    print(f"this is the choice '{choice}'")


if __name__ == "__main__":
    main()
