#!/usr/bin/env python3
"""Which header files does a feature tree change?

  compare-headers.py <baseline source tree> <modified source tree> [--expect FILE]

Constants, macros and inline functions in headers are compiled into the ROM's modules as they stand
in the untouched tree. A changed value shows up in no symbol CRC and in no type description, so
every changed header has to be read with one question: does a prebuilt module use what changed?

Both trees must be git checkouts of the same commit; the baseline must be untouched and the
modified one carries its changes uncommitted (what apply-features.sh leaves). Lists every *.h that
is modified, new or deleted there, with a digest of its new content. Component repositories copied
into the tree (KernelSU-Next and the like) are not descended into: their headers are private to
code that is built into the kernel.

--expect FILE  the reviewed headers, one per line: "<path> <digest>  # reason" (a path may appear
               with several digests). Exit status 1 if a changed header is not listed with its digest.
--built FILE   the kernel image built from the modified tree. Exit status 1 if any header in the
               tree is newer than it: then the tree is no longer what was compiled, and a review of
               the tree says nothing about that image.
"""
import hashlib
import os
import subprocess
import sys
from pathlib import Path


def git(tree, *args):
    return subprocess.run(["git", "-C", str(tree), *args], check=True, capture_output=True).stdout


def main():
    args = sys.argv[1:]
    reviewed = None
    if "--expect" in args:
        i = args.index("--expect")
        if i + 1 >= len(args):
            sys.exit(__doc__)
        reviewed = set()
        for n, line in enumerate(Path(args[i + 1]).read_text().splitlines(), 1):
            words = line.split("#")[0].split()
            if not words:
                continue
            if len(words) != 2:
                sys.exit(f"{args[i + 1]}:{n}: expected '<path> <digest>  # reason'")
            reviewed.add((words[0], words[1]))
        args = args[:i] + args[i + 2:]
    built = None
    if "--built" in args:
        i = args.index("--built")
        if i + 1 >= len(args):
            sys.exit(__doc__)
        built = Path(args[i + 1])
        args = args[:i] + args[i + 2:]
    if len(args) != 2:
        sys.exit(__doc__)
    base, mod = Path(args[0]), Path(args[1])
    if git(base, "rev-parse", "HEAD") != git(mod, "rev-parse", "HEAD"):
        sys.exit("the two trees are not checkouts of the same commit")
    if git(base, "status", "--porcelain", "--untracked-files=no").strip():
        sys.exit(f"{base} has local changes: it is not the baseline")

    changed = []
    for entry in git(mod, "status", "--porcelain", "--untracked-files=all", "-z").split(b"\0"):
        if len(entry) < 4:
            continue
        state, path = entry[:2].decode(), entry[3:].decode()
        if not path.endswith(".h"):
            continue
        f = mod / path
        digest = hashlib.sha256(f.read_bytes()).hexdigest()[:16] if f.is_file() else "deleted"
        changed.append((path, digest, {"??": "new"}.get(state, "deleted" if "D" in state else "modified")))
    changed.sort()
    print(f"headers changed against the baseline: {len(changed)}")
    for path, digest, what in changed:
        print(f"  {path} {digest}  ({what})")
    bad = False
    if built is not None:
        limit = built.stat().st_mtime
        newer = []
        for folder, dirs, files in os.walk(mod):
            dirs[:] = [d for d in dirs if d != ".git"]
            newer += [os.path.join(folder, f) for f in files
                      if f.endswith(".h") and os.lstat(os.path.join(folder, f)).st_mtime > limit]
        if newer:
            bad = True
            print(f"CHANGED AFTER THE BUILD: {len(newer)} header(s) in {mod} are newer than {built}, "
                  f"for example {os.path.relpath(sorted(newer)[0], mod)}: build again before trusting this check")
        else:
            print(f"no header in the tree is newer than {built.name}")
    if reviewed is not None:
        unknown = [(p, d) for p, d, _ in changed if (p, d) not in reviewed]
        for p, d in unknown:
            print(f"NOT REVIEWED: {p} {d}")
        if unknown:
            bad = True
        else:
            print("every changed header is a reviewed one")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
