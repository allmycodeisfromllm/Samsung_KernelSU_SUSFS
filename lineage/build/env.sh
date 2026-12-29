# Build environment shared by make-image.sh and make-modules.sh (sourced, not run).

export ARCH=arm64 LLVM=1 LLVM_IAS=1

# A build must not depend on the shell it was started from. These are the variables the kernel's
# makefiles and Kconfig would take from the environment and that change the code, the configuration
# or the release string: BUILD_NUMBER and LOCALVERSION end up in the release, KCFLAGS and its
# relatives add compiler flags, KCONFIG_* and KBUILD_DEFCONFIG redirect the configuration,
# CROSS_COMPILE picks another target, MAKEFLAGS can override any makefile variable, and the KSU_ ones
# would change which manager app KernelSU-Next obeys or the version it reports. (This is the list of
# variables known to matter, not a proof that no other one can.)
unset BUILD_NUMBER LOCALVERSION \
      KCFLAGS KAFLAGS KCPPFLAGS KRUSTFLAGS HOSTCFLAGS HOSTCXXFLAGS HOSTLDFLAGS HOSTLDLIBS \
      KCONFIG_CONFIG KCONFIG_ALLCONFIG KCONFIG_DEFCONFIG_LIST KBUILD_DEFCONFIG KBUILD_OUTPUT \
      KBUILD_EXTMOD KBUILD_EXTRA_SYMBOLS CROSS_COMPILE CROSS_COMPILE_COMPAT SUBARCH DTC_FLAGS \
      MAKEFLAGS MFLAGS MAKEOVERRIDES GNUMAKEFLAGS \
      KSU_NEXT_MANAGER_LIST KSU_MANAGER_PACKAGE KSU_GIT_VERSION_VALID
# Without these two, the login and host name of this PC would be readable by every app on the
# phone through /proc/version. (KBUILD_BUILD_TIMESTAMP and KBUILD_BUILD_VERSION are left to the
# caller: they only change the date and the "#1" in that line.)
export KBUILD_BUILD_USER=${KBUILD_BUILD_USER:-build} KBUILD_BUILD_HOST=${KBUILD_BUILD_HOST:-a55x-lineage}

# certs/extract-cert.c in this tree calls the OpenSSL ENGINE API, which OpenSSL 4 no longer has, so
# the kernel's host tools are pointed at the OpenSSL 3 compat package when the default libcrypto is
# too new. Only host tools (extract-cert, sign-file) are affected.
if ! ossl=$(pkg-config --modversion libcrypto 2>/dev/null); then
  echo "pkg-config cannot find libcrypto (OpenSSL development files); the kernel's host tools need it" >&2
  return 1
fi
if [ "${ossl%%.*}" -ge 4 ]; then
  if [ -f /usr/lib/openssl-3/pkgconfig/libcrypto.pc ]; then
    export PKG_CONFIG_PATH=/usr/lib/openssl-3/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}
    echo "host libcrypto is $ossl: using OpenSSL $(pkg-config --modversion libcrypto) for the kernel host tools"
  else
    echo "host libcrypto is $ossl and no OpenSSL 3 compat package was found; certs/extract-cert will not link" >&2
    return 1
  fi
fi
