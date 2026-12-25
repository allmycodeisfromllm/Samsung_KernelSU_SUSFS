#!/usr/bin/env python3
"""Check that a finished kernel accepts the stock modules on the phone.

  modules.py check <Image>
      lists the modules the kernel would refuse, and why. Exit 0: none, 1: some
  modules.py store <folder> "firmware <name>"
      makes stock-modules.txt from the .ko files in the folder, which has to hold all of that firmware

A module carries a checksum of every symbol it uses from the kernel, made from all the types behind it. The
kernel refuses the module if it lacks one of the symbols or has another checksum for it, or if it exports a
symbol that the module exports as well. One changed structure can change thousands of checksums, those of all
modules among them, and no setting shows it.

stock-modules.txt, beside this script, has one line for each symbol: its checksum, its name and the modules
that use it, or - instead of a checksum if it is the module itself that exports it. Not checked here: symbol
namespaces, the kernel's version text (SMP, preempt ...), which only a setting changes, and the list of
protected exports (build/action.yml). Run with python3 -I; standard library only.
"""
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STOCK = os.path.join(HERE, 'stock-modules.txt')

STRING = re.compile(rb'\w*(?=\0)')


def exports(path):
    """The checksums of everything the kernel exports, as {symbol: checksum}, empty if they are not found. The
    Image has three tables without a gap: 12 bytes for each symbol, which say how far it is from there to the
    symbol, to its name and to its namespace (0 without one); 4 bytes for each checksum, in the same order;
    the names and namespaces."""
    with open(path, 'rb') as f:
        image = f.read()

    def target(field):
        return field + struct.unpack_from('<i', image, field)[0]

    def entry(at):
        """Where the name and the namespace of the symbol at this place are, None if there is no symbol"""
        where = target(at + 4), target(at + 8)
        if min(where) > at and all(STRING.match(image, w) for w in where) and image[where[0]]:
            return where

    # every kernel with checksums exports module_layout, so its name leads to the first table
    for found in re.finditer(rb'module_layout\0', image):
        for at in range(max(0, found.start() - (1 << 20)) & ~3, found.start() - 12, 4):
            if target(at + 4) != found.start() or not entry(at):
                continue
            first, end = at, at
            while entry(first - 12):
                first -= 12
            while entry(end):
                end += 12
            where = [entry(e) for e in range(first, end, 12)]
            if end + 4 * len(where) == min(w for pair in where for w in pair if w >= end):
                checksums = struct.unpack_from(f'<{len(where)}I', image, end)
                return {STRING.match(image, name)[0].decode(): f'{c:#010x}' for (name, _), c in zip(where, checksums)}
    return {}


def store(folder, firmware):
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.join(HERE, '..', 'usb-modules'))
    import ko_abi
    modules = ko_abi.load_dir(folder)
    if not modules:
        sys.exit(f'no .ko files in {folder}')
    lines = {symbol: ('-', [name]) for name, ko in modules.items() for symbol in ko.exports()}
    for name, ko in modules.items():
        for symbol, checksum in ko.imports().items():
            wanted, users = lines.setdefault(symbol, (checksum, []))
            if wanted == checksum:
                users.append(name)
            elif wanted != '-':
                sys.exit(f'{name} and {users[0]} want different checksums for {symbol}: they are not from one firmware')
    with open(STOCK, 'w', encoding='utf-8') as f:
        f.write(f'# What the {len(modules)} stock modules need from the kernel: {firmware}\n'
                '# Made by modules.py, which explains the lines. Names and checksums only.\n')
        for symbol, (checksum, users) in sorted(lines.items()):
            f.write(f'{checksum} {symbol} {" ".join(users)}\n')


def check(path):
    with open(STOCK, encoding='utf-8') as f:
        firmware = f.readline().partition(': ')[2].strip()
        lines = [line.split() for line in f if not line.startswith('#')]
    kernel = exports(path)
    stock = {module for _, _, *users in lines for module in users}
    wrong = [(symbol, users, checksum, kernel.get(symbol, '-')) for checksum, symbol, *users in lines
             if kernel.get(symbol, '-') != checksum]
    refused = {module for _, users, _, _ in wrong for module in users}

    print('## Stock modules:', f'{len(refused)} of {len(stock)} would be refused' if wrong else f'all {len(stock)} fit')
    print(f'\n{len(lines)} symbols that the modules of {firmware} use or export, compared with the {len(kernel)} '
          'that this kernel exports.')
    if not wrong:
        return 0
    print('\n| symbol | checksum in the modules | in this kernel | modules |\n| --- | --- | --- | --- |')
    for symbol, users, checksum, now in sorted(wrong, key=lambda w: (-len(w[1]), w[0]))[:30]:
        was = 'exported by the module itself' if checksum == '-' else checksum
        now = 'missing' if now == '-' else 'exported too' if checksum == '-' else now
        print(f'| `{symbol}` | {was} | {now} | {some(users, 5)} |')
    if len(wrong) > 30:
        print(f'\n{len(wrong) - 30} more symbols are wrong.')
    if refused != stock:
        print(f'\nRefused: {", ".join(sorted(refused))}. Modules that need one of these do not load either.')
    print('\n**Do not flash this kernel.** The phone keeps its stock modules and may not start without them. Find out '
          'which patch has changed the kernel. "Stock modules" in README.md has the details.')
    print(f"::error::this kernel would refuse {len(refused)} of the phone's {len(stock)} stock modules:",
          some(sorted(refused), 10), file=sys.stderr)
    return 1


def some(names, limit):
    return ', '.join(names[:limit]) + (f' and {len(names) - limit} more' if len(names) > limit else '')


if __name__ == '__main__':
    command, args = sys.argv[1:2], sys.argv[2:]
    if command == ['check'] and len(args) == 1:
        sys.exit(check(*args))
    if command == ['store'] and len(args) == 2:
        sys.exit(store(*args))
    sys.exit(__doc__)
