#!/usr/bin/env bash
# Apply the A556B builder's feature set to a pristine LineageOS a55x kernel tree (lineage-24.0, 6.1).
#
#   apply-features.sh <kernel tree>
#
# The steps and their order are those of allmycodeisfromllm/Samsung_KernelSU_SUSFS, branch a556b
# (scripts/build-locally.sh). The LineageOS-specific parts, and the pins of SUSFS, Baseband Guard and
# kernel_patches, are those of WildKernels' own SM-A556X-LOS24.0 job (branch bakasu-three-roots, run
# 50146730478, which built). KernelSU-Next and NoMount are at the versions of our everyday One UI
# kernel (builder run 50669607084 of 2026-12-20): KernelSU-Next at the commit our own manager app was
# built from, so that app and kernel have one version (33767, UAPI 7), and NoMount v2.4.0.
# Deliberate differences from that job:
#   - its optimization step also sets options; none of them is set here, as in our builder:
#     HZ=100 (the ROM's prebuilt modules are compiled for HZ=250), PM_AUTOSLEEP, SUSPEND_SKIP_SYNC,
#     WQ_POWER_EFFICIENT_DEFAULT, INPUT_JOYDEV, JOYSTICK_XPAD_FF, JOYSTICK_XPAD_LEDS, NINTENDO_FF
#   - no USB-Arsenal patches (drivers/usb/gadget); our builder does not have them
#   - no "sed check_defconfig" on build.config.gki: only the Kleaf/build.sh flow reads that file
#   - CONFIG_KPM and CONFIG_NETFILTER_XT_TARGET_REJECT, which both builders write, are no Kconfig
#     symbols in this tree; the two real REJECT targets are set instead (they are =y already)
#   - nothing is piped from the network into a shell: the clone/symlink/Makefile/Kconfig edits of the
#     three upstream setup scripts are done here, from the pinned clones in $DEPS
#   - every patch has to apply without rejects (the upstream job tolerates a failing SUSFS patch)
#
# In every kernel, without a switch: the fixes LineageOS's kernel lacks (../patches, FIXES below), and
# CONFIG_MODULE_ALLOW_BTF_MISMATCH, without which a rebuilt kernel refuses the ROM's drivers.
#
# The tree must be an untouched checkout. To start over (-ff: the component repos copied into the
# tree are git repositories, which a single -f leaves alone):
#   git -C <tree> reset -q --hard && git -C <tree> clean -ffdxq
# Do not commit in a feature tree: the kernel release carries the commit of HEAD, and the flash zip
# uses it to check that the ROM was built from the same LineageOS kernel commit.
#
# Environment (all optional):
#   DEPS           directory with the pinned clones                       [<this script>/../deps]
#   KERNEL_SUFFIX  appended to uname -r                                   [-Wild]
#   KSUN SUSFS NOMOUNT BBG UNICODEFIX DROIDSPACE MACVLAN NTSYNC BBRV3 IPV6_NAT TTL OPTIMIZATION
#                  feature switches, "true"/"false"                       [all true]
#                  KSUN=true needs SUSFS=true (the pinned KernelSU-Next is the SUSFS fork);
#                  SUSFS and NOMOUNT need KSUN=true
#   MANAGERS       which manager apps the KernelSU-Next kernel obeys                   [own]
#                    own           only the app our builder signs (build/own-certificate.txt)
#                    own+official  that one, KernelSU-Next's and pershoot's
#                    official      KernelSU-Next's and pershoot's, as upstream has it
#                  gates.sh asks for the same choice and holds the built Image against it
#   ROOTLESS=true  shorthand for KSUN=false SUSFS=false NOMOUNT=false: no root solution in the kernel
#                  ("true"/"false"; refused together with one of the three set to true)
#   APATCH=true    the base kernel for APatch: ROOTLESS=true, plus ../patches/0004, which keeps the
#                  init memory reserved. An Image that APatch has patched makes the bootloader close
#                  that memory to all devices (see check-closed-range.py), and without the patch the
#                  storage would sooner or later be told to use it: Android crashes ("true"/"false")
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPS=$(realpath "${DEPS:-$HERE/../deps}")
KERNEL_SUFFIX=${KERNEL_SUFFIX--Wild}
ROOTLESS=${ROOTLESS:-false}
APATCH=${APATCH:-false}
case $ROOTLESS in true|false) ;; *) echo "apply-features: ROOTLESS must be true or false, not '$ROOTLESS'" >&2; exit 1;; esac
case $APATCH in true|false) ;; *) echo "apply-features: APATCH must be true or false, not '$APATCH'" >&2; exit 1;; esac
if [ "$ROOTLESS" = true ] || [ "$APATCH" = true ]; then
  for v in KSUN SUSFS NOMOUNT; do
    eval "val=\${$v:-false}"
    [ "$val" = false ] || { echo "apply-features: $([ "$APATCH" = true ] && echo APATCH || echo ROOTLESS)=true contradicts $v=$val" >&2; exit 1; }
  done
  KSUN=false; SUSFS=false; NOMOUNT=false
fi
MANAGERS=${MANAGERS:-own}
case $MANAGERS in own|own+official|official) ;; *) echo "apply-features: MANAGERS must be own, own+official or official, not '$MANAGERS'" >&2; exit 1;; esac
# The suffix becomes part of the kernel release (uname -r, module directory name).
[[ $KERNEL_SUFFIX =~ ^(-[A-Za-z0-9._-]+)?$ ]] \
  || { echo "apply-features: KERNEL_SUFFIX must be empty or '-' followed by letters, digits, '.', '_', '-'" >&2; exit 1; }
for v in KSUN SUSFS NOMOUNT BBG UNICODEFIX DROIDSPACE MACVLAN NTSYNC BBRV3 IPV6_NAT TTL OPTIMIZATION; do
  eval ": \${$v:=true}"
  eval "val=\$$v"
  case $val in true|false) ;; *) echo "apply-features: $v must be true or false, not '$val'" >&2; exit 1;; esac
done

# --- pins (see the header) ------------------------------------------------------------------------
LOS_COMMIT=${LOS_COMMIT:-9032d07c2a106fc0eb40b9b5e987a51480ea11b0}   # LineageOS/android_kernel_samsung_a55x lineage-24.0
KERNEL_PATCHES_PIN=14baf6a7b405cb60405cbbed4dfa6909003cca33          # WildKernels/kernel_patches
KSU_PIN=ca03c0f9b08dbf74694f3f5480bb39c9df3c43f2                     # pershoot/KernelSU-Next dev-susfs of 2026-12-20 (33767)
SUSFS_BASE=3861d6ae36403d6bcc89187aaf81e6670e76a8e0                  # simonpunk/susfs4ksu gki-android14-6.1
SUSFS_PIN=2a35334b3af665f6f98fb1246cd9f70dd810e12d                   # pershoot/susfs4ksu gki-android14-6.1-dev = base + 4
NOMOUNT_PIN=950d2ca6193d26fcd460e39397c31758e04d06ae                 # maxsteeel/nomount v2.4.0
BBG_PIN=48d9fdea643bcb41d204541400e9d8656b97a54f                     # vc-teahouse/Baseband-guard

# --- fixes that are in no LineageOS kernel yet, files in ../patches ---------------------------------
# Each has to apply exactly (no fuzz): once LineageOS has a fix, or the code around it changes, the run
# stops here, and the patch is looked at again or dropped.
FIXES="
0005-exec-cleanup-POSIX-timers-right-after-de_thread.patch
0006-f2fs-release-the-checkpoint-lock-only-once-for-pinned-files.patch
0007-usb-gadget-u_ether-survive-a-cable-pulled-under-load.patch
"   # 0005: CVE-2026-98260, fixed in Linux 6.1.191. 0006: the data partition froze after space was reserved for a
    # pinned file. 0007: pulling the USB cable while the USB network was busy crashed the kernel

die() { echo "apply-features: $*" >&2; exit 1; }
step() { printf '\n==== %s\n' "$1"; }

[ $# -eq 1 ] || die "usage: apply-features.sh <kernel tree>"
APATCH_PATCH=$(realpath -m "$HERE/../patches/0004-arm64-mm-keep-init-memory-reserved-for-APatch.patch")
[ "$APATCH" != true ] || [ -f "$APATCH_PATCH" ] || die "APATCH=true needs $APATCH_PATCH"
for f in $FIXES; do [ -f "$HERE/../patches/$f" ] || die "the fix patches/$f is missing"; done
# The pinned KernelSU-Next is pershoot's SUSFS fork: its sources include headers only the SUSFS step
# installs. SUSFS and NoMount hook into KernelSU and are not applied without it.
if [ "$KSUN" = true ] && [ "$SUSFS" != true ]; then die "KSUN=true needs SUSFS=true with this KernelSU-Next pin"; fi
if [ "$KSUN" != true ] && { [ "$SUSFS" = true ] || [ "$NOMOUNT" = true ]; }; then
  die "SUSFS and NOMOUNT need KSUN=true (ROOTLESS=true switches all three off)"
fi
K=$(realpath "$1")
DEFCONFIG=$K/arch/arm64/configs/a55x_defconfig
P=$DEPS/kernel_patches/common
[ -f "$DEFCONFIG" ] || die "$K is not a LineageOS a55x kernel tree (no a55x_defconfig)"
cfg() { "$K/scripts/config" --file "$DEFCONFIG" "$@"; }
# strict: a reject stops the run; fuzz and offsets are allowed and printed, as in CI
apply() {
  echo "patch ${1#"$DEPS"/}"
  patch -p1 -d "$K" --no-backup-if-mismatch < "$1"
}
has_commit() { git -C "$1" cat-file -e "$2^{commit}" 2>/dev/null; }

# --- preconditions ---------------------------------------------------------------------------------
step "Preconditions"
[ "$(git -C "$K" rev-parse --is-inside-work-tree 2>/dev/null)" = true ] || die "$K is not a git checkout"
[ -z "$(git -C "$K" status --porcelain)" ] || die "$K is not pristine (see the header for how to reset it)"
HEAD_SHA=$(git -C "$K" rev-parse HEAD)
[ "$HEAD_SHA" = "$LOS_COMMIT" ] || die "$K is at $HEAD_SHA; the pins were checked against $LOS_COMMIT (set LOS_COMMIT to override)"
[ "$(git -C "$DEPS/kernel_patches" rev-parse HEAD)" = "$KERNEL_PATCHES_PIN" ] || die "deps/kernel_patches is not at $KERNEL_PATCHES_PIN"
[ -z "$(git -C "$DEPS/kernel_patches" status --porcelain)" ] || die "deps/kernel_patches has local changes; the patches are read from its working tree"
if [ "$KSUN" = true ]; then
  has_commit "$DEPS/KernelSU-Next" "$KSU_PIN" || die "deps/KernelSU-Next lacks $KSU_PIN"
  git -C "$DEPS/KernelSU-Next" rev-parse -q --verify refs/remotes/origin/dev >/dev/null || die "deps/KernelSU-Next lacks origin/dev"
fi
if [ "$KSUN" = true ] && [ "$SUSFS" = true ]; then
  has_commit "$DEPS/susfs4ksu" "$SUSFS_PIN" || die "deps/susfs4ksu lacks $SUSFS_PIN"
  git -C "$DEPS/susfs4ksu" merge-base --is-ancestor "$SUSFS_BASE" "$SUSFS_PIN" || die "SUSFS pin is not based on $SUSFS_BASE"
  [ "$(git -C "$DEPS/susfs4ksu" rev-list --count "$SUSFS_BASE..$SUSFS_PIN")" = 4 ] || die "SUSFS pin is not base + 4 commits"
fi
if [ "$KSUN" = true ] && [ "$NOMOUNT" = true ]; then has_commit "$DEPS/NoMount" "$NOMOUNT_PIN" || die "deps/NoMount lacks $NOMOUNT_PIN"; fi
if [ "$BBG" = true ]; then has_commit "$DEPS/Baseband-guard" "$BBG_PIN" || die "deps/Baseband-guard lacks $BBG_PIN"; fi
echo "tree $K at ${HEAD_SHA:0:12}, deps in $DEPS"
echo "KSUN=$KSUN SUSFS=$SUSFS NOMOUNT=$NOMOUNT BBG=$BBG UNICODEFIX=$UNICODEFIX DROIDSPACE=$DROIDSPACE MACVLAN=$MACVLAN" \
     "NTSYNC=$NTSYNC BBRV3=$BBRV3 IPV6_NAT=$IPV6_NAT TTL=$TTL OPTIMIZATION=$OPTIMIZATION suffix='$KERNEL_SUFFIX'"
[ "$APATCH" != true ] || echo "APATCH=true"
[ "$KSUN" != true ] || echo "MANAGERS=$MANAGERS"

# a component repo copied into the tree at its pin, with its history (the Kbuild files read it)
place() { # <deps name> <pin>
  [ ! -e "$K/$1" ] || die "$K/$1 already exists"
  cp -a "$DEPS/$1" "$K/$1"
  git -C "$K/$1" checkout -q --detach "$2"
  git -C "$K/$1" reset -q --hard
  [ "$(git -C "$K/$1" rev-parse HEAD)" = "$2" ] || die "$1 is not at $2"
}
# insert a line before the last line that starts with "endmenu"
before_last_endmenu() { # <file> <line>
  awk -v add="$2" '{ a[NR] = $0 } /^endmenu/ { last = NR }
       END { if (!last) exit 1; for (i = 1; i <= NR; i++) { if (i == last) print add; print a[i] } }' "$1" > "$1.tmp"
  mv "$1.tmp" "$1"
}

step "Fixes LineageOS's kernel lacks"
for f in $FIXES; do
  echo "patch patches/$f"
  patch -p1 -d "$K" --fuzz=0 --no-backup-if-mismatch < "$HERE/../patches/$f" \
    || die "patches/$f does not apply to this source: see whether LineageOS has the fix by now"
done

# --- KernelSU-Next (root-setup, flavor "next" with SUSFS) --------------------------------------------
if [ "$KSUN" = true ]; then
  step "KernelSU-Next ${KSU_PIN:0:12}"
  [ ! -e "$K/drivers/kernelsu" ] && [ ! -L "$K/drivers/kernelsu" ] || die "drivers/kernelsu already exists"
  place KernelSU-Next "$KSU_PIN"
  ln -s ../KernelSU-Next/kernel "$K/drivers/kernelsu"
  printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >> "$K/drivers/Makefile"
  sed -i '/endmenu/i\source "drivers/kernelsu/Kconfig"' "$K/drivers/Kconfig"
  [ "$(grep -c 'source "drivers/kernelsu/Kconfig"' "$K/drivers/Kconfig")" = 1 ] || die "drivers/Kconfig: expected exactly one kernelsu line"
  # The version the manager compares against: commits of upstream dev below the pin (the fork's own
  # SUSFS commits on top are not counted). The Kbuild works out the same number from git; the
  # fallbacks are set too so a build without git agrees.
  KSU_BASE=$(git -C "$K/KernelSU-Next" merge-base HEAD refs/remotes/origin/dev)
  # what kernel/Kbuild itself will do at build time (base branch = HEAD's name up to the first "-")
  kb_branch=$(git -C "$K/KernelSU-Next" rev-parse --abbrev-ref HEAD | sed 's:-.*::')
  kb_base=$(git -C "$K/KernelSU-Next" merge-base HEAD "refs/remotes/origin/$kb_branch" 2>/dev/null \
            || git -C "$K/KernelSU-Next" merge-base HEAD refs/remotes/origin/main 2>/dev/null || echo HEAD)
  [ "$(git -C "$K/KernelSU-Next" rev-parse "$kb_base")" = "$KSU_BASE" ] \
    || die "the KernelSU-Next Kbuild would count its version from $kb_base, not from $KSU_BASE (origin/HEAD of deps/KernelSU-Next must point at origin/dev)"
  KSU_VERSION=$((30000 + $(git -C "$K/KernelSU-Next" rev-list --count "$KSU_BASE")))
  KSU_GIT_TAG=$(git -C "$K/KernelSU-Next" describe --tags --abbrev=0 "$KSU_BASE")
  sed -i "s/^KSU_VERSION_FALLBACK := 1$/KSU_VERSION_FALLBACK := ${KSU_VERSION}/" "$K/KernelSU-Next/kernel/Kbuild"
  sed -i "s|^KSU_VERSION_TAG_FALLBACK := v0.0.1$|KSU_VERSION_TAG_FALLBACK := ${KSU_GIT_TAG}|" "$K/KernelSU-Next/kernel/Kbuild"
  grep -q "^KSU_VERSION_FALLBACK := ${KSU_VERSION}$" "$K/KernelSU-Next/kernel/Kbuild" || die "KSU version fallback not set"
  # Which manager apps the kernel obeys: it only listens to an app whose certificate is on this line
  # (0x<size>:<sha256>, comma separated). Without the edit those are the official apps, and the kernel
  # refuses the app our builder signs.
  MANAGER_LIST=$(python3 -I -B "$HERE/check-managers.py" --expected "$MANAGERS" "$K/KernelSU-Next") || die "no manager list for MANAGERS=$MANAGERS"
  sed -i "s|^KSU_NEXT_MANAGER_LIST := .*|KSU_NEXT_MANAGER_LIST := $MANAGER_LIST|" "$K/KernelSU-Next/kernel/Kbuild"
  [ "$(grep -c '^KSU_NEXT_MANAGER_LIST := ' "$K/KernelSU-Next/kernel/Kbuild")" = 1 ] \
    && grep -qxF "KSU_NEXT_MANAGER_LIST := $MANAGER_LIST" "$K/KernelSU-Next/kernel/Kbuild" || die "the manager list was not set in KernelSU-Next's Kbuild"
  cfg --enable CONFIG_KSU
  KSU_UAPI=$(sed -nE 's/^static const __u32 KERNEL_SU_UAPI_VERSION = ([0-9]+);.*/\1/p' "$K/KernelSU-Next/uapi/supercall.h")
  [ -n "$KSU_UAPI" ] || die "no KERNEL_SU_UAPI_VERSION in KernelSU-Next's uapi/supercall.h"
  echo "KernelSU-Next $KSU_GIT_TAG ($KSU_VERSION, UAPI $KSU_UAPI), obeys managers: $MANAGERS = $MANAGER_LIST"
fi

# --- SUSFS (susfs-patches, LOS branch) -----------------------------------------------------------------
if [ "$KSUN" = true ] && [ "$SUSFS" = true ]; then
  step "SUSFS ${SUSFS_PIN:0:12}"
  S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
  git -C "$DEPS/susfs4ksu" archive "$SUSFS_PIN" kernel_patches | tar -x -C "$S"
  cp "$S/kernel_patches/fs/"* "$K/fs/"
  cp "$S/kernel_patches/include/linux/"* "$K/include/linux/"
  sed -i '/#ifdef CONFIG_SECURITY_DEFEX/,/^#endif/d' "$K/fs/open.c"
  # LOS a55x: three includes moved to where the SUSFS patch expects its context
  sed -i '/#include <linux\/fslog.h>/d; /#include <linux\/security.h>/a #include <linux/fslog.h>' "$K/fs/namespace.c"
  sed -i '/#include <linux\/delay.h>/d; /#include <linux\/security.h>/a #include <linux/delay.h>' "$K/fs/namespace.c"
  sed -i '/#include <linux\/task_integrity.h>/d; /#include <linux\/security.h>/a #include <linux/task_integrity.h>' "$K/fs/proc/base.c"
  for inc in 'fs/namespace.c:linux/fslog.h' 'fs/namespace.c:linux/delay.h' 'fs/proc/base.c:linux/task_integrity.h'; do
    [ "$(grep -c "#include <${inc#*:}>" "$K/${inc%%:*}")" = 1 ] || die "${inc%%:*}: expected exactly one #include <${inc#*:}>"
  done
  apply "$S/kernel_patches/50_add_susfs_in_gki-android14-6.1.patch"
  # kernel_patches/samsung/SM-A556X-LOS24.0/*.patch: the folder does not exist, nothing to fix up
  if grep -q 'VMA_PAD_START(' "$K/fs/proc/task_mmu.c" && ! grep -qE '#include <linux/pgsize_migration(_inline)?\.h>|define VMA_PAD_START' "$K/fs/proc/task_mmu.c"; then
    sed -i '1a #ifndef VMA_PAD_START\n#define VMA_PAD_START(vma) ((vma)->vm_end)\n#endif' "$K/fs/proc/task_mmu.c"
    echo "added the VMA_PAD_START fallback to fs/proc/task_mmu.c"
  fi
  if grep -q '__fold_filemap_fixup_entry' "$K/fs/proc/task_mmu.c" && ! grep -q '#include <linux/page_size_compat.h>' "$K/fs/proc/task_mmu.c"; then
    sed -i '/#include <linux\/pkeys.h>/a #include <linux/page_size_compat.h>' "$K/fs/proc/task_mmu.c"
    echo "added the page_size_compat.h include to fs/proc/task_mmu.c"
  fi
  cfg --enable CONFIG_KSU_SUSFS
  # as in the upstream job: SUSFS does not co-exist with the Samsung KDP/RKP/DEFEX compat hooks
  cfg --disable CONFIG_KSU_SAMSUNG_KDP --disable CONFIG_KSU_SAMSUNG_RKP \
      --disable CONFIG_KSU_SAMSUNG_DEFEX --disable CONFIG_KSU_SAMSUNG_NO_PATCH_TEXT
fi

# --- NoMount -------------------------------------------------------------------------------------------
if [ "$KSUN" = true ] && [ "$NOMOUNT" = true ]; then
  step "NoMount ${NOMOUNT_PIN:0:12} ($(git -C "$DEPS/NoMount" describe --tags --exact-match "$NOMOUNT_PIN" 2>/dev/null || echo "no tag"))"
  place NoMount "$NOMOUNT_PIN"
  ln -s ../NoMount/kernel/src "$K/fs/nomount"
  printf '\nobj-$(CONFIG_NOMOUNT) += nomount/\n' >> "$K/fs/Makefile"
  before_last_endmenu "$K/fs/Kconfig" 'source "fs/nomount/Kconfig"'
  cfg --enable CONFIG_NOMOUNT
fi

# --- Baseband Guard ------------------------------------------------------------------------------------
if [ "$BBG" = true ]; then
  step "Baseband Guard ${BBG_PIN:0:12}"
  grep -q '#define DEFINE_LSM(lsm)' "$K/include/linux/lsm_hooks.h" || die "no DEFINE_LSM: BBG would need its SELinux patch"
  place Baseband-guard "$BBG_PIN"
  ln -s ../Baseband-guard "$K/security/baseband-guard"
  printf '\nobj-$(CONFIG_BBG) += baseband-guard/\n' >> "$K/security/Makefile"
  before_last_endmenu "$K/security/Kconfig" 'source "security/baseband-guard/Kconfig"'
  cfg --enable CONFIG_BBG
  sed -i '/^config LSM$/,/^help$/{ /^[[:space:]]*default/ { /baseband_guard/! s/selinux/selinux,baseband_guard/ } }' "$K/security/Kconfig"
  sed -i '/^CONFIG_LSM=/ s/"$/,baseband_guard"/' "$DEFCONFIG"
  grep -q '^CONFIG_LSM=".*baseband_guard"$' "$DEFCONFIG" || die "CONFIG_LSM in the defconfig lacks baseband_guard"
fi

if [ "$UNICODEFIX" = true ]; then
  step "Unicode fix"
  apply "$P/unicode_bypass_fix_6.1+.patch"
fi

if [ "$DROIDSPACE" = true ]; then
  step "Droidspaces"
  apply "$P/droidspaces/fix_sysvipc_kabi_6_7_8.patch"
  for c in SYSVIPC POSIX_MQUEUE IPC_NS PID_NS USER_NS DEVTMPFS NETFILTER_XT_MATCH_ADDRTYPE IP_NF_TARGET_REJECT IP6_NF_TARGET_REJECT \
           NETFILTER_XT_TARGET_LOG NETFILTER_XT_MATCH_RECENT IP_SET IP_SET_HASH_IP IP_SET_HASH_NET NETFILTER_XT_SET; do
    cfg --enable "CONFIG_$c"
  done
  if [ "$MACVLAN" = true ]; then echo "MACVLAN"; cfg --enable CONFIG_MACVLAN; fi
fi

if [ "$NTSYNC" = true ]; then
  step "ntsync"
  apply "$P/ntsync/ntsync_base.patch"
  apply "$P/ntsync/ntsync_compat_android14-6.1.patch"
  cfg --enable CONFIG_NTSYNC
fi

if [ "$BBRV3" = true ]; then
  step "BBRv3"
  apply "$P/bbrv3/0001-net-tcp-backport-BBRv3-to-android14-6.1.patch"
  for c in NET_SCH_FQ NET_SCH_FQ_CODEL NET_SCH_CAKE NET_SCH_PIE NET_SCH_FQ_PIE TCP_CONG_ADVANCED TCP_CONG_BBR TCP_CONG_BBR3 TCP_CONG_CUBIC; do cfg --enable "CONFIG_$c"; done
  for c in TCP_CONG_BIC TCP_CONG_WESTWOOD TCP_CONG_HTCP; do cfg --disable "CONFIG_$c"; done
fi

if [ "$IPV6_NAT" = true ]; then
  step "IP sets and IPv6 NAT"
  cfg --enable CONFIG_IP_SET
  cfg --set-val CONFIG_IP_SET_MAX 65534
  for c in IP_SET_BITMAP_IP IP_SET_BITMAP_IPMAC IP_SET_BITMAP_PORT IP_SET_HASH_IP IP_SET_HASH_IPMARK IP_SET_HASH_IPPORT \
           IP_SET_HASH_IPPORTIP IP_SET_HASH_IPPORTNET IP_SET_HASH_IPMAC IP_SET_HASH_MAC IP_SET_HASH_NETPORTNET IP_SET_HASH_NET \
           IP_SET_HASH_NETNET IP_SET_HASH_NETPORT IP_SET_HASH_NETIFACE IP_SET_LIST_SET NETFILTER_XT_MATCH_ADDRTYPE NETFILTER_XT_SET \
           IP6_NF_NAT IP6_NF_TARGET_MASQUERADE; do cfg --enable "CONFIG_$c"; done
  apply "$P/IPv6_NAT_FIX.patch"
fi

if [ "$TTL" = true ]; then
  step "TTL"
  for c in IP_NF_TARGET_TTL IP6_NF_TARGET_HL IP6_NF_MATCH_HL; do cfg --enable "CONFIG_$c"; done
fi

if [ "$OPTIMIZATION" = true ]; then
  step "Optimization patches (SM-A556 path, patches only)"
  apply "$P/optimized_mem_operations.patch"
  apply "$P/file_struct_8bytes_align.patch"
  apply "$P/reduce_cache_pressure.patch"
  apply "$P/mem_opt_prefetch.patch"
  apply "$P/Samsung/optimise_memcmp_exynos.patch"
  grep -q 'pm_wakeup_event(dev, 2 \* MSEC_PER_SEC);' "$K/kernel/time/alarmtimer.c" || die "alarmtimer.c: wakeup line not found"
  sed -i 's/pm_wakeup_event(dev, 2 \* MSEC_PER_SEC);/pm_wakeup_event(dev, ktime_to_ms(min) + 1);/' "$K/kernel/time/alarmtimer.c"
  apply "$P/int_sqrt.patch"
  apply "$P/reduce_gc_thread_sleep_time.patch"
  apply "$P/add_timeout_wakelocks_globally.patch"
  apply "$P/f2fs_reduce_congestion.patch"
  apply "$P/reduce_freeze_timeout.patch"
  echo "patch kernel_patches/common/clear_page_16bytes_align.patch (SYM_FUNC_START variant)"
  sed -e 's/SYM_FUNC_START_PI(clear_page)/SYM_FUNC_START(__pi_clear_page)/' "$P/clear_page_16bytes_align.patch" | patch -p1 -d "$K" --no-backup-if-mismatch
  apply "$P/add_limitation_scaling_min_freq.patch"
  apply "$P/re_write_limitation_scaling_min_freq.patch"
  apply "$P/adjust_cpu_scan_order.patch"
  apply "$P/avoid_extra_s2idle_wake_attempts.patch"
  apply "$P/disable_cache_hot_buddy.patch"
  apply "$P/f2fs_enlarge_min_fsync_blocks.patch"
  apply "$P/increase_ext4_default_commit_age.patch"
  apply "$P/increase_sk_mem_packets.patch"
  apply "$P/reduce_pci_pme_wakeups.patch"
  apply "$P/silence_irq_cpu_logspam.patch"
  apply "$P/silence_system_logspam.patch"
  apply "$P/use_unlikely_wrap_cpufreq.patch"
fi

# The base kernel for APatch (allmycodeisfromllm/Samsung_KernelSU_SUSFS, branch a556b-apatch, has the
# same patch for One UI and tested it on this phone in December 2026: 0 faults with APatch).
if [ "$APATCH" = true ]; then
  step "APatch: keep the init memory reserved"
  echo "patch ${APATCH_PATCH#"$(dirname "$HERE")"/}"
  patch -p1 -d "$K" --no-backup-if-mismatch < "$APATCH_PATCH"
  [ "$(grep -c 'Keeping unused kernel memory: %ldK (for APatch)' "$K/arch/arm64/mm/init.c")" = 1 ] \
    || die "arch/arm64/mm/init.c: the APatch patch did not leave its message"
fi

# Both builders run this step with and without a root solution. The Samsung security switches they
# also turn off (UH, RKP, KDP, DEFEX, PROCA, FIVE, KNOX_NCM) do not exist in this tree.
step "Kernel configuration"
for c in OVERLAY_FS TMPFS_XATTR TMPFS_POSIX_ACL KALLSYMS KALLSYMS_ALL; do cfg --enable "CONFIG_$c"; done
# Our kernel's type data (BTF) differs from the ROM's, and the type data in the ROM's drivers builds on
# the ROM's. Without this option the kernel refuses such a driver, and the phone does not start.
# LineageOS's own configuration has it at the pinned commit but lost it in 4316d299f546 (2026-12-29),
# which fits LineageOS: its kernel and drivers come out of one build. Gate type-data checks the result.
cfg --enable CONFIG_MODULE_ALLOW_BTF_MISMATCH

step "Kernel name"
grep -q '^echo "\$res"$' <(tail -n 1 "$K/scripts/setlocalversion") || die "scripts/setlocalversion does not end in echo \"\$res\""
if [ -n "$KERNEL_SUFFIX" ]; then sed -i "\$s|echo \"\\\$res\"|echo \"\\\$res${KERNEL_SUFFIX}\"|" "$K/scripts/setlocalversion"; fi
sed -i 's/-dirty//' "$K/scripts/setlocalversion"
tail -n 1 "$K/scripts/setlocalversion"

# A rebuilt Image carries its own module signing key, so the ROM's GKI modules count as unsigned and
# would be refused for exporting "protected" symbols. Without the list nothing is protected.
step "Remove protected exports"
rm -rf "$K"/android/abi_gki_protected_exports_*
if [ -f "$K/BUILD.bazel" ]; then
  perl -pi -e 's/^\s*"protected_exports_list"\s*:\s*"android\/abi_gki_protected_exports_aarch64",\s*$//;' "$K/BUILD.bazel"
fi

step "Done"
echo "LTO: unchanged (ThinLTO from a55x_defconfig); HZ: unchanged"
git -C "$K" status --short | awk '{ n[$1]++ } END { for (s in n) printf "%s %d\n", s, n[s] }' | sort
# -print -quit instead of "| grep -q": with pipefail a pipe that grep closes early looks like a failure
left=$(find "$K" \( -name '*.rej' -o -name '*.orig' \) -print -quit)
[ -z "$left" ] || die "reject or .orig files left in the tree, e.g. $left"
