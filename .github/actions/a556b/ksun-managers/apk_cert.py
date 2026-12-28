#!/usr/bin/env python3
"""Print the certificate a KernelSU-Next kernel sees in an APK, as 0x<size>:<sha256>.

    python3 -I apk_cert.py <app.apk>

Follows check_v2_signature() in KernelSU-Next's kernel/manager/apk_sign.c and exits with the reason
where the kernel would refuse the APK whatever certificate it trusts. Like the kernel it does not
verify the signature: Android does that when the app is installed, `apksigner verify` before.
"""
import hashlib
import struct
import sys

V2_SIGNATURE = 0x7109871A
VERITY_PADDING = 0x42726577
OTHER_SIGNATURES = {0xF05368C0: "a v3 signature", 0x1B93AD61: "a v3.1 signature"}
CERT_MAX_LENGTH = 1024


class Refused(Exception):
    pass


def number(data, pos, end, fmt):
    size = struct.calcsize(fmt)
    if pos < 0 or pos > end or size > end - pos:
        raise Refused("truncated APK")
    return struct.unpack_from(fmt, data, pos)[0], pos + size


def prefixed(data, pos, end):
    """A value with its length in front: where it starts and where it ends."""
    length, pos = number(data, pos, end, "<I")
    if length > end - pos:
        raise Refused("malformed v2 signature block")
    return pos, pos + length


def first_certificate(data, pos, end):
    pos, signers_end = prefixed(data, pos, end)
    pos, signer_end = prefixed(data, pos, signers_end)
    pos, signed_data_end = prefixed(data, pos, signer_end)
    _, pos = prefixed(data, pos, signed_data_end)  # digests
    pos, certificates_end = prefixed(data, pos, signed_data_end)
    start, stop = prefixed(data, pos, certificates_end)
    return data[start:stop]


def end_of_central_directory(data):
    for comment in range(0x10000):
        length, pos = number(data, len(data) - comment - 2, len(data), "<H")
        if length == comment:
            magic, _ = number(data, pos - 22, len(data), "<I")
            if magic == 0x06054B50:
                return pos - 22
    raise Refused("not a zip file")


def kernel_view(data):
    eocd = end_of_central_directory(data)
    if eocd >= 20 and number(data, eocd - 20, len(data), "<I")[0] == 0x07064B50:
        raise Refused("ZIP64 archive")
    cd_size, pos = number(data, eocd + 12, len(data), "<I")
    cd, _ = number(data, pos, len(data), "<I")
    if cd > eocd or cd_size != eocd - cd or cd < 0x20:
        raise Refused("malformed central directory")

    pairs_end = cd - 0x18
    size, pos = number(data, pairs_end, cd, "<Q")
    if data[pos:cd] != b"APK Sig Block 42":
        raise Refused("no APK signing block, the APK is unsigned")
    if size < 0x18 or size > cd - 8 or number(data, cd - size - 8, pairs_end, "<Q")[0] != size:
        raise Refused("malformed APK signing block")

    certificates = []
    pos = cd - size
    while pos < pairs_end:
        length, pos = number(data, pos, pairs_end, "<Q")
        if length < 4 or length > pairs_end - pos:
            raise Refused("malformed APK signing block")
        block, _ = number(data, pos, pos + length, "<I")
        if block == V2_SIGNATURE:
            certificates.append(first_certificate(data, pos + 4, pos + length))
        elif block != VERITY_PADDING:
            what = OTHER_SIGNATURES.get(block, f"signing block 0x{block:08x}")
            raise Refused(f"it holds {what}, only one v2 signature is allowed")
        pos += length

    if len(certificates) != 1:
        raise Refused(f"{len(certificates)} v2 signatures instead of one")
    if len(certificates[0]) > CERT_MAX_LENGTH:
        raise Refused(f"certificate of {len(certificates[0])} bytes, the kernel takes at most {CERT_MAX_LENGTH}")
    return f"0x{len(certificates[0]):x}:{hashlib.sha256(certificates[0]).hexdigest()}"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: apk_cert.py <app.apk>")
    try:
        with open(sys.argv[1], "rb") as apk:
            print(kernel_view(apk.read()))
    except Refused as reason:
        sys.exit(f"the kernel would refuse {sys.argv[1]}: {reason}")
