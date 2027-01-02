# Kernels for LineageOS 24.0 on the Galaxy A55 (a55x)

Branch `a556b-lineage` builds kernels for **LineageOS**, not for One UI: from LineageOS's own kernel
source ([LineageOS/android_kernel_samsung_a55x](https://github.com/LineageOS/android_kernel_samsung_a55x),
branch `lineage-24.0`, at the commit the published builds carry) with the parts of our One UI kernel:

| `root` | what the zip flashes |
|---|---|
| `ksun` (default) | KernelSU-Next 33767 (UAPI 7, pershoot's SUSFS fork) with SUSFS and NoMount. By default it obeys **only our own manager app** (`managers=own`, the app `ksun-manager.yml` signs) |
| `apatch` | the base kernel for APatch, **without root**: patch it in the APatch app after flashing (see below) |
| `none` | no root solution |

All three also get Baseband Guard, Droidspaces support, ntsync, BBRv3, IPv6 NAT, TTL targets, the
unicode fix and WildKernels' optimization patches (each can be switched off), and, without a switch,
the fixes LineageOS's kernel lacks (see *Fixes*). HZ stays 250, and nothing moves between module and
built-in: LineageOS's own driver files (304 of them) have to load.

**Not tested on a phone as they are now.** The three default sources (`ksun`, `apatch`, `none`, all
features on) were built on a PC with this branch's steps, and the `ksun` and `apatch` builds were
started in the emulated phone with LineageOS's own drivers (`tested-sources.txt`). The `ksun` source
as it was before the fixes is that of the kernel in our own LineageOS ROM, which has run on the A55
since 2026-12-29. The `apatch` kernel has not been patched yet.

## Running it

On GitHub: Actions → *Build LineageOS kernel (a55x)* → *Use workflow from: a556b-lineage*, or

    gh workflow run lineage.yml --ref a556b-lineage -f root=apatch

(`a556b`, the default branch, only has a placeholder of the workflow, because GitHub offers *Run
workflow* only for files that are there as well.) On the free runner a run takes about 45 minutes
(the first two took 42 and 40): the untouched kernel with its modules, then ours, with ThinLTO on
four cores.
That runner has Ubuntu 24.04, whose pahole (1.25) is the one LineageOS's builds report. The larger
runners (`runner=github-large`) have Ubuntu 26.04, with pahole 1.31 and Python 3.14: the gates do not
mind (both kernels of a run are built on the same runner, and our kernels let modules load with
other type data, `CONFIG_MODULE_ALLOW_BTF_MISMATCH`), but the kernel's type data (BTF) and its
`CONFIG_PAHOLE_VERSION` then differ from LineageOS's. The job summary names the tools of each run.
The result is the artifact `a55x-LOS24.0-g<commit><suffix>...-AnyKernel3.zip` (the zip itself), and
`report-<root>-<run>` with the logs; the job summary says what was built and checked.

With `droidspace` off, choose `roms=official`: our own ROM's drivers need the user namespaces that
`droidspace` turns on, so a run with `droidspace` off and `own` among the ROMs stops at its start.

On a PC with the build tools of a kernel (clang/LLVM, pahole, OpenSSL headers):

    CLANG=host ROOT=ksun lineage/ci/build.sh

`CLANG=host` takes the clang in `PATH` instead of downloading AOSP's r596125 (about 1 GB). The
script's header lists all settings; the stages can be run one by one.

## What a run does

1. **fetch**: LineageOS's kernel at the pinned commit; the parts the chosen kernel is built with
   (KernelSU-Next, SUSFS and NoMount for `ksun`, Baseband Guard unless it is switched off,
   WildKernels' kernel_patches always) at the pins in `build/apply-features.sh`, cloned from their
   own projects with their history (their build files read it: KernelSU-Next counts its version in
   it, NoMount its build number, Baseband Guard compiles in its origin and commit; of kernel_patches
   only the files are needed); the installer, branch `a55x-lineage` of
   allmycodeisfromllm/AK3-osm0sis, which has to hold the reviewed files (`AK3_TREE` in `ci/build.sh`).
2. **toolchain**: AOSP clang r596125, the compiler of LineageOS's nightlies, from googlesource at a
   pinned commit; `ci/tree-id.py` checks that every unpacked file is the one that commit holds.
3. **baseline**: the untouched kernel and its modules (`out-base`).
4. **nightly**: the untouched kernel against LineageOS's published build: same kernel commit, the
   same configuration (apart from the lines that only describe the compiler), the same exports with
   the same CRCs, and a vbmeta with verification off. LineageOS deletes its builds after a few
   weeks, so what was read of a build when it matched is kept in `nightly/<date>/`
   (`build/check-nightly.py --save`), and the run checks against that; the newest published build
   is read as well (a warning, no failure, if it no longer matches or cannot be read).
5. **variant**: a copy of the source with our parts (`build/apply-features.sh`), and its checksum. If
   it is one of `tested-sources.txt`, it is a source that was built and started before.
6. **image**: our kernel.
7. **gates**: `build/gates.sh`, all of which have to pass before anything is packed:

   | gate | |
   |---|---|
   | published | the untouched kernel is the one of a published build (step 4) |
   | baseline-files, modified-files | each output folder belongs to one build |
   | commit | our kernel is built from the same LineageOS commit |
   | exports | no export removed or changed; module imports, configuration differences on `build/reviewed/config.txt` |
   | layouts | type layouts unchanged, or on `build/reviewed/layout.txt` |
   | headers | changed header files on `build/reviewed/headers.txt` |
   | generated | offsets and constants for assembly code unchanged |
   | protected | no protected symbols: LineageOS's GKI modules, whose signature our kernel does not know, export some of them (rfkill, Bluetooth, usbnet ...) and would be refused for it |
   | closed-range | the part of the kernel Samsung's bootloader closes to all devices ends before memory the kernel gives back |
   | managers | the manager apps KernelSU-Next obeys are the ones chosen |
   | parts | what KernelSU-Next, Baseband Guard and NoMount compiled in from their git copies (version, origin, commit, build number) is what their pins give (`build/parts.txt`): another clone address or a shallow clone would change it unseen by the source checksum |
   | root | the root solution is the one chosen (for `apatch`: no KernelSU, KALLSYMS and KALLSYMS_ALL on, init memory kept) |
   | type-data | drivers whose type data (BTF) is of another build are loaded: `CONFIG_MODULE_ALLOW_BTF_MISMATCH` is on. LineageOS's settings had it at the pinned commit and lost it on 2026-12-29 (4316d299f546); without it a rebuilt kernel refuses most of the ROM's drivers, and the phone does not start |
   | rom-drivers | the drivers LineageOS's build and our own ROM bring (`roms/*.needs`) find every symbol they need, with their CRC |

8. **pack**: the AnyKernel3 zip. Its `pack.sh` packs only an Image with a record of passing today's
   gates.

## Fixes

Every kernel gets these, whatever `root` is. They have to apply exactly (`FIXES` in
`build/apply-features.sh`): when LineageOS has repaired something, its patch no longer applies, the
run stops, and the patch goes.

| patch | |
|---|---|
| `0005-exec-...` | CVE-2026-98260: when a program with several threads starts another one and that fails, the kernel could go on using a timer it had already freed, which any app can cause. Fixed in Linux 6.1.191 |
| `0006-f2fs-...` | reserving space for a pinned file on the data partition never ended, and after it nothing could be written there any more. Left over from LineageOS's merge with Samsung's source |
| `0007-usb-...` | pulling the USB cable while USB tethering was busy crashed the kernel. Linux checks for it, Samsung's version of the file does not |

The last two were reproduced in the emulator, and no longer happen with the patches. LineageOS's own
kernel still had all three on 2026-12-31 (4316d299f546).

Left alone: shrinking the data partition while it is in use hangs as well, because LineageOS's
`f2fs_resize_fs()` gives back a write permission it never took. Only root can ask for it
(`F2FS_IOC_RESIZE_FS`), and nothing in LineageOS is known to do so.

## Flashing, and system updates

The zip writes only the kernel, into `boot` of the slot that is running, from recovery. It checks its
own files first, and refuses a ROM whose own kernel was built from another kernel commit (One UI
included): LineageOS's driver files only load into a kernel of their commit, and without them the
phone does not start, recovery included. It checks the image it built and the partition after
writing, and puts the previous image back if writing fails.

A LineageOS update brings its own kernel into the other slot. After every update: start the new
build once, check it, then flash the zip again. The zip refuses a build whose kernel is another
version or commit (then a kernel has to be built from that commit first: see *A new LineageOS
kernel commit*). A new build of the same commit gets past it even if LineageOS changed the kernel's
settings, and then its drivers may not load into ours. So check every new build before flashing,
on a PC that has a baseline of the pinned commit (`lineage/out-base` after a run there):

    python3 -I -B lineage/build/check-nightly.py lineage/out-base <date of the build, e.g. 20261230>

has to say that the build's kernel matches the baseline (exit status 0; it reads a few MB of the
build from LineageOS's servers). Or run the workflow again while that build is the newest one: its
summary has to say "the newest published build: matches (read now)". Keep the `boot.img` of the
installed LineageOS build at hand: it is the way back.

## APatch

The `apatch` zip flashes an unrooted kernel. Patch the boot image in the APatch app afterwards, as on
One UI. Only this kernel may be patched with APatch (or KPatch-Next): the A55's bootloader takes the
target of the kernel's first jump as the end of the part no device may touch, APatch moves that jump
behind the kernel's data, and a kernel that then gives its init memory back crashes some time after
Android has started. `patches/0004-arm64-mm-keep-init-memory-reserved-for-APatch.patch` keeps that
memory reserved (4992 KiB in this kernel, 4.4 MiB in One UI's; the job summary gives the figure of
each build). It is the patch of branch `a556b-apatch`, which ran on this phone with One UI for 43
hours without a fault. In the emulated phone this kernel says at every start that it keeps the
memory (`Keeping unused kernel memory: 4992K (for APatch)`); patched, it has not run yet. KernelPatch 0.14.0, the one in APatch's current release, can
freeze the phone while apps are installed or updated (KernelPatch pull requests 326 and 327 address
it; not in a release yet).

## Pins, and when they go away

The pins are in `build/apply-features.sh`, and `build/parts.txt` holds what the parts compile in
from them (KernelSU-Next's version 33767 and tag, Baseband Guard's origin and commit, NoMount's
build number), which the gate `parts` holds each kernel against. In December 2026 pershoot rewrote
the branches of his KernelSU-Next and susfs4ksu forks: the pinned commits are on no branch there
any more, and the fetch takes them by their hash. That works as long as GitHub and GitLab keep
them. GitLab's housekeeping may remove commits that are on no branch after a grace period of two
weeks, so the SUSFS pin may be gone from mid-January 2027. Then a `ksun` run stops and names the
commit (the other kernels do not fetch these parts). To build the same source, run it with the
inputs `deps_archive` and `deps_sha256`: the https address of a copy of `deps/` (a `.tar.zst` of the
five folders with their `.git`, as the own ROM's `kernel/parts.tar.zst`) and its sha256. A copy of
today's pins is the pre-release `lineage-parts-2026-12-29` of this repository, whose notes give both
values: run 52549467370 built the same source from it (`5c05697e…`, before the fixes) as run
52537765745 did from the projects, and all gates passed in both. Or pin new commits: then the source
is a new one, `build/parts.txt` takes the values they compile in (from
`out-<root>/<folder>/.*.o.cmd`; `build/check-parts.py` names them), and the checks below have to be
made anew.

The installer is pinned too: `AK3_TREE` in `ci/build.sh` is the git tree of the reviewed files of
branch `a55x-lineage`, and the fetch stops if the branch holds other files. After a change there,
review it, then pin its tree (`git rev-parse HEAD^{tree}`).

## A new LineageOS kernel commit

A kernel from here fits only LineageOS builds of the pinned commit. When LineageOS's builds carry a
new one (`nightly` warns), on a PC with the new build's files:

1. pin the new commit (`LOS_COMMIT` in `build/apply-features.sh`) and check that every patch still
   applies. Where one of the fixes does not, look whether LineageOS has it by now, and drop it then;
2. build the baseline and save the facts of the new build:
   `build/check-nightly.py out-base <date> --save nightly`;
3. save the needs of the new build's drivers, and of our own ROM's once it is rebuilt:
   `build/rom-needs.py save "<title>" <folders with the .ko files> > roms/<name>-<date>.needs`;
4. go through the gates' reviewed lists again, start the kernels in the emulated phone, and add the
   sources to `tested-sources.txt`.

## Files

| | |
|---|---|
| `ci/build.sh` | the whole run, in stages |
| `ci/tree-id.py` | the git tree id of a folder (checks the compiler) |
| `build/` | the PC project's scripts (`apply-features.sh`, `make-image.sh`, `make-modules.sh`, `gates.sh` and the checks it runs, `check-nightly.py`) and those made for this branch: `rom-needs.py`, `check-parts.py` with `parts.txt` |
| `build/reviewed/` | the reviewed differences the gates accept |
| `nightly/<date>/` | what was read of a published LineageOS build that matched |
| `roms/*.needs` | what each ROM's drivers need from the kernel |
| `patches/` | the fixes every kernel gets (0005 to 0007), and the patch of the `apatch` kernel (0004) |
| `tested-sources.txt` | sources that were built and started before |

`/proc/config.gz` of these kernels shows `CONFIG_IP6_NF_NAT` as off although IPv6 NAT is built in: the
IPv6 NAT patch makes the stored configuration say so on purpose.
