#!/usr/bin/env bash
# Build arch/arm64/boot/Image from a LineageOS a55x kernel tree with the host LLVM toolchain.
#
#   make-image.sh <source tree> <output dir> [jobs]
#
# The recipe is LineageOS's own (a55x_defconfig, olddefconfig, make Image with LLVM=1 LLVM_IAS=1).
# Differences from a nightly build:
#   - the compiler is the clang in PATH; the nightlies use AOSP clang r596125 (22.0.2). Symbol CRCs
#     and kCFI type hashes do not depend on it (checked: see check-nightly.py and the README).
#   - CONFIG_WERROR is switched off, because a newer compiler may warn about code the nightly's
#     accepts. That only drops -Werror; the built code and the CRCs are the same.
# Nothing in the source tree is modified; everything is written to the output dir. Use a new output
# dir for a tree whose feature set changed.
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: make-image.sh <source tree> <output dir> [jobs]" >&2; exit 1; }
SRC=$(realpath "$1"); OUT=$(realpath -m "$2"); JOBS=${3:-$(nproc)}
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"

has_protected_list() {
  [ -n "$(find "$SRC/android" -maxdepth 1 -name 'abi_gki_protected_exports_*' -print -quit 2>/dev/null)" ]
}

mkdir -p "$OUT"
# The header with the protected exports is regenerated only when the list in the source is newer
# than it, and its generator reuses a leftover copy of the list. In an output dir that was used
# before the list was removed from the source, both would silently keep the old symbols.
if ! has_protected_list; then
  rm -f "$OUT/include/generated/gki_module_protected_exports.h" "$OUT/include/config/abi_gki_protected_exports"
fi
make -C "$SRC" O="$OUT" a55x_defconfig
"$SRC/scripts/config" --file "$OUT/.config" -d WERROR
make -C "$SRC" O="$OUT" olddefconfig
make -C "$SRC" O="$OUT" -j"$JOBS" Image

ls -l "$OUT/arch/arm64/boot/Image" "$OUT/vmlinux.symvers"
# The Image also holds a placeholder banner without build number and date; the real one has "#<n>".
# No "grep -m1": it would close the pipe early and pipefail would report strings' SIGPIPE.
banner=$(strings "$OUT/arch/arm64/boot/Image" | grep '^Linux version .* #[0-9]' || true)
echo "${banner%%$'\n'*}"
protected=$(grep -c '^[[:space:]]*"' "$OUT/include/generated/gki_module_protected_exports.h" || true)
echo "protected exports compiled in: $protected"
if ! has_protected_list && [ "$protected" != 0 ]; then
  echo "the source has no protected-exports list, yet the kernel was built with $protected entries" >&2
  exit 1
fi
