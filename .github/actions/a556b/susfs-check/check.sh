#!/usr/bin/env bash
# Stop unless all of SUSFS is in the kernel tree ($COMMON), with pershoot's commits for KernelSU-Next.
#
#   check.sh <susfs4ksu clone>     the clone WildKernels' susfs-patches step has worked with
#
# SUSFS is simonpunk's. pershoot keeps a few commits of his own on top of it, made for the KernelSU-Next
# that is built here. The kernel compiles without them too, so nothing else would tell.
# Says what SUSFS was made from as revision= in $GITHUB_OUTPUT, for the summary and the release notes.
set -euo pipefail
: "${COMMON:?the kernel tree}"
clone=${1:?usage: check.sh <susfs4ksu clone>}
die() { echo "::error::$*"; exit 1; }

bash "$(dirname "${BASH_SOURCE[0]}")/../build/rejects.sh"

[ -d "$clone/.git" ] || die "there is no susfs4ksu clone at $clone, so WildKernels' susfs-patches step has changed"
tip() {  # tip OWNER BRANCH: the newest commit, fetched with enough history to see where two branches part
  git -C "$clone" fetch -q --depth 200 "https://gitlab.com/$1/susfs4ksu" "$2" && git -C "$clone" rev-parse FETCH_HEAD
}
simonpunk=$(tip simonpunk gki-android14-6.1)
pershoot=$(tip pershoot gki-android14-6.1-dev)

# A commit that is copied to another branch gets a new name, but keeps its date, author and title.
commits() { git -C "$clone" log --no-merges --date=short --format='%ad %an: %s' "$1"; }
own=$(commits "$simonpunk..$pershoot")
[ -n "$own" ] || die "pershoot's branch gki-android14-6.1-dev has no commits of its own any more. Look where they are now"
echo "$own"
missing=$(grep -vxFf <(commits HEAD) <<< "$own" || true)
[ -z "$missing" ] || die "WildKernels' susfs-patches step has left out commits that pershoot made for KernelSU-Next: ${missing//$'\n'/; }"

# The clone has them. The kernel gets copies of its files, and a patch.
for f in "$clone"/kernel_patches/{fs,include/linux}/*; do
  copy=${f#"$clone"/kernel_patches/}
  cmp -s "$f" "$COMMON/$copy" || die "$copy in the kernel tree is not the one from susfs4ksu"
done
# patch leaves no .rej file for what it skips because a file does not exist or the patch is damaged. So
# every line the patch adds is looked up, and has to be there as often as the patch adds it.
lost=$(awk -v tree="$COMMON/" '
  /^\+\+\+ / { file = substr($2, 3); split("", has); while ((getline line < (tree file)) > 0) has[line]++; close(tree file); next }
  /^\+/ && has[substr($0, 2)]-- < 1 { print file ": " substr($0, 2) }
' "$clone/kernel_patches/50_add_susfs_in_gki-android14-6.1.patch")
[ -z "$lost" ] || { echo "$lost"; die "$(wc -l <<< "$lost") lines of the SUSFS patch are not in the kernel tree (in $(cut -d: -f1 <<< "$lost" | sort -u | xargs))"; }

version=$(sed -n '/^#define SUSFS_VERSION "/ { s/.*"\(.*\)".*/\1/p; q }' "$COMMON/include/linux/susfs.h")
revision="https://gitlab.com/simonpunk/susfs4ksu $(git -C "$clone" merge-base HEAD "$simonpunk") ($version) with $(wc -l <<< "$own") commits from https://gitlab.com/pershoot/susfs4ksu $pershoot"
echo "$revision"
echo "revision=$revision" >> "${GITHUB_OUTPUT:-/dev/null}"
