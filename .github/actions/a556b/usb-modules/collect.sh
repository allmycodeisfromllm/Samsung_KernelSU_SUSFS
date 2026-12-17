#!/usr/bin/env bash
# Collect Samsung's five USB modules from a Kleaf build made with CONFIG_DISABLE_LOCKSCREEN_USB_RESTRICTION,
# check them against the stock modules they replace (ko_abi.py) and leave them in a folder whose name
# says what they are for:
#   <out dir>/<name>-USB-lockscreen-modules-for-<firmware>                the check passed
#   <out dir>/<name>-USB-lockscreen-modules-for-<firmware>-CHECK-FAILED   for a look, never for flashing
# action.yml and scripts/build-locally.sh both run it, so CI and local builds behave the same.
#
#   collect.sh <ikconfig.txt> <Kleaf output dir> <out dir> <name> [<build note for README.txt>]
#
# Exit 0 = passed, 1 = the check failed (the -CHECK-FAILED folder is there), 2 = could not collect or
# check (no folder). With $GITHUB_OUTPUT set it also writes dir=, artifact=, result= and firmware=.
set -eEuo pipefail

REFERENCE=stock-A556BXXSABYI1.json
MODULES="drivers/usb/notify/usb_notify_layer.ko drivers/usb/notify/usb_notifier.ko
  drivers/usb/typec/manager/usb_typec_manager.ko drivers/usb/typec/sm/sm5714/pdic_sm5714.ko
  drivers/usb/typec/slsi/s2mf301/pdic_s2mf301.ko"

die() {
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::error::$*"; else echo "error: $*"; fi >&2
  exit 2
}
# anything unexpected is an error too, never a check verdict
trap 'die "collect.sh: line $LINENO failed"' ERR
[ $# -ge 4 ] && [ $# -le 5 ] || die "usage: collect.sh <ikconfig.txt> <Kleaf output dir> <out dir> <name> [<build note>]"
IKCONFIG=$1 KB=$2 OUT=$3 NAME=$4 NOTE=${5:-}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
FIRMWARE=${REFERENCE#stock-}; FIRMWARE=${FIRMWARE%.json}
BASE=$NAME-USB-lockscreen-modules-for-$FIRMWARE

# the option must be in the config the Image, and so every module, was built with
grep -qx 'CONFIG_DISABLE_LOCKSCREEN_USB_RESTRICTION=y' "$IKCONFIG" \
  || die "CONFIG_DISABLE_LOCKSCREEN_USB_RESTRICTION=y is not in the built kernel's config ($IKCONFIG)"
[ -d "$OUT" ] || die "$OUT: no such folder"
rm -rf "${OUT:?}/$BASE" "${OUT:?}/$BASE-CHECK-FAILED"
W=$(mktemp -d "$OUT/.$BASE.XXXXXX")
trap 'rm -rf "$W"' EXIT
# Kleaf's module_outs keep their source path; like the stock ones they are stripped and unsigned
for m in $MODULES; do
  cp -L "$KB/$m" "$W/" || die "$m is not in $KB"
done
(cd "$W" && sha256sum -- *.ko > SHA256SUMS && cat SHA256SUMS)
rc=0
python3 -I "$HERE/ko_abi.py" check "$HERE/$REFERENCE" "$W" > "$W/abi-check.txt" || rc=$?
cat "$W/abi-check.txt"
# a verdict only counts with its RESULT line: a crash of the checker is no FAIL
case "$rc:$(tail -n1 "$W/abi-check.txt")" in
  "0:RESULT: PASS "*) result=PASS dir=$OUT/$BASE ;;
  "1:RESULT: FAIL "*) result=FAIL dir=$OUT/$BASE-CHECK-FAILED ;;
  *) die "ko_abi.py could not run the check (exit $rc)" ;;
esac
note=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["note"])' "$HERE/$REFERENCE")
cat > "$W/README.txt" <<EOF
SM-A556B firmware $FIRMWARE: Samsung's lock-screen USB restriction switched off
(CONFIG_DISABLE_LOCKSCREEN_USB_RESTRICTION=y)
$NOTE

These five modules replace the same-named stock modules in the "dlkm" vendor ramdisk of
vendor_boot (lib/modules/). They are not part of the AnyKernel3 zip, which writes boot_a only,
and they do not belong in vendor_dlkm.

Check against the stock modules of $FIRMWARE: $result
Reference: $note
abi-check.txt has the details: imports and exports with their CRCs, struct module size,
depends and alias. PASS means they are drop-in replacements: the kernel and the other stock modules
of $FIRMWARE accept them as they accept Samsung's (the notes in abi-check.txt list the symbols they
no longer use or newly take from a module they already depend on). For any other firmware they are
unchecked.

To put them into a vendor_boot image (stock, or one with a custom recovery in it), use dlkm_swap.py
next to ko_abi.py in the builder (.github/actions/a556b/usb-modules/). It refuses unless that image
is the vendor_boot of $FIRMWARE with the stock modules (by their sha256) and these modules are
drop-in replacements for them, and it changes nothing else. A module that fails to load in
vendor_boot's first stage stops the boot: keep a copy of the vendor_boot image you change,
flashing it back undoes it.
EOF
chmod 755 "$W"
mv -T "$W" "$dir"
trap - EXIT
echo "$result: $dir"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  { echo "dir=$dir"; echo "artifact=${dir##*/}"; echo "result=$result"; echo "firmware=$FIRMWARE"; } >> "$GITHUB_OUTPUT"
fi
[ "$result" = PASS ] || exit 1
