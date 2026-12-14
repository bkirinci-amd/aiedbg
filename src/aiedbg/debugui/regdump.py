#!/usr/bin/env python3
"""Dump every named register of a set of tiles, and replay the dump.

A dump is the device as far as register reads can see it: every register
the register database names for the tile's modules, read in contiguous runs.
It lets a hang captured once on a board be examined later through the same
read interface (``read_reg`` / ``read_mem``) as the live device, which is how
the agent study gives its baseline agent "raw device access" without holding
the board.  Memories (program and data) are dumped separately by ``memdump``;
``load_replay(..., mem_dir=)`` serves them through the same interface.
"""

import json

if not __package__:
    import _bootstrap  # noqa: F401

from aiedbg.device import load_json

# Per generation (aiediag debug strings: "2ps" = AIE2PS, "5" = AIE-ML):
# (register JSON dir, {tile type: (file, modules)}).  AIE2PS comes from the
# register reference HTML; AIE-ML is generated from aie-rt's params header by
# tools/gen_regdb_aiert.py (aie-rt places AIE2PS's core register-file block
# differently from the HTML, so check that block on a board before trusting it).
REGDB = {
    '2ps': ('aie2ps', {
        'core': ('aie2pstile.json', ('aie2ps_core_module', 'aie2ps_memory_module')),
        'shim': ('aie2psshim.json', ('aie2ps_noc_module', 'aie2ps_pl_module')),
        'memtile': ('aie2psmem.json', ('aie2ps_mem_tile_module',)),
    }),
    '5': ('aieml', {
        'core': ('aiemltile.json', ('aieml_core_module', 'aieml_memory_module')),
        'shim': ('aiemlshim.json', ('aieml_noc_module', 'aieml_pl_module')),
        'memtile': ('aiemlmem.json', ('aieml_mem_tile_module',)),
    }),
}
TILE_DB = REGDB['2ps'][1]
SKIP = {'datamemory', 'programmemory', 'program_memory', 'memory'}
MAX_RUN_WORDS = 256


def register_map(ttype, aie='2ps'):
    """{addr: name} of the named registers of one tile type."""
    reg_dir, db = REGDB[str(aie)]
    fn, mods = db[ttype]
    out = {}
    for m in load_json(reg_dir, fn)['modules']:
        if m.get('module_name') not in mods:
            continue
        for r in m['registers']:
            if r['register_name'].lower() in SKIP:
                continue
            out[int(r['register_address'], 16)] = r['register_name']
    return out


def runs(addrs, gap=0x40):
    """Group sorted addresses into (base, nwords) bulk reads."""
    out = []
    for a in sorted(addrs):
        if out and a - out[-1][1] <= gap and (a - out[-1][0]) // 4 < MAX_RUN_WORDS:
            out[-1][1] = a
        else:
            out.append([a, a])
    return [(a, (b - a) // 4 + 1) for a, b in out]


def dump_tiles(tiles, mem_read, startcol=0, aie='2ps'):
    """{'col,row': {'type', 'regs': {hex addr: value}}} for (col, row, type)."""
    out = {}
    db = REGDB[str(aie)][1]
    for col, row, ttype in tiles:
        if ttype not in db:
            continue
        names = register_map(ttype, aie)
        regs = {}
        for base, n in runs(names):
            words = mem_read(col + startcol, row, base, n)
            if not words:
                continue
            for i, w in enumerate(words):
                if w is not None and (base + 4 * i) in names:
                    regs['0x%05X' % (base + 4 * i)] = w
        out['%d,%d' % (col, row)] = {'type': ttype, 'regs': regs}
    return out


class Replay(object):
    """A read-only device backed by a dump (and optionally a snapshot).

    Addresses are tile-relative and tiles partition-relative, as in the
    dump.  With ``memory`` (a ``memdump.MemImage``), reads inside a dumped
    memory region are served from it.  Anything not captured reads None.
    """

    def __init__(self, dump, snapshot=None, memory=None):
        self.memory = memory
        self.tiles = {}
        for key, t in dump.items():
            self.tiles[key] = {int(a, 16): v for a, v in t['regs'].items()}
        if snapshot:
            self._merge_snapshot(snapshot)

    def _merge_snapshot(self, snap):
        from aiedbg.debugui.contracts import LAYOUT
        from aiedbg.debugui import switch_scan
        for key, e in snap.get('tiles', {}).items():
            regs = self.tiles.setdefault(key, {})
            lay = LAYOUT.get(e['type'], {})
            blocks = []
            if 'bd' in lay:
                blocks.append((lay['bd'][0], e.get('bd')))
                blocks.append((lay['dma_ctrl'][0], e.get('dma_ctrl')))
                blocks.append((lay['dma_status'][0], e.get('dma_status')))
                blocks.append((lay['locks'][0], e.get('locks')))
            blocks.append((switch_scan.block_span(e['type'])[0], e.get('switch')))
            for base, words in blocks:
                for i, w in enumerate(words or []):
                    if w is not None:
                        regs.setdefault(base + 4 * i, w)

    def read_reg(self, col, row, addr):
        v = self.tiles.get('%d,%d' % (col, row), {}).get(addr)
        if v is None and self.memory is not None:
            v = self.memory.read_reg(col, row, addr)
        return v

    def read_mem(self, col, row, addr, nwords):
        return [self.read_reg(col, row, addr + 4 * i) for i in range(nwords)]


def load_replay(dump_path, snapshot_path=None, mem_dir=None):
    with open(dump_path) as f:
        dump = json.load(f)
    snap = None
    if snapshot_path:
        with open(snapshot_path) as f:
            snap = json.load(f)
    memory = None
    if mem_dir:
        from aiedbg.debugui.memdump import MemImage
        memory = MemImage(mem_dir)
    return Replay(dump, snap, memory)
