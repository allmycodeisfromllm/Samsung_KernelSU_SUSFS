#!/usr/bin/env python3
"""What do the baseline's modules see of a modified kernel's differences?

  module-view.py <baseline out dir> <modified out dir>

An aid for reviewing a new entry of build/reviewed/*.txt, not a gate. From the dependency files the
baseline's module build left behind (.<object>.o.cmd) it takes every source and header file that
was compiled into a module, and lists
  1. per header the feature tree changed: the modules that include it;
  2. per configuration option that differs: the files compiled into modules that mention it.
A changed header no module includes, and a changed option no such file mentions, cannot change how
a module built from the untouched tree behaves. The rest has to be read: what exactly is
conditional or changed there, and do the modules listed use it?
"""
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # also under python3 -I
import kimage  # noqa: E402


def compiled_into_modules(out, src):
    """{file of the source tree: {module, ...}} for every file a module object was compiled from."""
    out = os.path.realpath(out)
    files = {}
    for folder, _dirs, names in os.walk(out):
        for name in names:
            if not name.endswith(".mod") or name.endswith(".mod.c"):
                continue
            module = name[:-4]
            for obj in open(os.path.join(folder, name)).read().split():
                d, b = os.path.split(obj)
                cmd = os.path.join(out, d, "." + b + ".cmd")
                if not os.path.exists(cmd):
                    sys.exit(f"{cmd} is missing: the baseline's modules have to be built in {out}")
                for tok in re.findall(r"[^\s\\()]+\.[chS]\b", open(cmd).read()):
                    path = os.path.normpath(tok if os.path.isabs(tok) else os.path.join(out, tok))
                    if path.startswith(src + "/"):
                        files.setdefault(os.path.relpath(path, src), set()).add(module)
    return files


def some(names, limit=12):
    names = sorted(names)
    return ", ".join(names[:limit]) + (f" ... ({len(names)})" if len(names) > limit else "")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    base, mod = sys.argv[1], sys.argv[2]
    src = os.path.realpath(os.path.join(base, "source"))
    modsrc = os.path.realpath(os.path.join(mod, "source"))
    files = compiled_into_modules(base, src)
    modules = set().union(*files.values()) if files else set()
    print(f"{len(files)} files of {src} are compiled into the baseline's {len(modules)} modules\n")

    status = subprocess.run(["git", "-C", modsrc, "status", "--porcelain", "--untracked-files=all", "-z"],
                            check=True, capture_output=True).stdout.split(b"\0")
    headers = sorted(e[3:].decode() for e in status if len(e) > 3 and e.endswith(b".h"))
    print(f"1. headers changed in {modsrc}: {len(headers)}")
    for h in headers:
        users = files.get(h, set())
        print(f"   {h}: " + (f"{len(users)} modules: {some(users)}" if users else "no module"))

    b = kimage.parse_config(open(os.path.join(base, ".config")).read())
    m = kimage.parse_config(open(os.path.join(mod, ".config")).read())
    changed = sorted(n for n in b.keys() | m.keys() if b.get(n) != m.get(n))
    print(f"\n2. configuration options that differ: {len(changed)}")
    if changed:
        pattern = re.compile(r"\b(" + "|".join(re.escape(c) for c in changed) + r")\b")
        seen = {}
        for rel in files:
            try:
                text = open(os.path.join(src, rel), errors="replace").read()
            except OSError:
                continue
            for name in set(pattern.findall(text)):
                seen.setdefault(name, []).append(rel)
        quiet = [c for c in changed if c not in seen]
        print(f"   mentioned in no file compiled into a module: {len(quiet)} of them")
        for name in sorted(seen):
            print(f"   {name} ({b.get(name, 'unset')} -> {m.get(name, 'unset')}):")
            for rel in sorted(seen[name]):
                print(f"      {rel}  [{len(files[rel])} modules: {some(files[rel], 5)}]")


if __name__ == "__main__":
    main()
