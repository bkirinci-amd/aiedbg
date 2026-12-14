#!/usr/bin/env python3
"""Dump tile memories (core data/program, memtile, shim uC) and replay them.

``regdump`` captures every named register and deliberately skips memories.
This module captures the memories: one bulk read per region, written as raw
little-endian bytes to ``<out>/<col>_<row>_<region>.bin`` plus an index
(``memdump.json``) with sizes, sha256, non-zero byte counts and timings.

Regions are tile-relative and come from aie-rt's per-generation tables
(``xaie2psgbl_reginit.c`` / ``xaiemlgbl_reginit.c``). Generations use the
debug strings of ``aiediag.debug_aie_version_from_gen``: ``"2ps"`` = AIE2PS
(VEK385), ``"5"`` = AIE-ML (VEK280).

Capture order matters: read registers before memories. Reading never-written
data memory can raise ECC events, which would then show up in a register dump
taken afterwards.

CLI (one board, no bundle needed)::

    memdump.py capture -t xsdb://truffle6:3121 --aie 5 --cols 0-3 \\
        --startcol 0 --out dumpdir [--stop-app] [--regions dm,pm,mt]
    memdump.py capture -t ... --bundle aout/worklocal --out dumpdir
"""

import argparse
import hashlib
import json
import os
import sys
import time

if not __package__:
    import _bootstrap  # noqa: F401

# (name, tile offset, bytes), per generation and tile type.
REGIONS = {
    '2ps': {
        'core': [('dm', 0x00000, 0x10000), ('pm', 0x20000, 0x4000)],
        'memtile': [('mt', 0x00000, 0x80000)],
        'shim': [('ucpm', 0x80000, 0x8000), ('ucpdm', 0x88000, 0x4000),
                 ('ucdm', 0xD0000, 0x8000)],
    },
    '5': {
        'core': [('dm', 0x00000, 0x10000), ('pm', 0x20000, 0x4000)],
        'memtile': [('mt', 0x00000, 0x80000)],
        'shim': [],
    },
}
# The shim uC is unused by aiehlc apps; dump it only when asked.
DEFAULT_REGIONS = ('dm', 'pm', 'mt')
INDEX = 'memdump.json'


def regions_for(aie, ttype, wanted=DEFAULT_REGIONS):
    return [r for r in REGIONS.get(str(aie), {}).get(ttype, []) if r[0] in wanted]


def _sha_and_nonzero(path):
    data = open(path, 'rb').read()
    return hashlib.sha256(data).hexdigest(), len(data) - data.count(0), len(data)


def dump_memories(tiles, read_bin, out_dir, aie, startcol=0,
                  wanted=DEFAULT_REGIONS):
    """Bulk-read every region of every ``(col, row, type)``; return the index.

    ``read_bin(phys_col, row, addr, nbytes, path) -> nbytes`` is any bulk
    reader (``XsdbPyClient.read_mem_bin``). Columns are partition-relative,
    as in ``regdump``; ``startcol`` makes them physical.
    """
    os.makedirs(out_dir, exist_ok=True)
    index = {'aie': str(aie), 'startcol': startcol, 'tiles': {}}
    t_all = time.time()
    total = 0
    for col, row, ttype in tiles:
        entry = {'type': ttype, 'regions': {}}
        for name, base, size in regions_for(aie, ttype, wanted):
            fn = '%d_%d_%s.bin' % (col, row, name)
            path = os.path.join(out_dir, fn)
            rec = {'file': fn, 'addr': '0x%05X' % base, 'bytes': size}
            t = time.time()
            try:
                n = read_bin(col + startcol, row, base, size, path)
                rec['sha256'], rec['nonzero'], got = _sha_and_nonzero(path)
                if got != size or n != size:
                    rec['error'] = 'short read: %d of %d bytes' % (got, size)
                total += got
            except Exception as exc:
                rec['error'] = repr(exc)
            rec['seconds'] = round(time.time() - t, 3)
            entry['regions'][name] = rec
        index['tiles']['%d,%d' % (col, row)] = entry
    index['bytes'] = total
    index['seconds'] = round(time.time() - t_all, 2)
    with open(os.path.join(out_dir, INDEX), 'w') as f:
        json.dump(index, f, indent=1)
    return index


class MemImage(object):
    """Read-only view of a memory dump, addressed like the live device."""

    def __init__(self, dump_dir):
        with open(os.path.join(dump_dir, INDEX)) as f:
            self.index = json.load(f)
        self.blocks = {}
        for key, t in self.index['tiles'].items():
            for rec in t['regions'].values():
                if 'error' in rec:
                    continue
                with open(os.path.join(dump_dir, rec['file']), 'rb') as f:
                    data = f.read()
                self.blocks.setdefault(key, []).append((int(rec['addr'], 16), data))

    def read_reg(self, col, row, addr):
        for base, data in self.blocks.get('%d,%d' % (col, row), ()):
            off = addr - base
            if 0 <= off <= len(data) - 4:
                return int.from_bytes(data[off:off + 4], 'little')
        return None


def symbolize_host(info, host_elf, addr2line=None):
    """Add ``frames`` (address, function, file:line) to a ``stop_app`` record.

    xsdb has no symbols for an ELF it did not download, so the PC and frame
    addresses are resolved here against the unstripped host ELF.
    """
    import re
    import shutil
    import subprocess
    tool = addr2line or next((t for t in ('aarch64-none-elf-addr2line',
                                          'aarch64-linux-gnu-addr2line', 'llvm-addr2line')
                              if shutil.which(t)), None)
    text = '%s\n%s' % (info.get('pc', ''), info.get('backtrace', ''))
    addrs = []
    for m in re.finditer(r'0x[0-9a-fA-F]+', text):
        if m.group(0) not in addrs:
            addrs.append(m.group(0))
    if not tool or not addrs or not os.path.isfile(host_elf):
        return info
    out = subprocess.run([tool, '-f', '-C', '-e', host_elf] + addrs,
                         capture_output=True, text=True).stdout.splitlines()
    info['frames'] = [{'addr': a, 'function': out[2 * i] if 2 * i < len(out) else '?',
                       'where': out[2 * i + 1] if 2 * i + 1 < len(out) else '?'}
                      for i, a in enumerate(addrs)]
    return info


def _parse_cols(spec):
    out = []
    for part in spec.split(','):
        a, _, b = part.partition('-')
        out.extend(range(int(a), int(b or a) + 1))
    return out


def _tiles_from_args(a):
    from aiedbg.debugui import aiediag
    if a.bundle:
        from aiedbg.debugui import contracts
        bundle = contracts.load_bundle(a.bundle)
        return contracts.app_tiles(bundle), bundle['aie'], bundle['startcol']
    aie = aiediag.debug_aie_version_from_gen(a.aie)
    rows = range(a.rows or 7)
    tiles = [(c, r, aiediag.tile_type_for_row(r, aie))
             for c in _parse_cols(a.cols) for r in rows]
    return tiles, aie, a.startcol


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('capture', help='halt (optional) and dump memories')
    c.add_argument('-t', '--target', required=True, help='xsdb://host:port')
    c.add_argument('--out', required=True)
    c.add_argument('--bundle', help='app dir (aout/worklocal): tiles, generation, startcol')
    c.add_argument('--aie', default='5', help='generation when no --bundle (5=AIE-ML, 2ps)')
    c.add_argument('--cols', default='0-3', help='partition-relative columns, e.g. 0-3')
    c.add_argument('--rows', type=int, default=0, help='number of rows (default: 7)')
    c.add_argument('--startcol', type=int, default=0)
    c.add_argument('--regions', default=','.join(DEFAULT_REGIONS))
    c.add_argument('--stop-app', action='store_true',
                   help='halt the application core first (records PC + backtrace)')
    c.add_argument('--host-elf', help='unstripped host ELF to name the halted frames')
    a = ap.parse_args(argv)

    from aiedbg.transport.xsdb_py import XsdbPyClient
    tiles, aie, startcol = _tiles_from_args(a)
    os.makedirs(a.out, exist_ok=True)
    cl = XsdbPyClient.from_target(a.target)
    try:
        if a.stop_app:
            info = cl.stop_app()
            if a.host_elf:
                symbolize_host(info, a.host_elf)
            with open(os.path.join(a.out, 'host_stop.json'), 'w') as f:
                json.dump(info, f, indent=1)
            print('stopped:', info.get('filter'), info.get('pc'), info.get('state'))
        idx = dump_memories(tiles, cl.read_mem_bin, a.out, aie, startcol,
                            tuple(a.regions.split(',')))
    finally:
        cl.close()
    errs = [(k, n, r['error']) for k, t in idx['tiles'].items()
            for n, r in t['regions'].items() if 'error' in r]
    print('%d bytes in %.1f s (%.0f KB/s), %d tiles, %d errors' % (
        idx['bytes'], idx['seconds'], idx['bytes'] / 1024.0 / max(idx['seconds'], 1e-3),
        len(idx['tiles']), len(errs)))
    for e in errs[:10]:
        print('  error', *e)
    return 1 if errs else 0


if __name__ == '__main__':
    sys.exit(main())
