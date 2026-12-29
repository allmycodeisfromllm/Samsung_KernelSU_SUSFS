#!/usr/bin/env python3
"""What the parts compiled in from their git copies, against build/parts.txt.

    check-parts.py <out dir> [<parts list>]

kbuild keeps the command line of every object in <out dir>/<folder>/.<object>.o.cmd, and with it
the -D<name>=<value> a part's build file passed to the compiler. For each line of the list whose
option is on in <out dir>/.config: at least one object of that folder has the name, and every one
that has it has the listed value. An option that is off is skipped (its part is not in the kernel).
Exit status 0 when all values are the listed ones, 1 otherwise. Reads only.
"""
import re
import sys
from pathlib import Path


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    parts = Path(sys.argv[2]) if len(sys.argv) == 3 else Path(__file__).resolve().parent / "parts.txt"
    on = {line[:-2] for line in (out / ".config").read_text().splitlines() if line.endswith("=y")}
    bad = checked = 0
    for line in parts.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        option, folder, name, want = line.split(maxsplit=3)
        if option not in on:
            print(f"    {option} is off: {name} not checked")
            continue
        checked += 1
        objects = sorted((out / folder).rglob(".*.o.cmd"))
        pattern = re.compile(r"(?:^|\s)-D" + re.escape(name) + r"=(\S+)")
        got = {}
        for f in objects:
            m = pattern.search(f.read_text(errors="replace"))
            if m:
                got.setdefault(m.group(1).replace('\\"', '"'), []).append(f)
        if not objects:
            print(f"BAD {option} is on, but {folder} has no built objects")
            bad += 1
        elif list(got) == [want]:
            print(f"ok  {name} = {want} ({len(got[want])} of the {len(objects)} objects in {folder})")
        else:
            seen = ", ".join(f"{v} ({len(fs)} objects)" for v, fs in got.items())
            print(f"BAD {name}: {want} expected; compiled: {seen or f'not at all (in none of the {len(objects)} objects in {folder})'}")
            bad += 1
    if bad:
        print(f"{bad} of {checked} values differ from {parts}")
    else:
        print(f"all {checked} values the kernel's parts compiled in are those of {parts.name}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
