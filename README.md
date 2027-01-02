# A556B builder (allmycodeisfromllm fork)

This fork builds **one** device, the Galaxy A55 5G (SM-A556B, Exynos 1480 / s5e8845,
android14-6.1), from the pristine Samsung source in
[allmycodeisfromllm/A556B-source](https://github.com/allmycodeisfromllm/A556B-source) instead of a
`WildKernels/Samsung_Kernels` branch. Most features come from WildKernels' actions, unchanged;
everything of ours lives in separate files so `git merge upstream/main` stays conflict-free:

| path | purpose |
| --- | --- |
| `.github/workflows/a556b.yml` | the build: *Run workflow* with the source ref, features, LTO and `runner` = `github` or `local` (self-hosted runner in the Droidspaces container) |
| `.github/actions/a556b/source` | materialise the source tree, move `projects/` beside `kernel/`, add `WORKSPACE`, apply `patches/a556b`, pin `BUILD_NUMBER` to the source tag |
| `.github/actions/a556b/toolchain` + `toolchain/manifest.tsv` | the AOSP Kleaf build system and prebuilts (clang-r487747c, build-tools, bazel, jdk11, sysroots) as pinned gitiles tarballs; on GitHub-hosted runners restored from the Actions cache, which the build jobs can only read and the `toolchain-cache` jobs fill |
| `.github/actions/a556b/{build,ak3zip-prep,...}` | Bazel build of `//projects/s5e8845:s5e8845_user`, packaging with our AnyKernel3 ([allmycodeisfromllm/AK3-osm0sis](https://github.com/allmycodeisfromllm/AK3-osm0sis/tree/a556b), branch `a556b`, through its `pack.sh`), naming |
| `.github/actions/a556b/{ksun,configs,optimization}` | our own versions of three WildKernels steps, since their rebuild of December 2026: `ksun` adds KernelSU-Next (theirs is gone), `configs` switches on what root modules need and Samsung's security layers off, `optimization` takes WildKernels' optimization patches but not the settings that now come with them, above all 100 timer ticks per second. The phone's stock modules are compiled for 250, so `ak3zip-prep` stops the build if the finished kernel has another number. Four of the patches stay out as well: `fair` works against Samsung's scheduler, `schedutil`, `rcu_unbound` and `kernfs_stackbuf` do nothing for this phone |
| `.github/actions/a556b/ak3zip-prep/{settings.py,default-<Linux version>.config}` | compares the settings of every finished kernel with those of a default build (see below) |
| `.github/actions/a556b/ak3zip-prep/{modules.py,stock-modules.txt}` | checks that every finished kernel accepts the stock modules on the phone (see below) |
| `.github/actions/a556b/susfs-check` | stops the build if WildKernels' SUSFS step has left out one of pershoot's commits for KernelSU-Next or a part of the patch. Before the compiler starts, `build` looks for rejected parts of any other patch |
| `patches/a556b/` | the small source edits WildKernels carry on their `SM-A556B-Oneui7` branch (include reorders the SUSFS patch needs) |
| `.github/actions/a556b/bore` + `patches/a556b-bore/` | with `bore`: the BORE CPU scheduler (see below) |
| `.github/actions/a556b/usb-modules` | with `usb_lockscreen`: `collect.sh` (also run by `scripts/build-locally.sh`) collects the five vendor_boot USB modules built with `CONFIG_DISABLE_LOCKSCREEN_USB_RESTRICTION` and checks them with `ko_abi.py` against the stock modules (`stock-A556BXXSABYI1.json`: imports and exports with CRCs and namespaces, struct module size, depends/alias); `dlkm_swap.py` puts them into that firmware's vendor_boot image |
| `.github/workflows/ksun-manager.yml` | our own KernelSU-Next manager app, built from the same KernelSU-Next commit as a kernel and signed with our key; the release `ksun-manager` holds the newest one for the app's update check (see below) |
| `.github/actions/a556b/ksun-managers` | `trust.sh` writes the manager certificates the kernel obeys into KernelSU-Next's Kbuild (`managers` in `a556b.yml`), ours from `own-certificate.txt`; `apk_cert.py` prints the certificate the kernel sees in an APK |
| `scripts/build-locally.sh` | the same sequence without Actions, for a shell in the container |
| `.github/workflows/lkm-test.yml` + `lkm-test/` | the KSU-less LKM-test kernel for the KernelSU-Next LKM experiment (8 MB kernel log via `log_buf_len=8M`, so a failed module load can be read back), plus (best-effort) `lkmtest.ko`, KernelSU-Next's `kernelsu.ko` built from source against that kernel (`ksun_ref`), and upstream's `check_symbol` run for it and the official prebuilt module (`ksun_ci_run`) against the kernel's `vmlinux` |
| `.github/workflows/sync-upstream.yml` | daily: fast-forward `main` from WildKernels and merge it into `a556b` (needs the `FORK_SYNC_TOKEN` secret) |
| `.github/workflows/sync-apatch.yml` | after every push to `a556b`, the daily one included: merge it into `a556b-apatch` (same secret) |
| `.github/workflows/sync-wildkernels-patches.yml` | weekly: regenerate `patches/a556b` from jimsterino's A556B branch and open a PR when it changed |
| `.github/runner/` | job-started gate for the shared self-hosted runner |

The source has two branches to choose from with `source_ref`. `main` is Samsung's Linux 6.1.93.
`linux-6.1.177` is the same source with Google's changes up to Linux 6.1.177 and the fix for
CVE-2026-98260. It is new since January 2027: with it, all 324 stock modules fit and the kernel starts in
an emulator, but it has not run on a phone yet.

Branches: `main` mirrors upstream, `a556b` is ours, `a556b-apatch` is `a556b` plus what the base kernel
for APatch needs (no KernelSU, and its zip alone flashes an unrooted kernel). Upstream's `main.yml`
(the matrix of all their devices) is disabled in this fork. Keep it disabled: its jobs set no
`cache-mode`, so they could write the Kleaf toolchain entry in the Actions cache, which only the
`toolchain-cache` jobs are meant to fill.
A workflow that a sync merges in from upstream has the same access unless it sets `cache-mode`.
Flash the `*-AnyKernel3.zip` artifact with the KernelSU-Next manager, Kernel Flasher or a custom
recovery. The artifact is the zip itself: take it from the run page or the release, or with
`gh api repos/allmycodeisfromllm/Samsung_KernelSU_SUSFS/actions/artifacts/<id>/zip > <name>`
(`gh run download` unpacks every artifact, cli/cli#13012, so it gives you the zip's contents).
Our AnyKernel3 writes the kernel into `boot_a` only and stops unless the phone reports the A55
codename `a55x` and slot `_a` (or no slot at all, since `boot_a` is the only target). Every Galaxy A55
model reports `a55x`, so the zip cannot tell an SM-A556B from other A55 models. `vbmeta`,
`init_boot`, `vendor_boot`, `vendor_dlkm` and `dtbo` stay stock. Droidspaces works without
PID/CPU limits (those options would change the stock-module ABI), and SUSFS'
"hide sus mounts for all processes" must stay off for containers to boot. With `ksun=false` the kernel
has no root, SUSFS or NoMount, but Samsung's security layers are off in it all the same.

`usb_lockscreen` turns off One UI 7's lock-screen USB restriction. Samsung only implements it in five
modules the phone loads from vendor_boot (`usb_notify_layer`, `usb_notifier`, `usb_typec_manager`,
`pdic_sm5714`, `pdic_s2mf301`), so the option does nothing to the kernel in the zip (only its embedded
config changes). The run uploads those modules as `*-USB-lockscreen-modules-for-A556BXXSABYI1` once
they pass the check against that firmware's stock modules. If the check fails, they are uploaded as
`*-CHECK-FAILED`, for a look only, and the run fails. If they cannot be collected or checked at all,
nothing is uploaded. A release attaches them as a second zip. They replace the same-named files in
vendor_boot's dlkm ramdisk (`lib/modules/`):

    python3 -I .github/actions/a556b/usb-modules/dlkm_swap.py vendor_boot.img <modules folder> vendor_boot-usb.img

refuses unless the image (stock, or one with a custom recovery in it) is the vendor_boot of the
firmware named in the folder's `README.txt` (or by `--firmware`) with that firmware's stock modules,
compared by their sha256 in `stock-<firmware>.json`. It then checks the new modules against the
image's own and refuses if they are not drop-in replacements; nothing else in the image changes.
`--scan <folder>` adds modules that may import from them, such as vendor_dlkm's. A module that fails
to load in vendor_boot's first stage stops the boot, so keep a copy of the vendor_boot image you
change.

### Kernel settings

Most features come from other repositories, always in their newest version, and any of them can start to
change more than before. In December 2026 WildKernels' optimization step did: 100 timer ticks per second
instead of 250, autosleep and more, and nothing in the build said so. The phone keeps its stock modules,
and those are compiled for the old settings.

So every setting of a finished kernel is compared with those of a build with the default options, and the
run summary lists what differs. There is one stored list for each Linux version of our source,
`default-<Linux version>.config`, because a newer Linux brings settings of its own. A kernel of a version
without a list is compared with the list of the next older one. What the options of the run change is
expected (`EFFECTS` in `settings.py`). A new option of KernelSU-Next, NoMount or Baseband-guard is only
mentioned.
After any other difference the run fails and nothing is released, but its files are there for a look, as
`*-SETTINGS-CHANGED`. There is no zip if the timer is wrong or one of Samsung's security layers is on.

Then find out where the change comes from: a merge from WildKernels, a new version of one of the projects,
or another kernel source. One that is not wanted has to be undone in a step of ours, as
`a556b/optimization` does it. One that is wanted goes into the list: change its line by hand, or make the
whole list anew, or the first one of a new Linux version, from the `ikconfig.txt` of a run with the default
options (artifact `*-Image`):

    python3 -I .github/actions/a556b/ak3zip-prep/settings.py store ikconfig.txt "run <number> of <date>, source <tag>"

### Stock modules

The zip replaces only the kernel, so the phone keeps its 324 stock modules. Each of them carries a checksum
of every kernel function and variable it uses, made from all the types behind it, and the kernel refuses a
module if one of them differs. A patch that changes a structure inside the kernel can change thousands of
these checksums, and no setting shows it: with WildKernels' own BORE patch the kernel refuses all 324
modules. A phone with such a kernel does not start properly.

So every finished kernel is compared with `stock-modules.txt`, the list of what the modules of firmware
A556BXXSABYI1 need. If the kernel would refuse one of them, the run summary says which ones and why, the run
fails and nothing is released, but its files are there for a look, as `*-MODULES-REFUSED`. One reason for a
refusal does not show in a finished kernel, the list of protected exports in the kernel source, so `build`
makes sure that it is gone before the compiler starts.

Then find out where the change comes from, as above. It has to be undone, or moved into the slots that
Android keeps free in many structures, as `patches/a556b-bore/0001` does it. Do not change
`stock-modules.txt` to make the check pass: it describes the modules on the phone, not the kernel. It needs a
new version only for other firmware. For that, put all of its `.ko` files into one folder, those of
`vendor_dlkm`, of `system_dlkm` and of the dlkm ramdisk in `vendor_boot`:

    python3 -I .github/actions/a556b/ak3zip-prep/modules.py store <folder> "firmware <name>"

### BORE scheduler (proof of concept)

`bore` in `a556b.yml` adds BORE 5.1.0, the last version for the scheduler of Linux 6.1. The default,
`none`, builds the kernel without it. `patches/a556b-bore/0001` is jimsterino's version for Android
kernels: its fields sit in the reserved slots of `struct sched_entity`, so the checksums of the
exported symbols stay the same and the stock modules still match. `0002` fixes it for this kernel;
its header lists what.

`off-at-boot` builds BORE in but leaves it switched off, for a first boot. As root,
`echo 1 > /proc/sys/kernel/sched_bore` switches it on until the next reboot, `0` switches it off
again, and `/proc/<pid>/sched` shows a task's `bore.score`. `on-at-boot` starts with it on.
`scripts/build-locally.sh` does not have this option.

Tested on an SM-A556B with A556BXXSABYI1 on 25 and 26 December 2026, with an `off-at-boot` kernel
from [this run](https://github.com/allmycodeisfromllm/Samsung_KernelSU_SUSFS/actions/runs/51422247617):
all 324 stock modules load, and Android ran for 40 hours with BORE switched on, without a restart.
The kernel logs, which cover about 25 of these hours, show no kernel error. The only kernel warning
(`__thaw_task` in `kernel/freezer.c`, after a sleep) also comes without BORE. On a CPU shared with
four busy loops, 8 ms of work took 8 ms on average instead of 14, and 12 ms at worst instead of 40.
That shows that BORE does its job, not that the phone feels faster.

Standby is about the same as without BORE: in almost 8 hours off the cable the phone was asleep 93%
of the time, and in deep sleep one percent of the battery lasted 83 minutes on average. With the same
kernel without BORE it was 92% and 81 minutes, over 20 hours on another day. One day with each kernel
does not show small differences. Not tested: battery life while the phone is in use, and the mobile
network.

### Our own KernelSU-Next manager

A KernelSU-Next manager refuses a kernel whose UAPI version is older than its own ("kernel update
required"), and a kernel only obeys a manager app whose certificate was built into it.
`ksun-manager.yml` builds the app from the commit a kernel was built from and signs it with our own
key. `managers` in `a556b.yml` sets whom the kernel obeys: the official apps (`official`), ours as
well (`own+official`) or ours only (`own`, the default).

For an update:

1. Run `a556b.yml`. Its summary shows KernelSU-Next's commit, version and UAPI, and the command for
   the next step.
2. Run `ksun-manager.yml` with that commit. When the `build` job is done, compare version and UAPI
   with the kernel's and approve the `sign` job. The signed APK is on the run page and, unless you
   turn `publish` off, replaces the one in the release `ksun-manager`.
3. Install the kernel first, then the app, open it once and restart. If the UAPI version changed,
   modules stay off until then: the app brings the matching `ksud`. Uninstall any other
   KernelSU-Next manager, because the kernel stays with the first one it found.

The app's update check (*Settings*, *Check for updates*) reads the release `ksun-manager` of this
repository instead of KernelSU-Next's releases, so it offers only our own app, and only one with a
higher version number. If that one has a new UAPI version, install the kernel first. The release is
public like the repository; the APK holds nothing secret, since a kernel trusts our certificate, not
the file. Kernel releases from `a556b.yml` are separate and stay the repository's latest release.

The key is made once, on your own computer. The kernel takes a certificate of at most 1024 bytes, so
it has to be RSA-2048 (about 700 bytes), not RSA-4096, with a short name:

    keytool -genkeypair -storetype PKCS12 -keystore ~/ksun-manager.p12 -alias manager -keyalg RSA -keysize 2048 -sigalg SHA256withRSA -validity 10000 -dname "CN=app"

Its certificate is public. Export it and put the line that the second command prints into
`.github/actions/a556b/ksun-managers/own-certificate.txt`:

    keytool -exportcert -keystore ~/ksun-manager.p12 -alias manager -file ~/ksun-manager.der
    printf '0x%x:%s\n' $(stat -c %s ~/ksun-manager.der) $(sha256sum ~/ksun-manager.der | cut -d' ' -f1)

The key goes into the GitHub environment `ksun-manager-signing`. Create that first, with yourself as
the required reviewer and `a556b` as the only branch: GitHub would create a missing environment by
itself, without any protection.

    gh api -X PUT repos/allmycodeisfromllm/Samsung_KernelSU_SUSFS/environments/ksun-manager-signing -F "reviewers[][type]=User" -F "reviewers[][id]=$(gh api user --jq .id)" -F "deployment_branch_policy[protected_branches]=false" -F "deployment_branch_policy[custom_branch_policies]=true"
    gh api repos/allmycodeisfromllm/Samsung_KernelSU_SUSFS/environments/ksun-manager-signing/deployment-branch-policies -f name=a556b
    base64 -w0 ~/ksun-manager.p12 | gh secret set KSUN_MANAGER_KEYSTORE --env ksun-manager-signing -R allmycodeisfromllm/Samsung_KernelSU_SUSFS
    gh secret set KSUN_MANAGER_KEYSTORE_PASSWORD --env ksun-manager-signing -R allmycodeisfromllm/Samsung_KernelSU_SUSFS

The last command asks for the password without showing it. Keep `ksun-manager.p12` and its password
in a safe place outside this repository: GitHub never shows a secret again, and without the key the
app can only be replaced by one signed with a new key, on a kernel built for that new key.

Approve a request for this environment only if you started *Build KernelSU-Next manager* yourself.
The daily merge from WildKernels can bring in workflow files nobody here has read, and the approval
is what keeps them away from the key.

### LineageOS kernels (branch a556b-lineage)

For LineageOS 24.0 on the A55 (a55x) instead of One UI, branch `a556b-lineage` builds LineageOS's own
kernel source with our parts: with KernelSU-Next and SUSFS (`root=ksun`), as the base kernel for
APatch (`root=apatch`), or without root. Its `lineage/README.md` says how, and what is checked. On
`a556b` (and on `a556b-apatch`, which takes every change of `a556b`) the workflow `lineage.yml` is
only a placeholder: run it with *Use workflow from: a556b-lineage*, or
`gh workflow run lineage.yml --ref a556b-lineage`. Kernels of `lineage.yml` fit only LineageOS, those
of `a556b.yml` only One UI.

---

<div align="center">

# 🔥 Wild Kernels for Samsung

[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![Third-Party Notices](https://img.shields.io/badge/notices-THIRD__PARTY_NOTICES-lightgrey.svg)](https://github.com/WildKernels/GKI_KernelSU_SUSFS/blob/main/THIRD_PARTY_NOTICES.md)
[![KernelSU](https://img.shields.io/badge/KernelSU-Supported-green)](https://kernelsu.org/)
[![SUSFS](https://img.shields.io/badge/SUSFS-Integrated-orange)](https://gitlab.com/simonpunk/susfs4ksu)
[![Kernel Finder](https://img.shields.io/badge/Kernel-Finder-orange?logo=android&logoColor=white)](https://wildkernels.dev/Samsung_KernelSU_SUSFS)

</div>

> [!CAUTION]
> Wild Kernels is not responsible for bricked devices or damage. By flashing, you assume all risk. Back up your data and understand the risks before flashing.

---

## About

Samsung kernels built on Samsung's open sources from [opensource.samsung.com/main](https://opensource.samsung.com/main), mirrored at [WildKernels/Samsung_Kernels](https://github.com/WildKernels/Samsung_Kernels), with KernelSU and SUSFS for root hiding and detection evasion — per-model branches (OneUI) built from Samsung manifests. Now with multiple root-implementation flavors.

---

## Features

- **KernelSU / KernelSU-Next / BakaSU** — Three selectable root implementations.
- **susfs4ksu** — Kernel level root hiding
- **Ptrace** — Ptrace leak fix for kernels 5.15 and 5.10
- **Unicode** — Unicode fix
- **NoMount / Mountify** — Mount metamodules.
- **Baseband Guard** — Partition protection.
- **Networking** — BBRV3, IPSet.
- **TMPFS** — xattr / POSIX ACLs.
- **Performance** — Including NTSync.
- **DroidSpaces** — Container runtime.
- **TMPFS** — xattr / POSIX ACLs
- **Performance** — incl. NTSync
- **DroidSpaces** — container runtime

> [!TIP]
> Full documentation: [docs/features.md](https://github.com/WildKernels/GKI_KernelSU_SUSFS/blob/main/docs/features.md)

---

## Installation

See **[Installation Guide](https://github.com/WildKernels/GKI_KernelSU_SUSFS/blob/main/docs/installation.md)**.

---

## 🔎 Find Your Kernel

Not sure which kernel to download? Use the **[Wild Kernels Compatibility Checker](https://wildkernels.dev/Samsung_KernelSU_SUSFS)** to find the correct kernel for your Samsung device.

Simply enter your device's software build number, and the checker will identify the compatible kernel and provide a download link.

> [!TIP]
> Make sure the selected kernel matches your device model and One UI version before flashing.

---

## Supported Devices

Samsung branches are per model + OneUI version (e.g. `SM-S938B-Oneui8.5`, `SM-S928B-Oneui7`). See the matrix in [`.github/workflows/kernel-samsung.yml`](.github/workflows/kernel-samsung.yml) for the full list.

---

## Our Projects

| Device | Repository | Description |
|--------|------------|-------------|
| **Multi** | [GKI_KernelSU_SUSFS](https://github.com/WildKernels/GKI_KernelSU_SUSFS) | Google GKI sources — built to be generic and work across many devices |
| **Pixel** | [Sultan_KernelSU_SUSFS](https://github.com/WildKernels/Sultan_KernelSU_SUSFS) | Custom kernels for specific Pixel devices — built from Sultan sources |
| **Samsung** | [Samsung_KernelSU_SUSFS](https://github.com/WildKernels/Samsung_KernelSU_SUSFS) | Built from Samsung sources and manifest |
| **OnePlus** | [OnePlus_KernelSU_SUSFS](https://github.com/WildKernels/OnePlus_KernelSU_SUSFS) | Built from OnePlus sources and manifest |

---

## Special Thanks

**These amazing people and projects make this possible:**
- **KernelSU** — [tiann](https://github.com/tiann/KernelSU)
- **KernelSU-Next** — [rifsxd](https://github.com/KernelSU-Next/KernelSU-Next)
- **KernelSU-Next SUSFS Fork** — [pershoot](https://github.com/pershoot/KernelSU-Next)
- **SUSFS** — [simonpunk](https://gitlab.com/simonpunk/susfs4ksu)
- **NoMount** — [maxsteeel](https://github.com/maxsteeel/nomount)
- **DroidSpaces-OSS** — [ravindu644](https://github.com/ravindu644/Droidspaces-OSS)
- **Baseband-guard (BBG)** — [vc-teahouse](https://github.com/vc-teahouse/Baseband-guard)
- **Kernel Patches** — [WildKernels/kernel_patches](https://github.com/WildKernels/kernel_patches)
- **AnyKernel3** — [osm0sis](https://github.com/osm0sis/AnyKernel3)

**Contributors to this repository:**
[![Contributors](https://contrib.rocks/image?repo=WildKernels/Samsung_KernelSU_SUSFS)](https://github.com/WildKernels/Samsung_KernelSU_SUSFS/graphs/contributors)
Have an idea or improvement in mind? Contributions are always welcome — feel free to open a pull request or share your thoughts!

---

## Community

<div align="center">

[![Telegram Group](https://img.shields.io/badge/Telegram-%40WildKernelsTG-2CA5E0?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/WildKernelsTG)
[![Telegram DM](https://img.shields.io/badge/Telegram-%40Jimsterino98-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/Jimsterino98)

</div>

Need help? Open an issue in this repository or reach out on Telegram. Please ask in the [WildKernelsTG group](https://t.me/WildKernelsTG) first for general issues.

---

## Donations

> [!IMPORTANT]
> **Kind note:** A donation is truly just a gift — not a payment for support, features, or priority. It doesn't unlock anything extra on our side and doesn't change how we help you; everyone gets the same community support whether you donate or not. Think of it as a kind “thank you” to help keep development going — not a transaction. If you do choose to give, we're genuinely grateful, but please never feel obligated.

- PayPal: [paypal.me/NgadhnjimHoxha](paypal.me/NgadhnjimHoxha)
- Wise: [wise.com/pay/me/ngadhnjimh](wise.com/pay/me/ngadhnjimh)
- Ko-fi: [https://ko-fi.com/jimsterino98](https://ko-fi.com/jimsterino98)
- Buy me a coffee: [buymeacoffee.com/jimsterino98](buymeacoffee.com/jimsterino98)
- Crypto: DM on Telegram for crypto donations!
