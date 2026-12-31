#!/usr/bin/env bash
# Options for a rooted A556B kernel: what root modules need goes on, Samsung's own security layers go
# off. Needs $COMMON (the kernel tree) and $GKI_DEFCONFIG.
set -euo pipefail
: "${COMMON:?the kernel tree}" "${GKI_DEFCONFIG:?the settings the features go into}"

# OverlayFS and tmpfs attributes for modules that mount over the system, all symbols for KPMs
for c in OVERLAY_FS TMPFS_XATTR TMPFS_POSIX_ACL KALLSYMS KALLSYMS_ALL KPM; do
  "$COMMON/scripts/config" --file "$GKI_DEFCONFIG" --enable "CONFIG_$c"
done

# SUSFS leaves KernelSU's and its own symbols out of /proc/kallsyms unless told otherwise. WildKernels'
# SUSFS action has told it otherwise since 2026-12-29; here the default stays.
"$COMMON/scripts/config" --file "$GKI_DEFCONFIG" --undefine CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS

# Samsung switches its own options on in this file, which is merged on top of gki_defconfig.
samsung=$COMMON/arch/arm64/configs/s5e8845-bazel_defconfig
[ -f "$samsung" ] || { echo "::error::$samsung is missing, Samsung's security options would stay on"; exit 1; }
for c in UH UH_RKP UH_LKMAUTH UH_LKM_BLOCK RKP RKP_CFP RKP_CFP_JOPP RKP_CFP_ROPP CFP CFP_JOPP CFP_ROPP \
         KDP KDP_NS SECURITY_DEFEX SECURITY_DEFEX_USER SECURITY_DEFEX_DTM SECURITY_DEFEX_IMR \
         PROCA PROCA_S_OS PROCA_CERTIFICATES_DB FIVE KNOX_NCM SECURITY_DSMS NGKSM NGKPAD KZT; do
  "$COMMON/scripts/config" --file "$samsung" --disable "CONFIG_$c"
done

# gki_defconfig is no longer the file savedefconfig would write, and check_defconfig stops on that.
sed -i 's/check_defconfig//' "$COMMON/build.config.gki"
