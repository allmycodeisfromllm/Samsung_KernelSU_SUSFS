"""Reading an arm64 kernel Image: export table, embedded configuration, version banners; and the
signature appended to a module file. Shared by the scripts here (imported, not run)."""
import gzip
import re
import struct
import zlib

ENTRY = 12      # struct kernel_symbol with PREL32 relocations: value, name, namespace offsets (int each)


def elf_sections(path):
    """{name: (address, file offset, size)} of an ELF64 little-endian file."""
    with open(path, "rb") as f:
        head = f.read(64)
        if head[:4] != b"\x7fELF" or head[4] != 2 or head[5] != 1:
            raise ValueError(f"{path}: not a 64-bit little-endian ELF file")
        shoff, = struct.unpack_from("<Q", head, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", head, 0x3A)

        def header(i):
            f.seek(shoff + i * shentsize)
            name, _type, _flags, addr, off, size, link = struct.unpack("<IIQQQQI", f.read(44))
            return name, addr, off, size, link

        if shnum == 0:
            shnum = header(0)[3]
        if shstrndx == 0xFFFF:
            shstrndx = header(0)[4]
        _, _, stroff, strsize, _ = header(shstrndx)
        f.seek(stroff)
        names = f.read(strsize)
        out = {}
        for i in range(shnum):
            name, addr, off, size, _ = header(i)
            out.setdefault(names[name:names.index(b"\0", name)].decode(), (addr, off, size))
        return out


def symbols(path, names):
    """{name: (value, size in bytes)} of the named entries in an ELF file's symbol table. With LTO a
    file-local object is called "<name>.llvm.<number>"; that counts as <name>. Absent names are left out."""
    with open(path, "rb") as f:
        head = f.read(64)
        shoff, = struct.unpack_from("<Q", head, 0x28)
        shentsize, shnum = struct.unpack_from("<HH", head, 0x3A)

        def header(i):
            f.seek(shoff + i * shentsize)
            return struct.unpack("<IIQQQQIIQQ", f.read(64))

        found = {}
        for i in range(shnum):
            h = header(i)
            if h[1] != 2:                       # SHT_SYMTAB
                continue
            strings = header(h[6])
            f.seek(strings[4])
            strs = f.read(strings[5])
            f.seek(h[4])
            table = f.read(h[5])
            for off in range(0, len(table) - 23, 24):
                name, _info, _other, _shndx, value, size = struct.unpack_from("<IBBHQQ", table, off)
                text = strs[name:strs.index(b"\0", name)].decode("ascii", "replace")
                base = text.split(".llvm.")[0]
                if base in names:
                    found[base] = (value, size)
        return found


def symbol_sizes(path, names):
    """{name: size in bytes}, see symbols()."""
    return {name: size for name, (_value, size) in symbols(path, names).items()}


def symbol_values(path, names):
    """{name: address}, see symbols()."""
    return {name: value for name, (value, _size) in symbols(path, names).items()}


def read_symvers(path):
    """{symbol: (crc, is_gpl, namespace)} of the lines vmlinux itself exports."""
    table = {}
    with open(path) as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 4 and parts[2] == "vmlinux":
                table[parts[1]] = (int(parts[0], 16), parts[3].startswith("EXPORT_SYMBOL_GPL"),
                                   parts[4] if len(parts) > 4 else "")
    return table


def cstring(buf, pos):
    if not 0 <= pos < len(buf):
        raise ValueError("a symbol entry points outside the bytes at hand")
    end = buf.index(b"\0", pos)
    return buf[pos:end].decode("ascii", "replace")


def walk_exports(buf, ksymtab, n_plain, n_gpl):
    """The export table that starts at buf[ksymtab]: __ksymtab, __ksymtab_gpl, __kcrctab,
    __kcrctab_gpl back to back, as the kernel's linker script lays them out.
    Returns {symbol: (crc, is_gpl, namespace)}; raises ValueError if it does not parse."""
    crcs = ksymtab + ENTRY * (n_plain + n_gpl)
    if ksymtab < 0 or crcs + 4 * (n_plain + n_gpl) > len(buf):
        raise ValueError("the export table does not lie inside the bytes at hand")
    table = {}
    for k in range(n_plain + n_gpl):
        entry = ksymtab + ENTRY * k
        _value, name_off, ns_off = struct.unpack_from("<iii", buf, entry)
        name = cstring(buf, entry + 4 + name_off)
        namespace = cstring(buf, entry + 8 + ns_off) if ns_off else ""
        crc, = struct.unpack_from("<I", buf, crcs + 4 * k)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in table:
            raise ValueError(f"entry {k} of the export table does not name a new symbol ({name[:40]!r})")
        table[name] = (crc, k >= n_plain, namespace)
    return table


NAME = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*\0")
NAME_AREA = re.compile(rb"[A-Za-z0-9_\x00]{65536,}")


def names_a_symbol(buf, entry, lo, hi):
    pos = entry + 4 + struct.unpack_from("<i", buf, entry + 4)[0]
    return lo <= pos < hi and NAME.match(buf, pos) is not None


def find_exports(buf, origin, about):
    """Locate and read the export table in a piece of a kernel image without knowing where it is
    or how many entries it has (roughly `about`). `origin` is the image offset of buf[0].

    The symbol names are one long stretch of identifier characters. The two CRC tables end where
    it begins, the two symbol tables lie in front of them (16 bytes per export in all), and only
    the true number of entries makes every entry point at a name. Each of the two tables is sorted
    by name, which tells where the GPL-only one starts.
    Returns (image offset of the table, number of plain exports, number of GPL-only exports,
    {symbol: (crc, is_gpl, namespace)}); raises ValueError if there is no such table."""
    areas = sorted(NAME_AREA.finditer(buf), key=lambda m: m.start() - m.end())[:8]
    for area in areas:
        first = area.start() + (-(origin + area.start())) % 4
        for strings in range(first, min(first + 256, area.end()), 4):
            for total in range(max(2, about - 4096), about + 4097):
                ksymtab = strings - 16 * total
                if ksymtab < 0:
                    break
                if not (names_a_symbol(buf, ksymtab, strings, area.end())
                        and names_a_symbol(buf, ksymtab + ENTRY * (total - 1), strings, area.end())):
                    continue
                if not all(names_a_symbol(buf, ksymtab + ENTRY * k, strings, area.end()) for k in range(total)):
                    continue
                names = [cstring(buf, e + 4 + struct.unpack_from("<i", buf, e + 4)[0])
                         for e in range(ksymtab, ksymtab + ENTRY * total, ENTRY)]
                falls = [k for k in range(1, total) if names[k] < names[k - 1]]
                if len(falls) != 1:
                    raise ValueError(f"found {total} export entries at image offset {origin + ksymtab}, "
                                     "but they are not two lists sorted by name")
                n_plain = falls[0]
                return origin + ksymtab, n_plain, total - n_plain, walk_exports(buf, ksymtab, n_plain, total - n_plain)
    raise ValueError("no export table in the bytes at hand")


def embedded_config(buf):
    """{option: value} from the configuration stored in the kernel (CONFIG_IKCONFIG); None if there
    is none, ValueError if it is damaged."""
    start = buf.find(b"IKCFG_ST")
    end = buf.find(b"IKCFG_ED", start)
    if start < 0 or end < 0:
        return None
    try:
        return parse_config(gzip.decompress(buf[start + 8:end]).decode())
    except (OSError, EOFError, zlib.error, UnicodeDecodeError) as e:
        raise ValueError(f"cannot be unpacked: {e}")


def parse_config(text):
    cfg = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line)
        if m:
            cfg[m.group(1)] = m.group(2)
    return cfg


def banners(buf):
    """Every "Linux version ..." line in the bytes; the real one carries "#<build number>"."""
    return [m.group(0).decode() for m in re.finditer(rb"Linux version [ -~]+", buf)]


def release_of(banner):
    return banner.split()[2] if len(banner.split()) > 2 else ""


SIG_MAGIC = b"~Module signature appended~\n"


def module_signature(data):
    """The PKCS#7 signature appended to a module file (scripts/sign-file), or None if it has none."""
    if not data.endswith(SIG_MAGIC) or len(data) < len(SIG_MAGIC) + 12:
        return None
    end = len(data) - len(SIG_MAGIC) - 12          # struct module_signature: its last word is the length
    length = int.from_bytes(data[end + 8:end + 12], "big")
    return data[end - length:end] if 0 < length <= end else None


def der(buf, at):
    """(tag, start of the content, end) of the DER element at buf[at]."""
    tag, n, p = buf[at], buf[at + 1], at + 2
    if n & 0x80:
        k = n & 0x7F
        n, p = int.from_bytes(buf[p:p + k], "big"), p + k
    if p + n > len(buf):
        raise ValueError("a DER element runs past the end")
    return tag, p, p + n


def issuer_and_serial(cert):
    """What a signature names its signer by: the issuer and the serial number of the signer's
    certificate (X.509, DER), as the bytes they have inside a signature (issuer, then serial)."""
    _, p, _ = der(cert, 0)                 # Certificate
    _, p, _ = der(cert, p)                 # TBSCertificate
    tag, _, end = der(cert, p)
    if tag == 0xA0:                        # the version, if stated
        p = end
        tag, _, end = der(cert, p)
    if tag != 2:
        raise ValueError("no serial number where a certificate has one")
    serial = cert[p:end]
    _, _, p = der(cert, end)               # the signature algorithm
    tag, _, end = der(cert, p)
    if tag != 0x30:
        raise ValueError("no issuer where a certificate has one")
    return cert[p:end] + serial


def signed_by(data, cert):
    """Does the module file carry a signature that names this certificate as its signer?"""
    signature = module_signature(data)
    return signature is not None and issuer_and_serial(cert) in signature
