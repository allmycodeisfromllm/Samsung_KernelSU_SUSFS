#!/usr/bin/env bash
# Every check a modified kernel has to pass before its Image is packed.
#
#   gates.sh <baseline out dir> <modified out dir>
#   gates.sh --passed <record> <sha256 of an Image>    is this the record of that Image, and of all the
#                                                      gates there are now? Says when it passed
#
# MANAGERS=own|own+official|official says which manager apps a kernel with KernelSU-Next has to obey
# (default own, see apply-features.sh); it has to be the choice the kernel was built with.
# ROOT=ksun|apatch|none says which root solution the kernel has to have (default ksun): KernelSU-Next;
# the base kernel for APatch (APATCH=true of apply-features.sh: no KernelSU, symbols for APatch, init
# memory kept); or none of the two.
# ROMS says whose drivers the kernel has to load: the newest list ../roms/<name>-<date>.needs of each
# name (default "official own": LineageOS's own build, and our own ROM, whose drivers were built for a
# kernel with user namespaces).
# The gate parts holds what KernelSU-Next, Baseband Guard and NoMount compiled in from their git copies
# (version, origin, commit, number of commits) against parts.txt next to this script, the values of
# their pins.
#
# The baseline out dir must hold the untouched kernel and its modules (make-image.sh + make-modules.sh)
# and must have passed check-nightly.py, which ties it to the kernel of a published ROM build.
# Exit status 0 only if every gate passes. A pass is recorded next to the Image
# (arch/arm64/boot/Image.gates-passed, with the Image's sha256 and the names of the gates); pack.sh
# packs no other Image, and none whose record is older than one of the gates.
set -uo pipefail
GATES="published baseline-files modified-files commit exports layouts headers generated protected closed-range managers parts root type-data rom-drivers"
if [ $# -eq 3 ] && [ "$1" = --passed ]; then
  [ -f "$2" ] || { echo "there is no record of passing build/gates.sh: $2 is missing"; exit 1; }
  [ "$(head -n 1 "$2" | cut -d' ' -f1)" = "$3" ] || { echo "$2 is the record of another Image"; exit 1; }
  has=" $(sed -n 's/^gates: //p' "$2") "; for g in $GATES; do case $has in *" $g "*) ;; *) missing="${missing:-} $g";; esac; done
  [ -z "${missing:-}" ] || { echo "$2 is older than today's gates.sh and says nothing about:$missing"; exit 1; }
  tail -n 1 "$2"; exit 0
fi
[ $# -eq 2 ] || { echo "usage: gates.sh <baseline out dir> <modified out dir>" >&2; exit 1; }
MANAGERS=${MANAGERS:-own}
ROOT=${ROOT:-ksun}
ROMS=${ROMS:-official own}
case $ROOT in ksun|apatch|none) ;; *) echo "ROOT must be ksun, apatch or none, not '$ROOT'" >&2; exit 1;; esac
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROMDIR=$(realpath -m "$HERE/../roms")
BASE=$(realpath "$1"); MOD=$(realpath "$2"); failed=(); ran=()
export PYTHONDONTWRITEBYTECODE=1
RECORD=$MOD/arch/arm64/boot/Image.gates-passed
rm -f "$RECORD"          # an earlier pass says nothing about the files that are there now

gate() { # <name, as in GATES> <title> <command...>
  printf '\n######## %s\n' "$2"; local title=$2; ran+=("$1"); shift 2
  "$@" || failed+=("$title")
}

same_source() {
  local b m
  b=$(cat "$BASE/include/config/kernel.release") && m=$(cat "$MOD/include/config/kernel.release") || return 1
  echo "baseline $b, modified $m"
  echo "$b" | grep -Eq '^[0-9][0-9.]*-g[0-9a-f]{12}$' || { echo "the baseline release does not name its commit"; return 1; }
  case $m in "$b"|"$b"-*) ;; *) echo "the modified kernel is not built from the baseline's kernel commit"; return 1;; esac
}
changed_headers() {
  local bs ms
  bs=$(readlink -f "$BASE/source") && ms=$(readlink -f "$MOD/source") && [ -d "$bs" ] && [ -d "$ms" ] \
    || { echo "the output dirs do not point at their source trees (no 'source' link)"; return 1; }
  python3 "$HERE/compare-headers.py" "$bs" "$ms" --expect "$HERE/reviewed/headers.txt" --built "$MOD/arch/arm64/boot/Image"
}
generated_headers() {
  local f rc=0
  for f in include/generated/asm-offsets.h include/generated/bounds.h include/generated/timeconst.h \
           arch/arm64/include/generated/asm/cpucaps.h arch/arm64/include/generated/asm/sysreg-defs.h; do
    if [ -f "$BASE/$f" ] && cmp -s "$BASE/$f" "$MOD/$f"; then echo "identical: $f"; else echo "DIFFERENT or missing: $f"; rc=1; fi
  done
  return $rc
}
matched_nightly() {
  local note=$BASE/nightly-matched.txt sum
  sum=$(sha256sum "$BASE/arch/arm64/boot/Image" | cut -d' ' -f1) || return 1
  NIGHTLIES=$(awk -v s="$sum" '$3 == s { print $1 }' "$note" 2>/dev/null | sort -u | tr '\n' ' ')
  if [ -n "$NIGHTLIES" ]; then echo "this baseline Image matched the kernel of: $NIGHTLIES"
  else echo "this baseline has not been compared with a published LineageOS build: run check-nightly.py $BASE"; return 1; fi
}
root_solution() {
  local cfg=$MOD/.config ksu=no kept=no c rc=0
  grep -qx 'CONFIG_KSU=y' "$cfg" && ksu=yes
  # the message of patches/0004 (apply-features.sh APATCH=true), in the Image as it is printed
  grep -qa 'Keeping unused kernel memory: %ldK (for APatch)' "$MOD/arch/arm64/boot/Image" && kept=yes
  echo "KernelSU-Next: $ksu; init memory kept for APatch: $kept"
  case $ROOT in
    ksun)
      [ $ksu = yes ] || { echo "a KernelSU-Next kernel without CONFIG_KSU"; rc=1; }
      [ $kept = no ] || { echo "the APatch patch is in a KernelSU-Next kernel"; rc=1; } ;;
    apatch)
      [ $ksu = no ] || { echo "CONFIG_KSU is on: a base kernel for APatch must not carry KernelSU (two root solutions conflict)"; rc=1; }
      [ $kept = yes ] || { echo "the APatch patch is missing: patched with APatch, this kernel would crash some time after Android has started"; rc=1; }
      for c in CONFIG_KALLSYMS CONFIG_KALLSYMS_ALL; do
        grep -qx "$c=y" "$cfg" && echo "$c=y" || { echo "$c is off: APatch finds the kernel's functions through it"; rc=1; }
      done ;;
    none)
      [ $ksu = no ] || { echo "CONFIG_KSU is on in a kernel without root"; rc=1; }
      [ $kept = no ] || { echo "the APatch patch is in a kernel without root"; rc=1; } ;;
  esac
  return $rc
}
type_data() {
  # btf_module_notify() in kernel/bpf/btf.c: a driver whose type data (BTF) does not build on this
  # kernel's is loaded without it, or refused (-EINVAL), as CONFIG_MODULE_ALLOW_BTF_MISMATCH says. A
  # rebuilt kernel never has the type data of the ROM's kernel. Each of the two messages is only in
  # an Image that takes its way, so the Image is read, and the configuration next to it.
  local cfg=$MOD/.config image=$MOD/arch/arm64/boot/Image loads=no refuses=no rc=0
  grep -qa 'Kernel module BTF mismatch detected' "$image" && loads=yes
  grep -qa 'failed to validate module \[%s\] BTF' "$image" && refuses=yes
  echo "a driver with other type data is loaded: $loads; refused: $refuses"
  if ! grep -qx 'CONFIG_DEBUG_INFO_BTF_MODULES=y' "$cfg"; then
    echo "CONFIG_DEBUG_INFO_BTF_MODULES is off: this kernel does not look at the type data of drivers"
    [ $refuses = no ] || { echo "but the Image does: it is not the one of this configuration"; rc=1; }
    return $rc
  fi
  grep -qx 'CONFIG_MODULE_ALLOW_BTF_MISMATCH=y' "$cfg" || { echo "CONFIG_MODULE_ALLOW_BTF_MISMATCH is off: this kernel would refuse the ROM's drivers, and the phone would not start"; rc=1; }
  [ $loads = yes ] && [ $refuses = no ] || { echo "the Image would refuse the ROM's drivers"; rc=1; }
  return $rc
}
rom_drivers() {
  local name list rc=0
  FITS=""
  set -f; set -- $ROMS; set +f
  [ $# -gt 0 ] || { echo "ROMS names no ROM"; return 1; }
  for name in "$@"; do
    [[ $name =~ ^[a-z0-9-]+$ ]] || { echo "'$name' is not the name of a ROM (letters, digits, '-')"; rc=1; continue; }
    # the newest list of that ROM: <name>-<yyyymmdd>.needs only, so that "own" does not pick a list
    # of a ROM named "own-beta"
    list=$(find "$ROMDIR" -maxdepth 1 -regextype posix-extended -regex ".*/$name-[0-9]{8}\.needs" 2>/dev/null | sort | tail -n 1)
    if [ -z "$list" ]; then echo "no list of the drivers of '$name' in $ROMDIR"; rc=1; continue; fi
    echo "== ${list#"$ROMDIR"/}"
    if python3 "$HERE/rom-needs.py" check "$list" "$MOD"; then
      FITS="${FITS:+$FITS, }$(sed -n 's/^# rom-needs: //p' "$list" | head -n 1)"
    else
      rc=1
    fi
  done
  return $rc
}

gate published "the baseline is the kernel of a published build" matched_nightly
gate baseline-files "the baseline's files belong to one build" python3 "$HERE/check-outdir.py" "$BASE"
gate modified-files "the modified kernel's files belong to one build" python3 "$HERE/check-outdir.py" "$MOD"
gate commit "same kernel commit as the baseline" same_source
gate exports "exports, module imports, configuration" python3 "$HERE/compare-abi.py" "$BASE" "$MOD" --config-reviewed "$HERE/reviewed/config.txt"
gate layouts "type layouts" python3 "$HERE/compare-layout.py" "$BASE/vmlinux" "$MOD/vmlinux" --expect "$HERE/reviewed/layout.txt"
gate headers "changed header files" changed_headers
gate generated "offsets and constants generated for assembly code: unchanged" generated_headers
gate protected "no protected exports, same unprotected list (the ROM's GKI modules count as unsigned)" python3 "$HERE/check-protected.py" "$BASE" "$MOD"
gate closed-range "what the bootloader closes to devices ends before memory the kernel gives back" python3 "$HERE/check-closed-range.py" "$BASE" "$MOD"
gate managers "the manager apps the kernel obeys are the ones chosen (MANAGERS=$MANAGERS)" python3 "$HERE/check-managers.py" "$MOD" "$MANAGERS"
gate parts "what the parts compiled in from their git copies is what their pins give (build/parts.txt)" python3 "$HERE/check-parts.py" "$MOD"
gate root "the root solution is the one chosen (ROOT=$ROOT)" root_solution
gate type-data "drivers whose type data is of another build are loaded" type_data
gate rom-drivers "the drivers the ROMs bring find what they need (ROMS=$ROMS)" rom_drivers

echo
[ "${ran[*]}" = "$GATES" ] || failed+=("the list GATES at the top of this script is not that of the gates that ran: ${ran[*]}")
if [ ${#failed[@]} -gt 0 ]; then
  printf 'GATE FAILED: %s\n' "${failed[@]}"
  exit 1
fi
sum=$(sha256sum "$MOD/arch/arm64/boot/Image" | cut -d' ' -f1) || exit 1
{
  echo "$sum  Image"
  echo "gates: $GATES"
  echo "release $(cat "$MOD/include/config/kernel.release"), baseline $(cat "$BASE/include/config/kernel.release")"
  echo "baseline matched LineageOS build(s) ${NIGHTLIES% }"
  if grep -qx 'CONFIG_KSU=y' "$MOD/.config"; then echo "KernelSU-Next obeys managers: $MANAGERS"; else echo "no KernelSU-Next"; fi
  echo "root solution: $ROOT"
  echo "the drivers of these ROMs find what they need: $FITS"
  echo "passed $(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$RECORD" || exit 1
echo "ALL GATES PASSED for $MOD"
echo "Image sha256 $sum (recorded in ${RECORD#"$MOD"/})"
