#!/usr/bin/env bash
# Put KernelSU-Next into the kernel tree ($COMMON) and switch it on in $GKI_DEFCONFIG.
#
#   add.sh <true | false>     with SUSFS (pershoot's dev-susfs branch) or without (the official dev)
#
# The version number and the trusted managers come afterwards, from ksun-managers/trust.sh.
set -euo pipefail
: "${COMMON:?the kernel tree}" "${GKI_DEFCONFIG:?the settings the features go into}"

case ${1:-} in
  true) owner=pershoot branch=dev-susfs ;;
  false) owner=KernelSU-Next branch=dev ;;
  *) echo "::error::usage: add.sh <true | false>, not '${1:-}'"; exit 1 ;;
esac

cd "$COMMON"
curl -fsSL "https://raw.githubusercontent.com/$owner/KernelSU-Next/$branch/kernel/setup.sh" | bash -s "$branch"
# If setup.sh cannot check the branch out it only says so and goes on with the default branch.
head=$(git -C KernelSU-Next rev-parse HEAD)
tip=$(git -C KernelSU-Next rev-parse "refs/remotes/origin/$branch")
[ "$head" = "$tip" ] || { echo "::error::KernelSU-Next is at $head, not at the tip of $owner's $branch"; exit 1; }

scripts/config --file "$GKI_DEFCONFIG" --enable CONFIG_KSU
if [ "$1" = true ]; then
  # Workarounds for Samsung's KDP, RKP and DEFEX. This kernel is built without all three (configs).
  for c in KDP RKP DEFEX NO_PATCH_TEXT; do
    scripts/config --file "$GKI_DEFCONFIG" --disable "CONFIG_KSU_SAMSUNG_$c"
  done
fi
