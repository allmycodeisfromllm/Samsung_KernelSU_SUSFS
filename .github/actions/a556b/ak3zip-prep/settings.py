#!/usr/bin/env python3
"""Compare the settings of a finished kernel with those of a default build.

  settings.py check <ikconfig.txt> [<option>=<value> ...]
      lists every setting that differs. Exit 0: the chosen options explain them all, 1: they do not
  settings.py store <ikconfig.txt> "<run, date, source>"
      makes default-<Linux version>.config from the ikconfig.txt of a build with the default options

default-<Linux version>.config, beside this script, has the settings of a build with the default options of
a556b.yml: one list for each Linux version of our source. A kernel of a version without a list is compared
with the list of the next older one.
Other options change what EFFECTS says and nothing else. Any further difference came unasked, with a
new version of WildKernels' steps, of KernelSU-Next, NoMount or Baseband-guard, or of the source.
Run with python3 -I; standard library only.
"""
import fnmatch
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# What an option changes when it is not at its default. A name alone means that this setting is off, and
# * stands for the rest of any name in the list. Later words and lines overrule earlier ones. A line
# with two options is for both together, and linux=<version> is for kernels compared with that version's list.
EFFECTS = {
    'ksun=false': 'KSU* NOMOUNT',
    'susfs=false': 'KSU_*',
    'nomount=false': 'NOMOUNT',
    'bbg=false': 'BBG* LSM="landlock,lockdown,yama,loadpin,safesetid,integrity,selinux,smack,tomoyo,apparmor,bpf"',
    'droidspace=false': 'SYSVIPC* POSIX_MQUEUE* IPC_NS PID_NS USER_NS DEVTMPFS MACVLAN NETFILTER_XT_MATCH_RECENT'
                        ' NETFILTER_XT_TARGET_LOG NF_LOG_IPV6 NF_LOG_SYSLOG',
    'droidspace=false linux=6.1.177': 'POSIX_MQUEUE=y POSIX_MQUEUE_SYSCTL=y IPC_NS=y',  # on without Droidspaces too
    'macvlan=false': 'MACVLAN',
    'ntsync=false': 'NTSYNC',
    'bbrv3=false': 'TCP_CONG_ADVANCED TCP_CONG_BBR* DEFAULT_CUBIC NET_SCH_CAKE NET_SCH_PIE NET_SCH_FQ_PIE',
    'ipv6_nat=false': 'IP6_NF_TARGET_MASQUERADE IP_SET_MAX=256 IP_SET_BITMAP_* IP_SET_LIST_SET IP_SET_HASH_*'
                      ' IP_SET_HASH_IP=y IP_SET_HASH_NET=y',
    'droidspace=false ipv6_nat=false': 'IP_SET* NETFILTER_XT_SET NETFILTER_XT_MATCH_ADDRTYPE',
    'ttl=false': 'IP_NF_TARGET_TTL IP6_NF_TARGET_HL IP6_NF_MATCH_HL NETFILTER_XT_TARGET_HL',
    'bore=off-at-boot': 'SCHED_BORE=y',
    'bore=on-at-boot': 'SCHED_BORE=y SCHED_BORE_DEFAULT_ON=y',
    'usb_lockscreen=true': 'DISABLE_LOCKSCREEN_USB_RESTRICTION=y',
    'lto=thin': 'LTO_NONE LTO=y LTO_CLANG=y LTO_CLANG_THIN=y',
    'lto=full': 'LTO_NONE LTO=y LTO_CLANG=y LTO_CLANG_FULL=y',
}

# always built in their newest version, so new options of theirs are listed but are nothing to stop for
PROJECTS = re.compile('KSU|NOMOUNT|BBG')

# the compiler and other tools, not the kernel
TOOLS = re.compile('(CC|RUSTC|BINDGEN)_VERSION_TEXT|(GCC|CLANG|AS|LD|LLD|PAHOLE)_VERSION')

LINE = re.compile(r'CONFIG_(\w+)=(.*)|# CONFIG_(\w+) is not set')


def read(path):
    """The settings as {name: value}. One that is off has the value n or is missing."""
    settings = {}
    with open(path, encoding='utf-8') as f:
        for m in map(LINE.fullmatch, f.read().splitlines()):
            if m and not TOOLS.fullmatch(m[1] or m[3]):
                settings[m[1] or m[3]] = m[2] or 'n'
    if len(settings) < 1000:
        sys.exit(f'::error::{path} is not the configuration of a whole kernel, it has {len(settings)} settings')
    return settings


def linux(path):
    """The Linux version that an ikconfig.txt belongs to."""
    with open(path, encoding='utf-8') as f:
        m = re.search(r'^# Linux/arm64 ([\d.]+)\S* Kernel Configuration$', f.read(), re.M)
    return m[1] if m else sys.exit(f'::error::{path} does not say which Linux version it belongs to')


def nearest(version):
    """The version whose list a kernel of this version is compared with: its own, or the next older one."""
    def key(v):
        return [int(n) for n in v.split('.')]
    have = [m[1] for m in (re.fullmatch(r'default-([\d.]+)\.config', name) for name in os.listdir(HERE)) if m]
    return max((v for v in have if key(v) <= key(version)), key=key, default=min(have, key=key))


def store(path, note):
    settings = read(path)
    with open(os.path.join(HERE, f'default-{linux(path)}.config'), 'w', encoding='utf-8') as f:
        f.write(f'# The settings of a default build: {note}\n'
                '# Made by settings.py, without the lines about the compiler and other tools. IP6_NF_NAT is really on:\n'
                "# WildKernels' IPv6_NAT step makes every kernel say that it is off.\n")
        for name, value in sorted(settings.items()):
            f.write(f'# CONFIG_{name} is not set\n' if value == 'n' else f'CONFIG_{name}={value}\n')


def check(path, options):
    version = linux(path)
    listed = nearest(version)
    stored = os.path.join(HERE, f'default-{listed}.config')
    default, kernel = read(stored), read(path)
    expected, reason = dict(default), {}
    for when, effect in EFFECTS.items():
        if set(when.split()) <= {*options, f'linux={listed}'}:
            for word in effect.split():
                pattern, _, value = word.partition('=')
                for name in fnmatch.filter(default, pattern) or [pattern]:
                    expected[name], reason[name] = value or 'n', when

    wrong, new, chosen = [], [], []
    names = sorted(expected.keys() | kernel.keys())
    for name in names:
        was, should, now = (settings.get(name, 'n') for settings in (default, expected, kernel))
        if now == should:
            if now != was:
                chosen.append((name, was, now, f'`{reason[name]}`'))
        elif name not in default and PROJECTS.match(name):
            new.append((name, was, now, 'new option of KernelSU-Next, NoMount or Baseband-guard'))
        else:
            wrong.append((name, was, now, f'**should be {show(should)}**' + (f' with `{reason[name]}`' if name in reason else '')))

    with open(stored, encoding='utf-8') as f:
        note = f.readline().partition(': ')[2].strip()
    print('## Kernel settings:', f'{len(wrong)} not as expected' if wrong else 'as expected')
    print(f'\n{len(names)} settings compared with those of a default build of Linux {listed} ({note}).')
    if listed != version:
        print(f'There is no list for Linux {version} yet.')
    if wrong or new or chosen:
        print('\n| setting | default build | this kernel | |\n| --- | --- | --- | --- |')
        for name, was, now, why in wrong + new + chosen:
            print(f'| `CONFIG_{name}` | {show(was)} | {show(now)} | {why} |')
    if not wrong:
        return 0
    print("\nThose in bold fit neither a default build nor the options of this run. The phone keeps Samsung's modules, "
          'which were compiled for the old settings, so find out what has changed before you flash this kernel. '
          '"Kernel settings" in README.md has the details.')
    short = [f'{name}={now}' for name, _, now, _ in wrong[:20]] + ['...'] * (len(wrong) > 20)
    print('::error::kernel settings that are not as expected:', ', '.join(short), file=sys.stderr)
    return 1


def show(value):
    return 'off' if value == 'n' else '`' + value.replace('|', r'\|') + '`'


if __name__ == '__main__':
    command, args = sys.argv[1:2], sys.argv[2:]
    if command == ['check'] and args:
        sys.exit(check(args[0], args[1:]))
    if command == ['store'] and len(args) == 2:
        sys.exit(store(*args))
    sys.exit(__doc__)
