#!/usr/bin/env bash
# Build the modules of a tree whose Image make-image.sh has already built (same <source> <output dir>).
# Nothing here is flashed: the ROM ships its own modules. The baseline's modules are the reference
# for compare-abi.py (what each module imports from the kernel, and with which CRC).
#
#   make-modules.sh <source tree> <output dir> [jobs]
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: make-modules.sh <source tree> <output dir> [jobs]" >&2; exit 1; }
SRC=$(realpath "$1"); OUT=$(realpath "$2"); JOBS=${3:-$(nproc)}
[ -f "$OUT/vmlinux.symvers" ] || { echo "$OUT has no built kernel yet (run make-image.sh first)" >&2; exit 1; }
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
make -C "$SRC" O="$OUT" -j"$JOBS" modules
echo "modules built: $(find "$OUT" -name '*.ko' | wc -l)"
ls -l "$OUT/Module.symvers"
