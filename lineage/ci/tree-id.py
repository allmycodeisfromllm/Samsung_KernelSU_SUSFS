#!/usr/bin/env python3
"""The git tree id of a folder: the same 40 hex digits git would give the folder if it were committed.

  tree-id.py <dir>                  print it
  tree-id.py <dir> <expected id>    exit status 0 only if they agree

Used for the compiler: the folder unpacked from googlesource's archive of
platform/prebuilts/clang/host/linux-x86 has to be the tree that the pinned commit holds, file for file,
with the same executable bits and links. Files are hashed as git blobs ("blob <size>\\0" + content),
links by their target. Empty folders do not exist in git; a folder with nothing but empty folders in
it counts as missing as well. Nothing is written.
"""
import hashlib
import os
import stat
import sys


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).digest()


def tree(path):
    """(raw sha1 of the tree object, or None for a folder git would not record)."""
    entries = []
    with os.scandir(path) as it:
        for e in it:
            st = os.lstat(e.path)
            name = os.fsencode(e.name)
            if stat.S_ISLNK(st.st_mode):
                entries.append((name, b"120000", blob(os.fsencode(os.readlink(e.path)))))
            elif stat.S_ISDIR(st.st_mode):
                sub = tree(e.path)
                if sub is not None:
                    entries.append((name + b"/", b"40000", sub))
            elif stat.S_ISREG(st.st_mode):
                h = hashlib.sha1(b"blob %d\0" % st.st_size)
                with open(e.path, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                entries.append((name, b"100755" if st.st_mode & 0o100 else b"100644", h.digest()))
            else:
                sys.exit(f"{e.path}: neither file, folder nor link")
    if not entries:
        return None
    # git sorts the entries of a tree by name, with a "/" behind the names of folders
    body = b"".join(mode + b" " + name.rstrip(b"/") + b"\0" + sha for name, mode, sha in sorted(entries))
    return hashlib.sha1(b"tree %d\0" % len(body) + body).digest()


def main():
    if len(sys.argv) not in (2, 3) or not os.path.isdir(sys.argv[1]):
        sys.exit(__doc__)
    got = tree(sys.argv[1])
    got = got.hex() if got else "(empty)"
    if len(sys.argv) == 2:
        print(got)
        return
    if got != sys.argv[2]:
        sys.exit(f"{sys.argv[1]} is tree {got}, not {sys.argv[2]}")
    print(f"{sys.argv[1]} is tree {got}")


if __name__ == "__main__":
    main()
