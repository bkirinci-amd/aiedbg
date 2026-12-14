#!/usr/bin/env python3
"""Read the live stream switch of a tile and diff it against the provenance map.

aiegdb's `show switch` / `scan switch` decode one tile over `aiedbg reg read`,
one subprocess per register -- 228 of them for a core tile.  The whole switch
register block is contiguous and fits inside aiedbg's 256-word `mem read`
limit, so on hardware this reads it in a single call per tile and decodes with
the same `aiediag` helpers.  For ``xsdb://`` targets that single read goes
through :mod:`aiedbg.transport.xsdb_py` (one persistent Vitis xsdb session)
instead of spawning ``aiedbg`` per tile.  On the simulator the per-register
IPC reader is already cheap and is used directly.

Both sides reduce to the record types `streamswitch_crossref` already defines,
so "what the hardware is programmed with" and "what the UI claims" are
comparable without a translation layer.

Packet routes are resolved the way the switch arbiters do: a slave slot drives
every master port on the tile whose arbiter matches and whose MSelEn has the
slot's msel line set.
"""

from aiedbg.debugui import aiediag
from aiedbg.debugui.streamswitch_crossref import Cct, Mst, Pkt

OK, MISMATCH, UNREACHABLE, EMPTY = 'verified', 'mismatch', 'unreachable', 'idle'


# ── one contiguous register block per tile ───────────────────────────────────

def block_span(tile_type):
    """(base_offset, nwords) covering masters, slaves and every slave slot."""
    base = aiediag.STRM_SW_BASE[tile_type]['master']
    n_slaves = len(aiediag.STRM_SW_SLAVE_PORTS[tile_type])
    last = aiediag.strm_slot_off(tile_type, n_slaves - 1,
                                 aiediag.STRM_SW_SLOTS_PER_SLAVE - 1)
    return base, (last + 4 - base) // 4


def reader_from_words(tile_type, words):
    """Turn one block read into the reader(off) signature read_switch wants."""
    base, _ = block_span(tile_type)

    def read(off):
        idx = (off - base) // 4
        return words[idx] if 0 <= idx < len(words) else None
    return read


def read_tile_switch(tile_type, phys_col, row, reg_read_fn=None,
                     mem_read_fn=None, target=None, device=None):
    """Decoded switch for one tile, or None if it could not be read.

    reg_read_fn(phys_col, row, off) -> int|None is the simulator path (one
    register at a time).  mem_read_fn(phys_col, row, addr, nwords) -> [int]
    bulk-reads the contiguous switch block — used by ``aiedbg mem read`` and
    by :mod:`aiedbg.transport.xsdb_py` (Vitis Python ``mrd``).  When neither
    callback is supplied, this falls back to a single ``aiedbg mem read``.
    """
    if reg_read_fn is not None:
        decoded = aiediag.read_switch(
            tile_type, lambda off: reg_read_fn(phys_col, row, off))
        if decoded.get("port_reads") and not decoded.get("port_reads_ok"):
            return None
        return decoded
    base, nwords = block_span(tile_type)
    if mem_read_fn is not None:
        words = mem_read_fn(phys_col, row, base, nwords)
    else:
        words = aiediag.run_aiedbg_mem_read(phys_col, row, base, nwords,
                                            target=target, device=device)
    if not words:
        return None
    return aiediag.read_switch(tile_type, reader_from_words(tile_type, words))


# ── decoded registers -> canonical records ───────────────────────────────────

def live_records(tile_type, col, row, decoded):
    """(cct, pkt, mst) sets for one tile, from its decoded registers."""
    slave_ports = aiediag.STRM_SW_SLAVE_PORTS[tile_type]
    cct, mst = set(), set()
    for m in decoded['masters']:
        if not m['enable']:
            continue
        if m['packet']:
            mst.add(Mst(col, row, m['type'], m['num'],
                        m['arbiter'], m['msel_en']))
            continue
        idx = m['slave_idx']
        if idx is None or not 0 <= idx < len(slave_ports):
            continue
        sdir, sidx = slave_ports[idx]
        cct.add(Cct(col, row, sdir, sidx, m['type'], m['num']))

    pkt = set()
    for s in decoded['slaves']:
        if not (s['enable'] and s['packet']):
            continue
        for slot in s['slots']:
            for m in mst:
                if m.arbiter == slot['arbiter'] and \
                        ((m.msel_en >> slot['msel']) & 1):
                    pkt.add(Pkt(col, row, s['type'], s['num'],
                                m.mdir, m.midx, slot['id'], slot['mask']))
    return cct, pkt, mst


def expected_records(comm_paths, col, row):
    """(cct, pkt, mst) the provenance map says this tile should hold.

    Mirrors what the tile panel renders: circuit connections verbatim, packet
    legs expanded per slave, and the forward master of each packet group.
    """
    cct, pkt, mst = set(), set(), set()
    for path in comm_paths:
        conns = [c for c in path.get('routing_connections', [])
                 if (c.get('tile') or {}).get('col') == col
                 and (c.get('tile') or {}).get('row') == row]
        shared = next((c['forward_master'] for c in conns
                       if c.get('kind') == 'packet_connect'
                       and (c.get('forward_master') or {}).get('dir')
                       not in (None, 'NONE')), None)
        for c in conns:
            if c.get('kind') == 'circuit_connect':
                s, m = c.get('slave') or {}, c.get('master') or {}
                cct.add(Cct(col, row, s.get('dir'), s.get('idx'),
                            m.get('dir'), m.get('idx')))
            elif c.get('kind') == 'packet_connect':
                fm = c.get('forward_master') or {}
                master = fm if fm.get('dir') not in (None, 'NONE') else shared
                if not master:
                    continue
                mst.add(Mst(col, row, master['dir'], master['idx'],
                            master.get('arbiter', 0), master.get('msel_en', 1)))
                for leg, default_mask in (('recv_slave', 0), ('local_dma', 0x1f)):
                    port = c.get(leg) or {}
                    if port.get('dir') in (None, 'NONE'):
                        continue
                    pkt.add(Pkt(col, row, port['dir'], port['idx'],
                                master['dir'], master['idx'],
                                port.get('pktid'),
                                port.get('mask', default_mask)))
    return cct, pkt, mst


# ── comparison ───────────────────────────────────────────────────────────────

def compare_tile(live, expected):
    """{state, missing, unexpected, matched} for one tile.

    `missing`  — the provenance map claims it, the hardware is not programmed
                 with it.  A flow that never moves data looks like this.
    `unexpected` — the hardware has it and no flow accounts for it.  Left over
                 from a previous run, or a routing bug the UI cannot see.
    """
    lc, lp, lm = live
    ec, ep, em = expected
    missing = sorted(ec - lc, key=repr) + sorted(ep - lp, key=repr) + \
        sorted(em - lm, key=repr)
    unexpected = sorted(lc - ec, key=repr) + sorted(lp - ep, key=repr) + \
        sorted(lm - em, key=repr)
    matched = len(ec & lc) + len(ep & lp) + len(em & lm)
    if missing or unexpected:
        state = MISMATCH
    elif matched:
        state = OK
    else:
        state = EMPTY
    return {'state': state, 'matched': matched,
            'missing': [_json(r) for r in missing],
            'unexpected': [_json(r) for r in unexpected]}


def _json(rec):
    """Record -> a flat dict the browser can render."""
    if isinstance(rec, Cct):
        return {'kind': 'CCT', 'slave': '%s:%s' % (rec.sdir, rec.sidx),
                'master': '%s:%s' % (rec.mdir, rec.midx)}
    if isinstance(rec, Pkt):
        slave = 'fwd' if rec.sdir is None else '%s:%s' % (rec.sdir, rec.sidx)
        return {'kind': 'PKT', 'slave': slave,
                'master': '%s:%s' % (rec.mdir, rec.midx),
                'pktid': rec.pktid, 'mask': rec.mask}
    return {'kind': 'MST', 'slave': None,
            'master': '%s:%s' % (rec.mdir, rec.midx),
            'arbiter': rec.arbiter, 'msel_en': rec.msel_en}


def scan_tile(tile_type, col, row, phys_col, comm_paths, reg_read_fn=None,
              target=None, device=None):
    """Read one tile's switch and diff it against the provenance map."""
    cell, _ = scan_tile_decoded(tile_type, col, row, phys_col, comm_paths,
                               reg_read_fn=reg_read_fn, target=target,
                               device=device)
    return cell


def scan_tile_decoded(tile_type, col, row, phys_col, comm_paths,
                      reg_read_fn=None, mem_read_fn=None,
                      target=None, device=None):
    """(cell, decoded) -- the diff plus the registers it was derived from.

    `switch_reconstruct` needs the decoded switch and the diff needs the same
    read; handing both back keeps a scan at one board round-trip per tile.
    """
    decoded = read_tile_switch(tile_type, phys_col, row,
                               reg_read_fn=reg_read_fn,
                               mem_read_fn=mem_read_fn,
                               target=target, device=device)
    if decoded is None:
        return ({'state': UNREACHABLE, 'phys_col': phys_col, 'matched': 0,
                 'missing': [], 'unexpected': []}, None)
    result = compare_tile(live_records(tile_type, col, row, decoded),
                          expected_records(comm_paths, col, row))
    result['phys_col'] = phys_col
    return result, decoded



def iter_grid_tiles(num_cols, num_rows):
    """Yield (col, row, tile_type) for every tile in the device rectangle."""
    from aiedbg.device.tiles import enumerate_tiles
    for t in enumerate_tiles(num_cols, num_rows):
        col, row = int(t["col"]), int(t["row"])
        kind = t["kind"]
        if kind == "shim":
            ttype = "shim"
        elif kind == "aie":
            ttype = "core"
        else:
            ttype = "memtile"
        yield col, row, ttype


def summarize_decoded(tile_type, decoded):
    """Per-tile hardware summary for CLI JSON and human-readable scan output."""
    if decoded is None:
        return {"state": UNREACHABLE, "enabled_masters": 0, "connections": []}
    slave_ports = aiediag.STRM_SW_SLAVE_PORTS[tile_type]
    connections = []
    enabled = 0
    for m in decoded["masters"]:
        if not m["enable"]:
            continue
        enabled += 1
        if m["packet"]:
            connections.append({
                "master": m["port"],
                "mode": "packet",
                "arbiter": m["arbiter"],
                "msel_en": m["msel_en"],
            })
        else:
            idx = m["slave_idx"]
            slave = "?"
            if idx is not None and 0 <= idx < len(slave_ports):
                stype, snum = slave_ports[idx]
                slave = aiediag.port_label(stype, snum)
            connections.append({
                "slave": slave,
                "master": m["port"],
                "mode": "circuit",
            })
    state = "programmed" if enabled else EMPTY
    return {"state": state, "enabled_masters": enabled, "connections": connections}


def scan_grid(mem_read_fn, num_cols, num_rows, *, device_type="pal",
              reg_read_fn=None, tiles=None):
    """Read stream-switch config on every tile (one bulk mem read per tile).

    Pass `reg_read_fn` instead when the transport has no bulk read of its own.
    Emulating one word-by-word costs the full 200-228-word block span per tile,
    where `read_switch` only ever touches 35-48 of those words -- so on the
    simulator, whose "bulk" read is a per-word IPC round trip, the sparse
    register path is ~5x fewer round trips.

    `tiles` (``enumerate_tiles``-style dicts) restricts the sweep to those
    tiles -- a ``replay://`` capture only holds the app's tiles.
    """
    tiles_out = []
    programmed = idle = unreachable = 0
    if tiles is not None:
        kinds = {"shim": "shim", "aie": "core"}
        grid = [(int(t["col"]), int(t["row"]), kinds.get(t["kind"], "memtile"))
                for t in tiles]
    else:
        grid = iter_grid_tiles(num_cols, num_rows)
    for col, row, ttype in grid:
        decoded = read_tile_switch(ttype, col, row, mem_read_fn=mem_read_fn,
                                   reg_read_fn=reg_read_fn)
        entry = summarize_decoded(ttype, decoded)
        entry.update({"col": col, "row": row, "type": ttype})
        tiles_out.append(entry)
        if entry["state"] == UNREACHABLE:
            unreachable += 1
        elif entry["state"] == EMPTY:
            idle += 1
        else:
            programmed += 1
    return {
        "command": "scan switch",
        "device": device_type,
        "tiles_total": len(tiles_out),
        "programmed": programmed,
        "idle": idle,
        "unreachable": unreachable,
        "tiles": tiles_out,
    }
