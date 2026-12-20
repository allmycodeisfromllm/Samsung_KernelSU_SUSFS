#!/usr/bin/env bash
# Choose which manager apps a KernelSU-Next checkout trusts, and pin the version number it reports.
#
#   trust.sh <KernelSU-Next checkout> <own | own+official | official>
#
# The kernel side of KernelSU-Next only obeys a manager app whose certificate is in
# KSU_NEXT_MANAGER_LIST (kernel/Kbuild), as 0x<DER size>:<sha256>,... The line has to be edited:
# Kleaf passes neither environment nor make variables through to Kbuild.
#
#   official      leave it alone: KernelSU-Next's own certificate and pershoot's
#   own+official  add ours, from own-certificate.txt beside this script
#   own           ours only
#
# The version number is the one Kbuild falls back to where it finds no git, as in Kleaf's sandbox.
# Upstream's ksun action fills in a count of dev's tip, while ksud and the app count the commit that
# HEAD branched off dev from. Those differ as soon as dev is ahead of dev-susfs, so the fallback gets
# the second number: app and kernel built from one commit then report one version.
#
# Prints KSU_VERSION, KSU_GIT_TAG, KSU_UAPI and KSU_MANAGER_LIST and appends them to $GITHUB_ENV.
set -euo pipefail

usage="usage: trust.sh <KernelSU-Next checkout> <own|own+official|official>"
src=${1:?$usage} mode=${2:?$usage}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
kbuild=$src/kernel/Kbuild
entry='0x[0-9a-f]{1,3}:[0-9a-f]{64}'

die() { echo "::error::$*"; exit 1; }

# set_line NAME VALUE: replace the only "NAME := ..." line in Kbuild
set_line() {
  [ "$(grep -c "^$1 := " "$kbuild")" = 1 ] || die "expected one '$1 := ' line in $kbuild: KernelSU-Next changed it, trust.sh has to follow"
  sed -i "s|^$1 := .*|$1 := $2|" "$kbuild"
}

case $mode in own | own+official | official) ;; *) die "$usage" ;; esac
[ -f "$kbuild" ] || die "no KernelSU-Next checkout at $src"

# ---- version number ----
base=$(git -C "$src" merge-base HEAD refs/remotes/origin/dev) || die "cannot find where HEAD branched off origin/dev in $src"
count=$(git -C "$src" rev-list --count "$base")
tag=$(git -C "$src" describe --tags --abbrev=0 "$base")
version=$((30000 + count))
set_line KSU_VERSION_FALLBACK "$version"
set_line KSU_VERSION_TAG_FALLBACK "$tag"
uapi=$(sed -nE 's/^static const __u32 KERNEL_SU_UAPI_VERSION = ([0-9]+);.*/\1/p' "$src/uapi/supercall.h" 2>/dev/null || true)
[[ $uapi =~ ^[0-9]+$ ]] || { echo "::warning::no KERNEL_SU_UAPI_VERSION in KernelSU-Next's uapi/supercall.h"; uapi=unknown; }

# ---- trusted managers ----
list=$(sed -n 's/^KSU_NEXT_MANAGER_LIST := //p' "$kbuild")
known=false
if [[ $list =~ ^$entry(,$entry)*$ ]]; then known=true; fi
if [ "$mode" = official ]; then
  # nothing to edit; an empty KSU_MANAGER_LIST only skips the comparison with the built Image
  $known || { echo "no KSU_NEXT_MANAGER_LIST line in $kbuild that trust.sh knows, leaving it as it is"; list=; }
else
  [ -n "$list" ] || die "managers=$mode needs pershoot's KernelSU-Next (susfs=true): this Kbuild has no KSU_NEXT_MANAGER_LIST"
  $known || die "expected KSU_NEXT_MANAGER_LIST := 0x<size>:<sha256>,... in $kbuild, found: $list"
  own=$(sed -E '/^[[:space:]]*(#|$)/d' "$here/own-certificate.txt")
  [ -n "$own" ] || die "managers=$mode, but own-certificate.txt has no certificate yet (README, 'Our own KernelSU-Next manager'). managers=official builds without it"
  [[ $own =~ ^$entry$ ]] && ((${own%%:*} <= 1024)) || die "own-certificate.txt must hold one line 0x<size>:<sha256> with a size of at most 0x400, not: $own"
  if [ "$mode" = own ]; then list=$own; else list=$own,$list; fi
  set_line KSU_NEXT_MANAGER_LIST "$list"
fi

{
  echo "KSU_VERSION=$version"
  echo "KSU_GIT_TAG=$tag"
  echo "KSU_UAPI=$uapi"
  echo "KSU_MANAGER_LIST=$list"
} | tee -a "${GITHUB_ENV:-/dev/null}"
