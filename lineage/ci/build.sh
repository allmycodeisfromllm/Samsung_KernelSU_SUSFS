#!/usr/bin/env bash
# One kernel for the Galaxy A55 (a55x) on LineageOS 24.0, from LineageOS's source to the flashable
# zip, the way .github/workflows/lineage.yml builds it. Runs on GitHub's runners and on a PC alike.
#
#   lineage/ci/build.sh [stage ...]         (no stage: all of them, in this order)
#     fetch      LineageOS's kernel, our parts at the pins of build/apply-features.sh, the installer
#     toolchain  the compiler: AOSP clang r596125 (LineageOS builds its nightlies with it), or the host's
#     baseline   the untouched kernel and its modules (out-base), the stand-in for the published ones
#     nightly    the baseline against the published LineageOS builds (nightly/: facts stored when they
#                matched, so this works after LineageOS has deleted the build; and the newest build live)
#     variant    a copy of the source with our features (kernel-<root>), and its checksum
#     image      build it (out-<root>)
#     gates      build/gates.sh: everything a kernel has to pass before it is packed
#     pack       the AnyKernel3 zip (dist/)
#     report     report/summary.md (on GitHub also the job summary)
#
# Everything happens in lineage/, laid out as the PC project (build/, deps/, kernel/, out-base/,
# AnyKernel3-lineage/, dist/), so each script there runs with its own defaults. fetch and toolchain
# reuse what is there once they have checked it (the commits, the compiler's files, the installer's
# files); baseline, variant, image and pack stop if what they would make is there already.
#
# Environment (all optional):
#   ROOT          ksun: KernelSU-Next with SUSFS; apatch: the base kernel for APatch (patch it in the
#                 APatch app after flashing); none: no root                           [ksun]
#   MANAGERS      own | own+official | official: the manager apps KernelSU-Next obeys   [own]
#   NOMOUNT       true|false, ksun only (SUSFS always comes with KernelSU-Next here)  [true]
#   BBG UNICODEFIX DROIDSPACE MACVLAN NTSYNC BBRV3 IPV6_NAT TTL OPTIMIZATION
#                 true|false, see build/apply-features.sh                             [true]
#   KERNEL_SUFFIX appended to the release; auto: -Wild, -Wild-APatch or -Wild-rootless  [auto]
#   ROMS          whose drivers the kernel has to fit, names of lists in roms/       [official own]
#   CLANG         r596125 | host (the clang, ld.lld and llvm tools in PATH)          [r596125]
#   DEPS_ARCHIVE  take deps/ from this .tar.zst (path or https URL; DEPS_SHA256 must be its sha256)
#                 instead of from the projects themselves: for when a pinned commit is gone there
#   LIVE_CHECK    true|false: also hold the baseline against the newest published build  [true]
#                 (a warning if it does not match or cannot be read, no failure)
#   JOBS          parallel compiler jobs                                              [nproc]
set -euo pipefail

L=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$L"
export PYTHONDONTWRITEBYTECODE=1
STAGES="fetch toolchain baseline nightly variant image gates pack report"
LOS_VERSION=24.0
KERNEL_URL=https://github.com/LineageOS/android_kernel_samsung_a55x
AK3_URL=https://github.com/allmycodeisfromllm/AK3-osm0sis
AK3_BRANCH=a55x-lineage
# the git tree of the installer's files as they were reviewed: zips are packed with these files and no
# others. A change on the branch is reviewed first, then its tree (git rev-parse HEAD^{tree}) goes here.
AK3_TREE=7c908f42aba53d0a6034967d19430da1ddea3088
# platform/prebuilts/clang/host/linux-x86 at the commit LineageOS's lineage-24.0 manifest named in
# December 2026, and the git tree of its clang-r596125 folder (9230 files, 3.46 GiB)
CLANG_COMMIT=29182889399818f97baa65ea238c80e8117981eb
CLANG_TREE=95fa94380c2c7cc6632328f2bd9c39a8fdad9d31
CLANG_URL=https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+archive/$CLANG_COMMIT/clang-r596125.tar.gz
# The version of the KernelSU-Next we pin, as its Kbuild counts it from pershoot's history (the
# version of our own manager app as well), from build/parts.txt, whose values the gate parts holds
# the built kernel against. Another number means that history was rewritten.
KSU_VERSION_EXPECTED=$(awk '$3 == "KSU_VERSION" { print $4 }' build/parts.txt)

say() { printf '\n>>>> %s\n' "$*"; }
die() {
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::error::$*"; else echo "ERROR: $*"; fi >&2
  exit 1
}
warn() {
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning::$*"; else echo "WARNING: $*"; fi >&2
}

# --- what to build ---------------------------------------------------------------------------------
pins() {
  local n v
  for n in LOS_COMMIT KERNEL_PATCHES_PIN KSU_PIN SUSFS_BASE SUSFS_PIN NOMOUNT_PIN BBG_PIN; do
    v=$(sed -n "s/^$n=[^0-9a-f]*\([0-9a-f]\{40\}\).*/\1/p" build/apply-features.sh)
    [ "$(printf '%s\n' "$v" | grep -c .)" = 1 ] || die "build/apply-features.sh has no single pin $n"
    printf -v "$n" %s "$v"
  done
}
settings() {
  ROOT=${ROOT:-ksun}
  case $ROOT in
    ksun)   KSUN=true; SUSFS=true; NOMOUNT=${NOMOUNT:-true}; ROOTLESS=false; APATCH=false; auto=-Wild ;;
    apatch) KSUN=false; SUSFS=false; NOMOUNT=false; ROOTLESS=false; APATCH=true; auto=-Wild-APatch ;;
    none)   KSUN=false; SUSFS=false; NOMOUNT=false; ROOTLESS=true; APATCH=false; auto=-Wild-rootless ;;
    *) die "ROOT must be ksun, apatch or none, not '$ROOT'" ;;
  esac
  case ${KERNEL_SUFFIX:-auto} in auto) SUFFIX=$auto ;; *) SUFFIX=$KERNEL_SUFFIX ;; esac
  [[ $SUFFIX =~ ^-[A-Za-z0-9._-]+$ ]] || die "KERNEL_SUFFIX must be auto or '-' followed by letters, digits, '.', '_', '-'"
  MANAGERS=${MANAGERS:-own}
  case $MANAGERS in own|own+official|official) ;; *) die "MANAGERS must be own, own+official or official" ;; esac
  ROMS=${ROMS:-official own}
  [[ $ROMS =~ ^[a-z0-9-]+( [a-z0-9-]+)*$ ]] || die "ROMS must be names of lists in roms/, separated by spaces"
  # LineageOS's own configuration has no user namespaces; only DROIDSPACE turns them on. Drivers that
  # use what kernel/user_namespace.c exports would stop the run at the gate rom-drivers, once both
  # kernels are built: such a choice is refused here, at the start
  if [ "${DROIDSPACE:-true}" != true ]; then
    local name list f
    for name in $ROMS; do
      # the newest list of that ROM, as gates.sh picks it (the glob sorts by date)
      list=
      for f in roms/"$name"-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9].needs; do
        if [ -f "$f" ]; then list=$f; fi
      done
      [ -n "$list" ] || die "ROMS names '$name', but roms/ has no list $name-<yyyymmdd>.needs"
      if grep -qE '^import (__put_user_ns|current_in_userns|(make|from)_k(uid|gid|projid)|from_k(uid|gid|projid)_munged)( |$)' "$list"; then
        die "the drivers of '$name' ($list) need user namespaces, which only DROIDSPACE turns on: keep droidspace, or choose roms=official"
      fi
    done
  fi
  TREE=kernel-$ROOT OUT=out-$ROOT
  export KSUN SUSFS NOMOUNT ROOTLESS APATCH MANAGERS ROOT ROMS
}
use_toolchain() {
  case ${CLANG:-r596125} in
    r596125)
      [ -x "$L/toolchain/clang-r596125/bin/clang" ] || die "no compiler yet: run the toolchain stage"
      export PATH=$L/toolchain/clang-r596125/bin:$PATH
      clang --version | head -n 1 | grep -q 'based on r596125' || die "the clang in PATH is not r596125" ;;
    host) ;;
    *) die "CLANG must be r596125 or host, not '$CLANG'" ;;
  esac
  local t
  for t in clang ld.lld llvm-ar llvm-nm llvm-objcopy llvm-strip; do
    command -v "$t" >/dev/null || die "$t is not in PATH"
  done
}
JOBS=${JOBS:-$(nproc)}

# One checksum for all files and links of a source folder, without git's own data: the function of
# the build script (job.sh) of our own ROM, so the two can be compared. In the C locale, as
# on GitHub's runners: sort puts names in another order under en_US or de_DE, and the sum changes.
sum_of() {
  (
    export LC_ALL=C
    cd "$1"
    {
      find . -name .git -prune -o -type f -print0 | sort -z | xargs -0 sha256sum
      find . -name .git -prune -o -type l -printf '%p -> %l\n' | sort
    } | sha256sum | cut -d' ' -f1
  )
}

# --- stages ----------------------------------------------------------------------------------------
# a component at its pin, cloned from its own project with the history its Kbuild reads (no shallow
# clones: KernelSU-Next counts its version in it, NoMount its build number, Baseband Guard names its
# origin and commit) and with the origin's address as it is, since Baseband Guard compiles it in.
# Branch "-": only the pinned commit itself, for a project of which only the files are used.
get() { # <name in deps> <url> <pin> <the project's main branch, or ->
  local d=deps/$1
  if [ -e "$d" ]; then
    git -C "$d" cat-file -e "$3^{commit}" 2>/dev/null || die "$d is there but lacks $3"
    echo "$1: there already"; return
  fi
  git init -q "$d"
  git -C "$d" remote add origin "$2"
  if [ "$4" = - ]; then
    git -C "$d" fetch -q --depth=1 --no-tags origin "$3"
    git -C "$d" -c advice.detachedHead=false checkout -q --detach "$3"
    echo "$1: ${3:0:12} ($(git -C "$d" log -1 --format=%cs "$3"), files only) from $2"
    return
  fi
  git -C "$d" fetch -q --tags origin "+refs/heads/$4:refs/remotes/origin/$4"
  git -C "$d" symbolic-ref refs/remotes/origin/HEAD "refs/remotes/origin/$4"
  if ! git -C "$d" cat-file -e "$3^{commit}" 2>/dev/null; then
    echo "$1: ${3:0:12} is not on $4 (any more), fetching it by its hash"
    git -C "$d" fetch -q origin "$3" 2>/dev/null || true
    git -C "$d" cat-file -e "$3^{commit}" 2>/dev/null \
      || die "$1: the pinned commit $3 can no longer be fetched from $2. Take deps from a copy (DEPS_ARCHIVE) or pin a new commit."
  fi
  git -C "$d" -c advice.detachedHead=false checkout -q --detach "$3"
  echo "$1: ${3:0:12} ($(git -C "$d" log -1 --format=%cs "$3")) from $2"
}

# a part taken from DEPS_ARCHIVE: there with its .git, at its pin, as the fetch from its project leaves it
from_archive() { # <name in deps> <pin>
  local d=deps/$1
  [ -d "$d/.git" ] || die "$DEPS_ARCHIVE holds no $1 (a folder $1 with its .git)"
  git -C "$d" cat-file -e "$2^{commit}" 2>/dev/null || die "$DEPS_ARCHIVE: $1 lacks the pinned commit $2"
  git -C "$d" -c advice.detachedHead=false checkout -q --detach "$2"
  echo "$1: ${2:0:12} ($(git -C "$d" log -1 --format=%cs "$2")) from the archive"
}

stage_fetch() {
  pins
  settings
  mkdir -p deps report
  say "LineageOS kernel ${LOS_COMMIT:0:12}"
  if [ -e kernel ]; then
    [ "$(git -C kernel rev-parse HEAD)" = "$LOS_COMMIT" ] || die "kernel/ is there, but not at $LOS_COMMIT"
    echo "kernel: there already"
  else
    git init -q kernel
    git -C kernel remote add origin "$KERNEL_URL"
    # no tags: with one in reach the kernel's release would name it instead of the commit
    git -C kernel fetch -q --depth=1 --no-tags origin "$LOS_COMMIT"
    git -C kernel -c advice.detachedHead=false checkout -q --detach "$LOS_COMMIT"
  fi
  [ -z "$(git -C kernel status --porcelain)" ] || die "kernel/ has changes"

  say "Our parts"
  if [ -n "${DEPS_ARCHIVE:-}" ]; then
    local a=$DEPS_ARCHIVE d tmp=
    [ -n "${DEPS_SHA256:-}" ] || die "DEPS_ARCHIVE needs DEPS_SHA256"
    [ -z "$(ls -A deps)" ] || die "deps/ is not empty"
    # downloaded outside report/, which is uploaded also when this stage fails
    case $a in https://*)
      tmp=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/deps.XXXXXX")
      curl -fsSL --retry 3 -o "$tmp/deps.tar.zst" "$a"
      a=$tmp/deps.tar.zst ;;
    esac
    [ "$(sha256sum "$a" | cut -d' ' -f1)" = "$DEPS_SHA256" ] || die "$DEPS_ARCHIVE is not the archive DEPS_SHA256 names"
    tar --zstd -xf "$a" -C deps
    if [ -n "$tmp" ]; then rm -f "$tmp/deps.tar.zst"; rmdir "$tmp"; fi
    # each top folder has to be a part with its .git: without one, git would look further up and find
    # the builder's own repository
    for d in deps/*/; do
      [ -d "$d.git" ] || die "$DEPS_ARCHIVE: ${d%/} is not a git repository (the archive has to hold the part folders with their .git at the top, as the own ROM's kernel/parts.tar.zst)"
      GIT_CEILING_DIRECTORIES=$L/deps git -C "$d" reset -q --hard
    done
    echo "deps from $DEPS_ARCHIVE ($DEPS_SHA256): $(ls deps | tr '\n' ' ')"
    # the parts this kernel is built with, at their pins
    from_archive kernel_patches "$KERNEL_PATCHES_PIN"
    if [ "$KSUN" = true ]; then from_archive KernelSU-Next "$KSU_PIN"; from_archive susfs4ksu "$SUSFS_PIN"; fi
    if [ "$NOMOUNT" = true ]; then from_archive NoMount "$NOMOUNT_PIN"; fi
    if [ "${BBG:-true}" = true ]; then from_archive Baseband-guard "$BBG_PIN"; fi
  else
    # only the parts this kernel is built with (as build/apply-features.sh uses them), so that a pin
    # gone from its project stops only the kernels that need it
    if [ "$KSUN" = true ]; then
      get KernelSU-Next https://github.com/pershoot/KernelSU-Next "$KSU_PIN" dev
      # simonpunk's SUSFS with pershoot's four commits on top (build/apply-features.sh checks the count)
      get susfs4ksu https://gitlab.com/simonpunk/susfs4ksu.git "$SUSFS_BASE" gki-android14-6.1
      if ! git -C deps/susfs4ksu cat-file -e "$SUSFS_PIN^{commit}" 2>/dev/null; then
        git -C deps/susfs4ksu remote add pershoot https://gitlab.com/pershoot/susfs4ksu.git
        git -C deps/susfs4ksu fetch -q pershoot "+refs/heads/gki-android14-6.1-dev:refs/remotes/pershoot/gki-android14-6.1-dev"
        if ! git -C deps/susfs4ksu cat-file -e "$SUSFS_PIN^{commit}" 2>/dev/null; then
          echo "susfs4ksu: ${SUSFS_PIN:0:12} is not on pershoot's gki-android14-6.1-dev (any more), fetching it by its hash"
          git -C deps/susfs4ksu fetch -q pershoot "$SUSFS_PIN" 2>/dev/null || true
        fi
        git -C deps/susfs4ksu cat-file -e "$SUSFS_PIN^{commit}" 2>/dev/null \
          || die "susfs4ksu: the pinned commit $SUSFS_PIN can no longer be fetched from pershoot's fork. Take deps from a copy (DEPS_ARCHIVE) or pin a new commit."
        git -C deps/susfs4ksu -c advice.detachedHead=false checkout -q --detach "$SUSFS_PIN"
      fi
      echo "susfs4ksu: ${SUSFS_PIN:0:12} = ${SUSFS_BASE:0:12} + $(git -C deps/susfs4ksu rev-list --count "$SUSFS_BASE..$SUSFS_PIN")"
    fi
    if [ "$NOMOUNT" = true ]; then get NoMount https://github.com/maxsteeel/nomount "$NOMOUNT_PIN" master; fi
    if [ "${BBG:-true}" = true ]; then get Baseband-guard https://github.com/vc-teahouse/Baseband-guard "$BBG_PIN" main; fi
    get kernel_patches https://github.com/WildKernels/kernel_patches.git "$KERNEL_PATCHES_PIN" -
  fi

  say "Installer"
  if [ -e AnyKernel3-lineage ]; then
    echo "AnyKernel3-lineage: there already"
  else
    git clone -q --depth=1 -b "$AK3_BRANCH" "$AK3_URL" AnyKernel3-lineage
  fi
  git -C AnyKernel3-lineage log -1 --format="AnyKernel3-lineage: %h %cs %s, files %T" | cat
  [ "$(git -C AnyKernel3-lineage rev-parse 'HEAD^{tree}')" = "$AK3_TREE" ] \
    || die "AnyKernel3-lineage does not hold the reviewed installer files (tree $AK3_TREE): review the change on $AK3_BRANCH, then pin its tree as AK3_TREE in ci/build.sh"
  [ -z "$(git -C AnyKernel3-lineage status --porcelain --untracked-files=all)" ] || die "AnyKernel3-lineage has changes"
  git -C AnyKernel3-lineage rev-parse HEAD > report/ak3-commit
}

stage_toolchain() {
  case ${CLANG:-r596125} in
    r596125)
      local t=toolchain/clang-r596125
      if [ ! -e "$t" ]; then
        mkdir -p toolchain
        say "AOSP clang r596125 from googlesource (about 1 GB)"
        curl -fL --retry 3 --retry-all-errors -sS -o toolchain/clang.tar.gz "$CLANG_URL"
        mkdir "$t"
        tar -xzf toolchain/clang.tar.gz -C "$t"
        rm -f toolchain/clang.tar.gz
      fi
      # googlesource packs the archive anew each time, so the files are checked, not the archive
      python3 -I -B ci/tree-id.py "$t" "$CLANG_TREE" ;;
  esac
  use_toolchain
  { clang --version | head -n 1; ld.lld --version | head -n 1; } | tee report/toolchain
  if command -v pahole >/dev/null; then echo "pahole $(pahole --version)" | tee -a report/toolchain
  else warn "pahole is not installed: the kernel's BTF (CONFIG_DEBUG_INFO_BTF) needs it"; fi
  # the larger runners have another Ubuntu than the standard one, with another pahole and Python
  echo "build host: $(sed -n 's/^PRETTY_NAME=//p' /etc/os-release 2>/dev/null | tr -d '"'), Python $(python3 -c 'import platform; print(platform.python_version())')" | tee -a report/toolchain
}

stage_baseline() {
  [ ! -e out-base ] || die "out-base/ is there already"
  use_toolchain
  say "The untouched kernel"
  bash build/make-image.sh kernel out-base "$JOBS"
  say "Its modules"
  bash build/make-modules.sh kernel out-base "$JOBS"
}

stage_nightly() {
  pins
  local d n=0
  : > report/nightly.log
  # what an earlier run read of the newest build (report/ is shared on a PC) says nothing about this one
  rm -f report/nightly-live report/nightly-live.log
  for d in nightly/*; do
    grep -qx "kernel_revision $LOS_COMMIT" "$d/facts.txt" 2>/dev/null || continue
    say "LineageOS's build ${d#nightly/}, as stored"
    python3 -I -B build/check-nightly.py out-base --facts "$d" 2>&1 | tee -a report/nightly.log
    n=$((n + 1))
  done
  [ $n -gt 0 ] || die "nightly/ holds no build of LineageOS's kernel commit $LOS_COMMIT"
  if [ "${LIVE_CHECK:-true}" = true ]; then
    say "LineageOS's newest build, read now"
    local rc=0
    python3 -I -B build/check-nightly.py out-base > report/nightly-live.log 2>&1 || rc=$?
    cat report/nightly-live.log
    # check-nightly.py: 0 all five checks hold, 1 one does not, 2 the build could not be read
    case $rc in
      0) echo "matches (read now)" > report/nightly-live ;;
      1) echo "does not match (read now)" > report/nightly-live
         warn "LineageOS's newest a55x build does not match this kernel source (report/nightly-live.log): a kernel built here fits only the builds listed under nightly/ and those that keep their kernel" ;;
      *) echo "could not be read" > report/nightly-live
         warn "LineageOS's newest a55x build could not be read (report/nightly-live.log): nothing is known about it" ;;
    esac
  else
    echo "not read (LIVE_CHECK=false)" > report/nightly-live
  fi
}

stage_variant() {
  pins
  settings
  [ ! -e "$TREE" ] || die "$TREE/ is there already"
  say "$TREE: the source with our features"
  git -C kernel worktree add -q --detach "../$TREE" "$LOS_COMMIT"
  DEPS=$L/deps KERNEL_SUFFIX=$SUFFIX bash build/apply-features.sh "$TREE" 2>&1 | tee report/apply-features.log
  if [ "$ROOT" = ksun ]; then
    local v
    [[ $KSU_VERSION_EXPECTED =~ ^[0-9]+$ ]] || die "build/parts.txt names no KSU_VERSION"
    v=$(sed -n 's/^KernelSU-Next \(v[^ ]*\) (\([0-9]*\), UAPI \([0-9]*\)).*/\2 \1 \3/p' report/apply-features.log)
    [ "${v%% *}" = "$KSU_VERSION_EXPECTED" ] \
      || die "KernelSU-Next counts its version as ${v%% *}, not $KSU_VERSION_EXPECTED: pershoot's history changed, the pin has to be checked anew"
    echo "$v" > report/ksu-version
  fi
  local sum tested
  sum=$(sum_of "$TREE")
  echo "$sum" > report/source.sha256
  tested=$(awk -v s="$sum" '$1 == s { $1 = ""; sub(/^ /, ""); print; exit }' tested-sources.txt)
  if [ -n "$tested" ]; then echo "$tested" > report/source-tested
  else rm -f report/source-tested; fi
  echo "source sha256 $sum: ${tested:-not one of the sources in tested-sources.txt}"
}

stage_image() {
  settings
  [ ! -e "$OUT" ] || die "$OUT/ is there already"
  use_toolchain
  say "$OUT: the kernel with our features"
  bash build/make-image.sh "$TREE" "$OUT" "$JOBS"
}

stage_gates() {
  settings
  # each workflow step is a shell of its own: check-outdir.py needs the llvm-objcopy of the compiler
  # that built the Image, which only use_toolchain puts in PATH
  use_toolchain
  say "Gates"
  bash build/gates.sh out-base "$OUT" 2>&1 | tee report/gates.log
}

zip_name() {
  pins
  settings
  local tags= v
  case $ROOT in
    ksun) v=$(cut -d' ' -f1 report/ksu-version 2>/dev/null) || true
          [[ $v =~ ^[0-9]+$ ]] || die "report/ksu-version names no KernelSU-Next version: run the variant stage first"
          tags=-KSUN$v-SUSFS; [ "$NOMOUNT" = true ] && tags=$tags-NM ;;
    apatch) case $SUFFIX in *APatch*) ;; *) tags=-APatch ;; esac ;;
    none) case $SUFFIX in *rootless*) ;; *) tags=-rootless ;; esac ;;
  esac
  echo "a55x-LOS$LOS_VERSION-g${LOS_COMMIT:0:12}$SUFFIX$tags-AnyKernel3.zip"
}

stage_pack() {
  settings
  local name
  name=$(zip_name)
  mkdir -p dist
  [ ! -e "dist/$name" ] || die "dist/$name is there already"
  say "dist/$name"
  bash AnyKernel3-lineage/pack.sh "$OUT/arch/arm64/boot/Image" "dist/$name"
  echo "$name" > report/zip-name
  if [ -n "${GITHUB_OUTPUT:-}" ]; then
    { echo "name=$name"; echo "zip=$L/dist/$name"; } >> "$GITHUB_OUTPUT"
  fi
}

stage_report() {
  pins
  settings
  local zip rec=$OUT/arch/arm64/boot/Image.gates-passed init= b e
  zip=dist/$(cat report/zip-name)
  [ -f "$zip" ] || die "$zip is missing: run the pack stage first"
  if [ "$ROOT" = apatch ]; then
    # the init memory 0004 keeps: what the kernel prints at boot ("Keeping unused kernel memory")
    b=$(awk '$3 == "__init_begin" { print $1 }' "$OUT/System.map")
    e=$(awk '$3 == "__init_end" { print $1 }' "$OUT/System.map")
    [[ $b =~ ^[0-9a-f]+$ && $e =~ ^[0-9a-f]+$ ]] || die "$OUT/System.map names no __init_begin and __init_end"
    init=$(( (0x$e - 0x$b) >> 10 ))
  fi
  cp "$OUT/.config" "report/config-$ROOT.txt"
  cp out-base/.config report/config-base.txt
  cp "$rec" report/gates-passed.txt
  {
    echo "## $(basename "$zip")"
    echo
    echo "**Not tested on a phone.** For the LineageOS $LOS_VERSION builds of the Galaxy A55 (a55x) whose own kernel is"
    echo "\`$(cat out-base/include/config/kernel.release)\`. The zip refuses a ROM whose kernel is another version or commit, but"
    echo "not a new build of the same commit: check each new build before flashing the zip on it (lineage/README.md,"
    echo "*Flashing, and system updates*). Flash it from recovery."
    echo
    echo "- zip sha256 \`$(sha256sum "$zip" | cut -d' ' -f1)\`, $(stat -c %s "$zip") bytes"
    echo "- kernel \`$(cat "$OUT/include/config/kernel.release")\`, Image sha256 \`$(sha256sum "$OUT/arch/arm64/boot/Image" | cut -d' ' -f1)\`"
    case $ROOT in
      ksun) read -r v tag uapi < report/ksu-version
            echo "- KernelSU-Next $tag ($v, UAPI $uapi) with SUSFS$([ "$NOMOUNT" = true ] && echo " and NoMount"), obeys managers: $MANAGERS" ;;
      apatch) echo "- the base kernel for APatch, without root: patch it in the APatch app after flashing. It keeps its init memory ($init KiB) reserved, as the One UI kernel of branch a556b-apatch does, which ran 43 hours patched without a fault; this kernel has not run patched yet" ;;
      none) echo "- no root solution" ;;
    esac
    echo "- features: BBG=${BBG:-true} UNICODEFIX=${UNICODEFIX:-true} DROIDSPACE=${DROIDSPACE:-true} MACVLAN=${MACVLAN:-true} NTSYNC=${NTSYNC:-true} BBRV3=${BBRV3:-true} IPV6_NAT=${IPV6_NAT:-true} TTL=${TTL:-true} OPTIMIZATION=${OPTIMIZATION:-true}"
    echo "- source: LineageOS/android_kernel_samsung_a55x @ \`$LOS_COMMIT\` with our parts; sha256 of the source \`$(cat report/source.sha256)\`"
    if [ -f report/source-tested ]; then echo "  - $(cat report/source-tested)"
    else echo "  - not one of the sources in lineage/tested-sources.txt: this configuration has not been started in the emulated phone"; fi
    echo "- tools: $(sed 's/$/;/' report/toolchain | tr '\n' ' ' | sed 's/; $//')"
    echo "- the untouched kernel built here matches LineageOS's build(s) $(sed -n 's/^baseline matched LineageOS build(s) //p' "$rec")$([ -f report/nightly-live ] && echo "; the newest published build: $(cat report/nightly-live)")"
    echo "- gates passed: $(sed -n 's/^gates: //p' "$rec")"
    echo "- the drivers of these ROMs find what they need: $(sed -n 's/^the drivers of these ROMs find what they need: //p' "$rec")"
    echo "- installer: allmycodeisfromllm/AK3-osm0sis $AK3_BRANCH @ \`$(cut -c1-12 report/ak3-commit)\`"
  } > report/summary.md
  cat report/summary.md
  [ -z "${GITHUB_STEP_SUMMARY:-}" ] || cat report/summary.md >> "$GITHUB_STEP_SUMMARY"
}

# Called on the file's last line together with exit: bash has then read the whole file before any
# stage runs, so a change to the file during a run (a git checkout, an edit) cannot break the run.
main() {
  [ $# -gt 0 ] || set -- $STAGES
  local s
  for s in "$@"; do
    case " $STAGES " in *" $s "*) ;; *) die "no stage '$s' (stages: $STAGES)" ;; esac
  done
  mkdir -p report
  for s in "$@"; do
    "stage_$s"
  done
}
main "$@"; exit
