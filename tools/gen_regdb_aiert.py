#!/usr/bin/env python3
"""Generate a register-database JSON from aie-rt's ``xaie*gbl_params.h``.

aiedbg ships named registers only for AIE2PS (converted from the register
reference HTML). aie-rt's generated params header defines every register of
every generation as ``#define <PREFIX>_<MODULE>_<REG> 0x<addr>U``; bit fields
carry an ``_LSB``/``_WIDTH``/``_MASK``/``_DEFVAL`` suffix. This turns that
header into the same JSON layout as ``device/data/aie2ps/*.json``::

    gen_regdb_aiert.py <aie-rt>/driver/src/global/xaiemlgbl_params.h \\
        XAIEMLGBL aieml src/aiedbg/device/data/aieml

``--check <json-dir> <stem>`` compares against an existing database instead
(used to validate the conversion on AIE2PS, where both sources exist).
"""

import argparse
import json
import os
import re
import sys

FIELD = re.compile(r'_(LSB|WIDTH|MASK|DEFVAL)$')
# tile file -> aie-rt modules (lower-case, as module_name "<stem>_<module>")
TILES = {
    'tile': ('core_module', 'memory_module'),
    'shim': ('noc_module', 'pl_module', 'uc_module'),
    'mem': ('mem_tile_module',),
}
MODULES = sorted({m for ms in TILES.values() for m in ms}, key=len, reverse=True)


def parse(header, prefix):
    """{module: [(name, addr)]} for every register define in the header."""
    pat = re.compile(r'^#define\s+%s_([A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+)U?\s*$' % prefix)
    out = {}
    for line in open(header, errors='replace'):
        m = pat.match(line)
        if not m or FIELD.search(m.group(1)):
            continue
        full = m.group(1).lower()
        mod = next((x for x in MODULES if full.startswith(x + '_')), None)
        if mod is None:
            continue
        out.setdefault(mod, []).append((full[len(mod) + 1:], int(m.group(2), 16)))
    for regs in out.values():
        regs.sort(key=lambda r: r[1])
    return out


def build(mods, stem):
    files = {}
    for tile, wanted in TILES.items():
        modules = [{'module_name': '%s_%s' % (stem, m), 'register_count': len(mods[m]),
                    'registers': [{'register_name': n, 'register_address': '0x%08X' % a}
                                  for n, a in mods[m]]}
                   for m in wanted if m in mods]
        if modules:
            files['%s%s.json' % (stem, tile)] = {
                'file': 'generated from aie-rt params header',
                'total_registers': sum(m['register_count'] for m in modules),
                'modules': modules}
    return files


def check(files, json_dir, stem):
    bad = 0
    for fn, gen in files.items():
        path = os.path.join(json_dir, fn)
        if not os.path.isfile(path):
            print('%s: no reference file' % fn)
            continue
        ref = json.load(open(path))
        for m in ref['modules']:
            g = next((x for x in gen['modules'] if x['module_name'] == m['module_name']), None)
            refset = {(r['register_name'].lower(), int(r['register_address'], 16))
                      for r in m['registers']}
            genset = set() if g is None else {(r['register_name'], int(r['register_address'], 16))
                                              for r in g['registers']}
            ra = {a for _, a in refset}
            ga = {a for _, a in genset}
            print('%-28s ref %4d  gen %4d  same name+addr %4d  addr only in ref %3d  only in gen %3d'
                  % (m['module_name'], len(refset), len(genset), len(refset & genset),
                     len(ra - ga), len(ga - ra)))
            bad += len(ra - ga)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('header')
    ap.add_argument('prefix', help='define prefix, e.g. XAIEMLGBL')
    ap.add_argument('stem', help='output stem, e.g. aieml')
    ap.add_argument('out', nargs='?', help='output directory')
    ap.add_argument('--check', metavar='JSON_DIR', help='compare with an existing database')
    a = ap.parse_args(argv)
    files = build(parse(a.header, a.prefix), a.stem)
    if a.check:
        return 1 if check(files, a.check, a.stem) else 0
    os.makedirs(a.out, exist_ok=True)
    for fn, data in files.items():
        with open(os.path.join(a.out, fn), 'w') as f:
            json.dump(data, f, indent=1)
        print('%s: %d registers' % (fn, data['total_registers']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
