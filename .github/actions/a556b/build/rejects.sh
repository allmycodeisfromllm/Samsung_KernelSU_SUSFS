#!/usr/bin/env bash
# Stop if a patch was only applied in part. For every part that does not fit, patch leaves a .rej file in
# the kernel tree ($COMMON). It also fails, but WildKernels' SUSFS step ignores that, and the kernel may
# still compile without the missing part. Runs after that step and again before the compiler.
set -euo pipefail
cd "${COMMON:?the kernel tree}"
rejects=$(find . -type f -name '*.rej' -printf '%P\n' | sort)
[ -n "$rejects" ] || exit 0
while read -r r; do echo "== $r"; cat "$r"; done <<< "$rejects"
echo "::error::parts of a patch do not fit this kernel and were left out:" $rejects
exit 1
