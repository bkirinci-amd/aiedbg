#!/usr/bin/env python3
"""Contracts from the compiler's provenance, and the checks that use them.

Every DMA channel of a compiled app has a *contract*: its BD chain, the locks
each BD acquires and releases, its route, and how many blocks it carries per
launch.  A flow's contract is the number of bytes that cross it.  Three
checks compare contracts with each other or with the device:

  A  consistency  contract vs contract, no device: each end of a flow must
                  cover the flow (bytes per fire and fires per launch), BD
                  chains must close, locks must be symmetric.
  B  conformance  device registers vs contract: BD words, channel control,
                  and stream-switch connections, including connections the
                  provenance does not contain.
  P  progress     device state vs contracted bounds: lock values within the
                  ping-pong depth, task queues, channels that are running
                  although nothing should be.

On top of them, :func:`walk` localizes each stalled flow to its first stage
that cannot carry it, and :func:`wait_for_cycles` reports circular waits in
which every stage meets its contract.

Device state comes from a *snapshot* (:func:`capture_snapshot`): one JSON
document of raw register words, so a hang can be captured once on the board
and checked offline any number of times.
"""

import json
import os
import time

if not __package__:
    import _bootstrap  # noqa: F401

from aiedbg.debugui import aiediag, switch_scan
from aiedbg.debugui.kernel_fires import kernel_window_fires
from aiedbg.debugui.schedule_view import compute_flow_balance, parse_kernel

DFS = 'dfscheduleprovenancemap.json'
VIEW = 'schedule_view.json'
PINGPONG_DEPTH = 2


# ── bundle: everything the compiler wrote for one app ────────────────────────

def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_bundle(app_dir):
    """Provenance maps, schedule view and parsed kernel for one app dir."""
    dfs = _load(os.path.join(app_dir, DFS)) or {}
    view = _load(os.path.join(app_dir, VIEW))
    if view is None:
        from aiedbg.debugui.schedule_view import build_view
        view = build_view(app_dir)
    kpath = os.path.join(app_dir, 'kernel.cc')
    kernel = parse_kernel(kpath) if os.path.exists(kpath) else None
    return {
        'dir': app_dir,
        'dfs': dfs,
        'rprov': _load(os.path.join(app_dir, 'routingprovenancemap.json')) or {},
        'view': view or {},
        'kernel': kernel,
        'startcol': int(dfs.get('startcol') or 0),
        'aie': aiediag.debug_aie_version_from_gen(dfs.get('aie_gen', 'Gen5')),
    }


def tile_type(bundle, row):
    return aiediag.tile_type_for_row(row, bundle['aie'])


def _key(col, row, direction, ch):
    return (int(col), int(row), direction.upper(), int(ch))


def _loop_trips(lr):
    if not lr or '..' not in str(lr):
        return 1
    a, b = str(lr).split('..', 1)
    try:
        return max(1, int(b) - int(a))
    except ValueError:
        return 1


def channels(bundle):
    """{(col,row,DIR,ch): contract} for every DMA channel the app programs.

    A contract carries the BD chain, the per-fire byte count, and ``fires``:
    blocks per launch.  Host-started channels (shim, memtile) fire
    repeat_count times per start, once per trip of the enclosing host loop.
    Core-tile channels run a ping-pong chain for as long as the kernel hands
    them blocks, so their fires come from the kernel's window acquisitions.
    """
    if '_channels' in bundle:
        return bundle['_channels']
    wins = kernel_window_fires(bundle.get('kernel'))
    out = {}
    for t in bundle['dfs'].get('tiles', []):
        ttype = tile_type(bundle, t['row'])
        for ch in t.get('dma_channels', []):
            k = _key(t['col'], t['row'], ch['direction'], ch['channel'])
            chain = ch.get('bd_chain', [])
            starts = ch.get('start_io', [])
            host_fires = sum((s.get('repeat_count') or 1) *
                             (_loop_trips(s.get('loop_range'))
                              if s.get('inside_scf_for') else 1)
                             for s in starts) or None
            c = {
                'loc': [t['col'], t['row']], 'type': ttype,
                'dir': ch['direction'].upper(), 'ch': ch['channel'],
                'flow': ch.get('flow_index'), 'chain': chain,
                'starts': starts, 'ooo': bool(ch.get('enable_out_of_order')),
                'bytes_per_fire': chain[0].get('len', 0) if chain else 0,
                'fires': host_fires, 'fires_from': 'host start',
                'window': None,
            }
            if ttype == 'core':
                w = _window_for(chain, wins)
                c['window'] = w and w[0]
                c['fires'] = w[1]['fires'] if w else None
                c['fires_from'] = 'kernel window %s' % (w[1]['param'] if w else '?')
            out[k] = c
    bundle['_channels'] = out
    return out


def _window_for(chain, wins):
    """Kernel window whose lock pair is the one this core channel's BDs use."""
    locks = set()
    for bd in chain:
        for l in (bd.get('acquire_lock') or []) + (bd.get('release_lock') or []):
            if l.get('id', -1) >= 0:
                locks.add(l['id'] % 16)
    for name, w in wins.items():
        pair = {w['acq_lock'] % 16, w['rel_lock'] % 16} if w.get('acq_lock') is not None else set()
        if pair and pair == locks:
            return name, w
    return None


def flows(bundle):
    """{flow_index: [channel keys]} grouped from the channel contracts."""
    out = {}
    for k, c in channels(bundle).items():
        if c['flow'] is not None:
            out.setdefault(c['flow'], []).append(k)
    return out


# ── check A: consistency ─────────────────────────────────────────────────────

def _finding(check, kind, msg, **kw):
    d = {'check': check, 'kind': kind, 'msg': msg}
    d.update(kw)
    return d


def _ch_name(c):
    return '(%d,%d) %s ch%d' % (c['loc'][0], c['loc'][1], c['dir'], c['ch'])


def check_a(bundle):
    """Findings for contracts that disagree with each other."""
    out = []
    chs = channels(bundle)
    fs = bundle['dfs'].get('flow_summary') or bundle['view'].get('flow_summary')
    for f in compute_flow_balance(fs):
        if f['balanced'] is False:
            out.append(_finding(
                'A', 'per-fire', 'flow %s (%s): producers send %sB per fire, '
                'consumers take %sB' % (f['flow_index'], f['pattern'],
                                        f['supply_per_round'], f['demand_per_round']),
                flow=f['flow_index']))
    for fi, keys in sorted(flows(bundle).items()):
        out.extend(_check_flow_fires(fi, [chs[k] for k in keys]))
    out.extend(_check_chains(chs))
    out.extend(_check_locks(chs))
    return out


def compiler_invariants(bundle):
    """The static invariant checks the compiler already ran, as findings.

    Reported separately from check A so the two can be compared: these are
    per-channel shape checks (ping-pong closure, lock symmetry) with no
    notion of a flow or of fire counts.
    """
    out = []
    for inv in bundle['dfs'].get('invariant_checks', []):
        r = str(inv.get('result', ''))
        if r.startswith('WARN') or r.startswith('FAIL'):
            out.append(_finding('compiler', inv.get('check', 'invariant'),
                                '%s %s: %s' % (inv.get('tile'), inv.get('channel'), r)))
    return out


def _total(c):
    return None if c['fires'] is None else c['fires'] * c['bytes_per_fire']


def _check_flow_fires(fi, parts):
    """Bytes per launch at each end of one flow must cover the flow.

    One producer feeding several consumers is either a multicast (every
    consumer sees every byte) or a scatter (the consumers split it); the
    flow is consistent if either holds.  Block sizes cannot tell the two
    apart, since a multicast fire may be consumed as several smaller
    windows, so both are tried.

    A mismatch is reported with both sides and where each count came from
    (a host start or a kernel window): the contracts show that the ends
    disagree, not which one is wrong.  Ends that disagree with the rest of
    their side are listed as the suspects.
    """
    prod = [c for c in parts if c['dir'] == 'MM2S']
    cons = [c for c in parts if c['dir'] == 'S2MM']
    if not prod or not cons or any(_total(c) is None for c in parts):
        return []
    ptot = sum(_total(p) for p in prod)
    tots = [_total(c) for c in cons]
    if len(prod) == 1 and (all(t == ptot for t in tots) or sum(tots) == ptot):
        return []
    if len(prod) > 1 and len(cons) == 1 and ptot == tots[0]:
        return []
    if len(prod) > 1 and len(cons) > 1:
        return []
    odd = [c for c in cons if _total(c) != ptot] if len(prod) == 1 else []
    suspects = odd if 0 < len(odd) < len(cons) else prod + cons
    return [_finding(
        'A', 'fires', 'flow %s: ends disagree: %s; %s' % (fi, _side(prod, 'send'), _side(cons, 'take')),
        flow=fi, loc=suspects[0]['loc'], channel=_ch_name(suspects[0]),
        suspects=[_ch_name(c) for c in suspects],
        ends=[{'channel': _ch_name(c), 'blocks': c['fires'], 'block_bytes': c['bytes_per_fire'],
               'bytes': _total(c), 'from': c['fires_from']} for c in parts])]


def _side(chs, verb):
    """'(0,0) MM2S ch0 sends 16 x 4096 B (host start)', grouped when equal."""
    groups = {}
    for c in chs:
        groups.setdefault((c['fires'], c['bytes_per_fire'], c['fires_from']), []).append(c)
    parts = []
    for (fires, blk, src), cs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        who = _ch_name(cs[0]) if len(cs) == 1 else '%d ends (%s, ...)' % (len(cs), _ch_name(cs[0]))
        parts.append('%s %s%s %d x %d B (%s)' % (who, verb, 's' if len(cs) == 1 else '',
                                                  fires, blk, src))
    return ', '.join(parts)


def _check_chains(chs):
    """BD chains must stay inside the channel, and kernel-driven ones close.

    A core channel is started once and then runs for as long as the kernel
    feeds it, so its chain must be a cycle; a host-started channel may end
    its chain (next_bd = -1) because every fire is a new start.
    """
    out = []
    for c in chs.values():
        ids = {bd['bd_id'] for bd in c['chain']}
        if c['type'] == 'core' and c['chain'] and not _closes(c['chain']):
            out.append(_finding(
                'A', 'chain', '%s: kernel-driven BD chain %s does not close'
                % (_ch_name(c), [bd['bd_id'] for bd in c['chain']]),
                loc=c['loc'], channel=_ch_name(c)))
        for bd in c['chain']:
            nxt = bd.get('next_bd', -1)
            if nxt is not None and nxt >= 0 and nxt not in ids:
                out.append(_finding(
                    'A', 'chain', '%s BD%d points to BD%d, outside its chain %s'
                    % (_ch_name(c), bd['bd_id'], nxt, sorted(ids)),
                    loc=c['loc'], channel=_ch_name(c)))
    return out


def _closes(chain):
    nxt = {bd['bd_id']: bd.get('next_bd', -1) for bd in chain}
    start = chain[0]['bd_id']
    cur, seen = start, set()
    while cur in nxt and cur not in seen:
        seen.add(cur)
        cur = nxt[cur]
    return cur == start and seen == set(nxt)


def _check_locks(chs):
    """Each kernel-driven channel acquires one lock and releases its pair.

    On a core tile a window is a lock pair: the DMA acquires the empty lock
    and releases the full one (S2MM), or the reverse (MM2S), and the kernel
    does the opposite.  Every BD of the chain must use the same pair, and
    the pair must belong to a kernel window.
    """
    out = []
    for c in chs.values():
        if c['type'] != 'core' or not c['chain']:
            continue
        pairs = {(tuple(l['id'] for l in bd.get('acquire_lock') or []),
                  tuple(l['id'] for l in bd.get('release_lock') or []))
                 for bd in c['chain']}
        if len(pairs) > 1:
            out.append(_finding('A', 'lock', '%s: BDs use different lock pairs %s'
                                % (_ch_name(c), sorted(pairs)),
                                loc=c['loc'], channel=_ch_name(c)))
        elif c['window'] is None:
            out.append(_finding('A', 'lock', '%s: lock pair %s matches no kernel window'
                                % (_ch_name(c), sorted(pairs)),
                                loc=c['loc'], channel=_ch_name(c)))
        for bd in c['chain']:
            acq = (bd.get('acquire_lock') or [{}])[0]
            if acq.get('id', -1) >= 0 and acq.get('val', -1) >= 0:
                out.append(_finding(
                    'A', 'lock', '%s BD%d acquires lock %d with %+d; the kernel releases it '
                    'by +1, so the DMA must acquire with -1' % (_ch_name(c), bd['bd_id'],
                                                                 acq['id'], acq['val']),
                    loc=c['loc'], channel=_ch_name(c)))
    return _dedup(out)


# ── device snapshot ──────────────────────────────────────────────────────────
#
# AIE2PS register layout (xaie2psgbl_params.h).  Each entry is one contiguous
# block, read with a single bulk read per tile.

LAYOUT = {
    'core': {
        'bd': (0x1D000, 8, 16),          # base, words per BD, number of BDs
        'dma_ctrl': (0x1DE00, 8),        # S2MM0 ctrl, queue, S2MM1 .., MM2S0 .., MM2S1 ..
        'dma_status': (0x1DF00, 8),      # S2MM0, S2MM1, .., MM2S0 @+0x10, MM2S1
        'locks': (0x1F000, 4, 16),       # base, words per lock, number of locks
        'core_status': 0x38004,
        'core_pc': 0x30F00,
    },
    'shim': {
        'bd': (0x9000, 12, 16),
        'dma_ctrl': (0x9300, 8),
        'dma_status': (0x9320, 4),       # S2MM0, S2MM1, MM2S0, MM2S1
        'locks': (0x0, 4, 16),
        'muxdemux': (0x2104, 2),         # Mux_Config, Demux_Config
    },
}
MUX_LSB = {1: 8, 3: 10, 5: 12, 7: 14}       # shim SOUTH port -> Mux_Config field
DEMUX_LSB = {1: 2, 2: 4, 3: 6, 5: 10}       # shim SOUTH port -> Demux_Config field
MUXDEMUX_DMA = 1                            # field value: connected to the shim DMA


def _status_index(ttype, direction, ch):
    if ttype == 'shim':
        return (0 if direction == 'S2MM' else 2) + ch
    return (0 if direction == 'S2MM' else 4) + ch


def _ctrl_index(direction, ch):
    """Word index of (ctrl, start queue) in the dma_ctrl block."""
    base = (0 if direction == 'S2MM' else 4) + 2 * ch
    return base, base + 1


def app_tiles(bundle):
    """(col, row, type) of every tile the app programs or routes through."""
    tiles = {(t['col'], t['row']) for t in bundle['dfs'].get('tiles', [])}
    for p in bundle['view'].get('comm_paths', []):
        for c in p.get('routing_connections', []):
            t = c.get('tile') or {}
            if 'col' in t and 'row' in t:
                tiles.add((t['col'], t['row']))
    return sorted((c, r, tile_type(bundle, r)) for c, r in tiles)


def capture_snapshot(bundle, mem_read, label=''):
    """Read every register the checks need, as raw words, into one dict.

    ``mem_read(phys_col, row, addr, nwords) -> [int] | None`` is any bulk
    reader (xsdb ``mrd``, the simulator socket, a recorded image).  The
    snapshot keeps raw words only; decoding happens in the checks, so a
    snapshot stays valid if a decoder is fixed later.
    """
    t0 = time.time()
    tiles, nreads, nwords = {}, 0, 0

    def rd(pc, row, addr, n):
        nonlocal nreads, nwords
        nreads += 1
        nwords += n
        return mem_read(pc, row, addr, n)

    for col, row, ttype in app_tiles(bundle):
        pc = col + bundle['startcol']
        lay = LAYOUT.get(ttype)
        entry = {'type': ttype}
        if lay:
            base, per, n = lay['bd']
            entry['bd'] = rd(pc, row, base, per * n)
            entry['dma_ctrl'] = rd(pc, row, *lay['dma_ctrl'])
            entry['dma_status'] = rd(pc, row, *lay['dma_status'])
            lbase, lper, ln = lay['locks']
            entry['locks'] = rd(pc, row, lbase, lper * ln)
            if 'muxdemux' in lay:
                entry['muxdemux'] = rd(pc, row, *lay['muxdemux'])
            if ttype == 'core':
                entry['core_status'] = (rd(pc, row, lay['core_status'], 1) or [None])[0]
                entry['core_pc'] = (rd(pc, row, lay['core_pc'], 1) or [None])[0]
        sbase, sn = switch_scan.block_span(ttype)
        entry['switch'] = rd(pc, row, sbase, sn)
        tiles['%d,%d' % (col, row)] = entry
    return {'label': label, 'startcol': bundle['startcol'], 'time': time.time(),
            'scan_seconds': round(time.time() - t0, 3), 'reads': nreads,
            'words': nwords, 'tiles': tiles}


def _field(v, lsb, mask):
    return (v & mask) >> lsb


def decode_bd(ttype, words):
    """Fields of one BD that a contract constrains."""
    if not words or any(w is None for w in words):
        return None
    if ttype == 'shim':
        w0, w2, w3, w4, w5, w6, w7 = (words[i] for i in (0, 2, 3, 4, 5, 6, 7))
        lockw = w7
        d = {'len': w0 * 4,
             'enable_packet': bool(_field(w2, 30, 0x40000000)),
             'packet_id': _field(w2, 19, 0x00F80000),
             'dim_strides': [(_field(w3, 0, 0xFFFFF) + 1) * 4,
                             (_field(w4, 0, 0xFFFFF) + 1) * 4,
                             (_field(w5, 0, 0xFFFFF) + 1) * 4],
             'dim_wraps': [_field(w3, 20, 0x3FF00000), _field(w4, 20, 0x3FF00000)],
             'iter_step_size': (_field(w6, 0, 0xFFFFF) + 1) * 4,
             'iter_wrap': _field(w6, 20, 0x03F00000) + 1}
    else:
        w0, w1, w5 = words[0], words[1], words[5]
        lockw = w5
        d = {'len': _field(w0, 0, 0x3FFF) * 4,
             'enable_packet': bool(_field(w1, 30, 0x40000000)),
             'packet_id': _field(w1, 19, 0x00F80000)}
    rel = _field(lockw, 18, 0x01FC0000)
    acq = _field(lockw, 5, 0x00000FE0)
    d.update({
        'next_bd': _field(lockw, 27, 0x78000000) if _field(lockw, 26, 0x04000000) else -1,
        'valid': bool(_field(lockw, 25, 0x02000000)),
        'acq_enable': bool(_field(lockw, 12, 0x1000)),
        'acq_id': _field(lockw, 0, 0xF),
        'acq_val': acq - 128 if acq & 0x40 else acq,
        'rel_id': _field(lockw, 13, 0x1E000),
        'rel_val': rel - 128 if rel & 0x40 else rel,
    })
    return d


def decode_status(ttype, word):
    """Channel status word -> stall class and queue state."""
    if word is None:
        return None
    s = {
        'state': ('idle', 'starting', 'running', 'stalled')[word & 0x3],
        'lock_acq': bool(word & (1 << 2)), 'lock_rel': bool(word & (1 << 3)),
        'stream': bool(word & (1 << 4)), 'tct': bool(word & (1 << 5)),
        'bd_invalid': bool(word & (1 << 11)), 'bd_unavail': bool(word & (1 << 10)),
        'running': bool(word & (1 << 19)),
        'queue': (word >> 20) & 0x7, 'queue_overflow': bool(word & (1 << 18)),
        'cur_bd': (word >> 24) & 0xF,
    }
    s['stall'] = ('sync' if s['lock_acq'] or s['lock_rel'] else
                  'stream' if s['stream'] else 'tct' if s['tct'] else None)
    return s


def _bd_words(ttype, entry, bd_id):
    per = LAYOUT[ttype]['bd'][1]
    words = entry.get('bd') or []
    stride = 12 if ttype == 'shim' else 8
    return words[bd_id * stride: bd_id * stride + per] if words else None


def _lock_value(entry, lock_id):
    words = entry.get('locks') or []
    i = lock_id * 4
    return (words[i] & 0x3F) if i < len(words) and words[i] is not None else None


# ── check B: conformance ─────────────────────────────────────────────────────

def check_b(bundle, snap):
    """Findings where the device differs from the contracts."""
    out = []
    for k, c in sorted(channels(bundle).items()):
        entry = snap['tiles'].get('%d,%d' % (c['loc'][0], c['loc'][1]))
        if not entry or c['type'] not in LAYOUT:
            continue
        out.extend(_check_bds(c, entry))
        out.extend(_check_ctrl(c, entry))
    out.extend(_check_switches(bundle, snap))
    out.extend(_check_shim_muxes(bundle, snap))
    return out


def merge_dump(snap, dump):
    """Fill snapshot blocks a full register dump also holds (older snapshots)."""
    for key, t in (dump or {}).items():
        e = snap['tiles'].get(key)
        if not e or e.get('type') != 'shim' or e.get('muxdemux'):
            continue
        regs = t.get('regs', {})
        if '0x02104' in regs and '0x02108' in regs:
            e['muxdemux'] = [regs['0x02104'], regs['0x02108']]
    return snap


def _check_shim_muxes(bundle, snap):
    """Shim stream mux/demux settings vs the routes' shim entries and exits.

    A route from DDR enters the array through a shim mux port switched to
    the DMA, and a route to DDR leaves through a demux port; the routing
    provenance names both.  A port the provenance needs that is not switched
    to the DMA cuts the route; one switched that no route needs carries
    traffic the compiler did not emit.
    """
    want = {}
    for g in bundle.get('rprov', {}).get('routing_groups', []):
        for c in g.get('connections', []):
            kind = c.get('kind')
            if kind not in ('shim_ext_to_aie', 'shim_aie_to_ext'):
                continue
            t, port = c.get('tile') or {}, (c.get('port') or {}).get('idx')
            want.setdefault((t.get('col'), t.get('row')), set()).add((kind, port))
    out = []
    for key, entry in sorted(snap['tiles'].items()):
        words = entry.get('muxdemux')
        if entry.get('type') != 'shim' or not words or None in words:
            continue
        col, row = (int(x) for x in key.split(','))
        need = want.get((col, row), set())
        for kind, table, word, what in (('shim_ext_to_aie', MUX_LSB, words[0], 'mux'),
                                         ('shim_aie_to_ext', DEMUX_LSB, words[1], 'demux')):
            for port, lsb in table.items():
                on = ((word >> lsb) & 0x3) == MUXDEMUX_DMA
                needed = (kind, port) in need
                if needed and not on:
                    out.append(_finding('B', 'route-missing',
                                        '(%d,%d) shim %s SOUTH %d not switched to the DMA; a route '
                                        'enters or leaves there' % (col, row, what, port),
                                        loc=[col, row], record={'kind': what, 'port': port}))
                elif on and not needed and want:
                    out.append(_finding('B', 'route-unexpected',
                                        '(%d,%d) shim %s SOUTH %d switched to the DMA; no route '
                                        'uses it' % (col, row, what, port),
                                        loc=[col, row], record={'kind': what, 'port': port}))
    return out


def _check_bds(c, entry):
    out = []
    host_written_per_fire = c['type'] == 'shim'
    for bd in c['chain']:
        hw = _flatten_dims(decode_bd(c['type'], _bd_words(c['type'], entry, bd['bd_id'])))
        if hw is None:
            continue
        acq = (bd.get('acquire_lock') or [{}])[0]
        rel = (bd.get('release_lock') or [{}])[0]
        want = {'len': bd.get('len'),
                'enable_packet': bool(bd.get('enable_packet'))}
        if bd.get('enable_packet'):
            want['packet_id'] = bd.get('packet_id')
        if c['type'] == 'shim':
            want.update(_shim_dims(bd))
        if c['type'] == 'core':
            want['next_bd'] = bd.get('next_bd', -1)
            if acq.get('id', -1) >= 0 and acq.get('val'):
                want.update({'acq_id': acq['id'] % 16, 'acq_val': acq['val']})
            if rel.get('id', -1) >= 0 and rel.get('val'):
                want.update({'rel_id': rel['id'] % 16, 'rel_val': rel['val']})
        if host_written_per_fire and not hw['valid'] and hw['len'] == 0:
            continue
        diff = {f: (v, hw.get(f)) for f, v in want.items() if hw.get(f) != v}
        if diff:
            out.append(_finding(
                'B', 'bd', '%s BD%d: %s' % (_ch_name(c), bd['bd_id'], ', '.join(
                    '%s compiled %s, device %s' % (f, a, b) for f, (a, b) in sorted(diff.items()))),
                loc=c['loc'], channel=_ch_name(c), bd=bd['bd_id'], fields=sorted(diff)))
    return out


def _shim_dims(bd):
    """Compiled shim BD addressing, in the units decode_bd reports.

    Strides are bytes; a wrap of 0 on the device means the dimension is
    unused, which the provenance writes as a missing entry.
    """
    out = {}
    strides, wraps = bd.get('dim_strides') or [], bd.get('dim_wraps') or []
    for i, st in enumerate(strides[:3]):
        if i < 2 and (i >= len(wraps) or not wraps[i]):
            continue
        out['dim_stride%d' % i] = st
    for i, w in enumerate(wraps[:2]):
        if w:
            out['dim_wrap%d' % i] = w
    if bd.get('iter_wrap', 0) > 1:
        out['iter_wrap'] = bd['iter_wrap']
        out['iter_step_size'] = bd.get('iter_step_size')
    return out


def _flatten_dims(hw):
    if hw and 'dim_strides' in hw:
        for i, v in enumerate(hw.pop('dim_strides')):
            hw['dim_stride%d' % i] = v
        for i, v in enumerate(hw.pop('dim_wraps')):
            hw['dim_wrap%d' % i] = v
    return hw


def _check_ctrl(c, entry):
    words = entry.get('dma_ctrl') or []
    ci, _ = _ctrl_index(c['dir'], c['ch'])
    if ci >= len(words) or words[ci] is None or c['dir'] != 'S2MM':
        return []
    ooo = bool(words[ci] & (1 << 3))
    if ooo != c['ooo']:
        return [_finding('B', 'ctrl', '%s: out-of-order compiled %s, device %s'
                         % (_ch_name(c), c['ooo'], ooo), loc=c['loc'],
                         channel=_ch_name(c))]
    return []


def _check_switches(bundle, snap):
    out = []
    paths = bundle['view'].get('comm_paths', [])
    for key, entry in sorted(snap['tiles'].items()):
        col, row = (int(x) for x in key.split(','))
        words = entry.get('switch')
        if not words:
            continue
        ttype = entry['type']
        decoded = aiediag.read_switch(ttype, switch_scan.reader_from_words(ttype, words))
        cell = switch_scan.compare_tile(switch_scan.live_records(ttype, col, row, decoded),
                                        switch_scan.expected_records(paths, col, row))
        for m in cell['missing']:
            out.append(_finding('B', 'route-missing', '(%d,%d) %s %s -> %s compiled, not on device'
                                % (col, row, m['kind'], m['slave'], m['master']),
                                loc=[col, row], record=m))
        for u in cell['unexpected']:
            out.append(_finding('B', 'route-unexpected',
                                '(%d,%d) %s %s -> %s on device, absent from the provenance'
                                % (col, row, u['kind'], u['slave'], u['master']),
                                loc=[col, row], record=u))
    return out


# ── progress: device state vs contracted bounds ──────────────────────────────

def channel_state(c, snap):
    entry = snap['tiles'].get('%d,%d' % (c['loc'][0], c['loc'][1]))
    if not entry or c['type'] not in LAYOUT:
        return None
    words = entry.get('dma_status') or []
    i = _status_index(c['type'], c['dir'], c['ch'])
    return decode_status(c['type'], words[i] if i < len(words) else None)


def check_progress(bundle, snap):
    """Findings for state that no execution of the contracts can reach."""
    out = []
    for k, c in sorted(channels(bundle).items()):
        st = channel_state(c, snap)
        if st is None:
            continue
        if st['bd_invalid'] or st['bd_unavail']:
            out.append(_finding('P', 'bd-error', '%s: DMA raised %s on BD%d'
                                % (_ch_name(c), 'BD invalid' if st['bd_invalid'] else 'BD unavailable',
                                   st['cur_bd']), loc=c['loc'], channel=_ch_name(c)))
        ids = {bd['bd_id'] for bd in c['chain']}
        if c['type'] == 'core' and st['running'] and ids and st['cur_bd'] not in ids:
            out.append(_finding('P', 'foreign-bd', '%s: running BD%d, outside its chain %s'
                                % (_ch_name(c), st['cur_bd'], sorted(ids)),
                                loc=c['loc'], channel=_ch_name(c)))
        if st['queue_overflow']:
            out.append(_finding('P', 'queue', '%s: task queue overflowed' % _ch_name(c),
                                loc=c['loc'], channel=_ch_name(c)))
        if c['type'] == 'core':
            entry = snap['tiles']['%d,%d' % tuple(c['loc'])]
            for lid in _chain_locks(c):
                v = _lock_value(entry, lid)
                if v is not None and v > PINGPONG_DEPTH:
                    out.append(_finding('P', 'lock-bound',
                                        '(%d,%d) lock %d = %d, above the ping-pong depth %d '
                                        '(a release with no matching acquire)'
                                        % (c['loc'][0], c['loc'][1], lid, v, PINGPONG_DEPTH),
                                        loc=c['loc'], channel=_ch_name(c), lock=lid))
    return _dedup(out)


def _chain_locks(c):
    ids = set()
    for bd in c['chain']:
        for l in (bd.get('acquire_lock') or []) + (bd.get('release_lock') or []):
            if l.get('id', -1) >= 0:
                ids.add(l['id'] % 16)
    return sorted(ids)


def _dedup(findings):
    seen, out = set(), []
    for f in findings:
        if f['msg'] not in seen:
            seen.add(f['msg'])
            out.append(f)
    return out


# ── stall walk and wait-for graph ────────────────────────────────────────────
#
# Nodes are DMA channels ('C', col, row, DIR, ch) and kernels ('K', col, row).
# An edge X -> Y means "X cannot make progress until Y does", read from the
# registers and oriented by the provenance:
#   sender, stream back-pressure   -> the receivers of its flow (downstream)
#   receiver, stream starvation    -> the senders of its flow (upstream)
#   core channel, sync stall       -> the kernel on its tile
#   kernel, lock stall             -> the channels of the windows it waits on
# Back-pressure points downstream, starvation upstream, a sync stall at the
# local kernel; these are the role-level rules, the backend only maps its
# status bits onto the classes.

def _node(c):
    return ('C', c['loc'][0], c['loc'][1], c['dir'], c['ch'])


def _name(n):
    if n[0] == 'K':
        return 'kernel (%d,%d)' % (n[1], n[2])
    if n[0] == 'T':
        return 'route of flow %s' % n[1]
    return '(%d,%d) %s ch%d' % n[1:]


def observe(bundle, snap):
    """Decoded per-node state: stall class for channels, waits for kernels."""
    chs = channels(bundle)
    obs = {}
    for k, c in chs.items():
        st = channel_state(c, snap)
        if st is not None:
            obs[_node(c)] = st
    for key, entry in snap['tiles'].items():
        if entry.get('type') != 'core' or entry.get('core_status') is None:
            continue
        col, row = (int(x) for x in key.split(','))
        cs = aiediag.decode_core_status(entry['core_status'])
        obs[('K', col, row)] = {
            'enabled': cs['enable'], 'done': cs['done'],
            'lock_stall': any(s.startswith('LOCK_STALL') for s in cs['stalls']),
            'stalls': cs['stalls'], 'pc': entry.get('core_pc'),
        }
    return obs


def wait_edges(bundle, snap, obs=None):
    """{node: [nodes it waits for]} from the observed stalls."""
    chs = channels(bundle)
    obs = obs if obs is not None else observe(bundle, snap)
    fl = flows(bundle)
    edges = {}
    for k, c in chs.items():
        n, st = _node(c), obs.get(_node(c))
        if not st or not st['running'] and st['state'] != 'stalled':
            continue
        peers = [chs[p] for p in fl.get(c['flow'], []) if chs[p]['dir'] != c['dir']]
        if st['stall'] == 'stream' and c['dir'] == 'MM2S':
            # A multicast sender waits for its slowest receiver; receivers
            # that are themselves starved are waiting on this sender.  If
            # every receiver starves while the sender is back-pressured, the
            # data is stuck between them: the sender waits on the route.
            busy = [p for p in peers if not _starved(p, obs)]
            edges[n] = [_node(p) for p in busy] if busy else [('T', c['flow'])]
        elif st['stall'] == 'stream':
            edges[n] = [('T', c['flow']) if _route_blocked(p, chs, fl, obs) else _node(p)
                        for p in peers]
        elif st['stall'] == 'sync' and c['type'] == 'core':
            edges[n] = [('K', c['loc'][0], c['loc'][1])]
    for key, entry in snap['tiles'].items():
        kn = ('K',) + tuple(int(x) for x in key.split(','))
        ko = obs.get(kn)
        if not ko or not ko['lock_stall']:
            continue
        edges[kn] = [_node(c) for c in _kernel_blockers(bundle, entry, kn)]
    return edges


def _starved(c, obs):
    st = obs.get(_node(c)) or {}
    return c['dir'] == 'S2MM' and st.get('stall') == 'stream'


def _route_blocked(sender, chs, fl, obs):
    """A back-pressured sender none of whose receivers is holding it up."""
    st = obs.get(_node(sender)) or {}
    if sender['dir'] != 'MM2S' or st.get('stall') != 'stream':
        return False
    rx = [chs[k] for k in fl.get(sender['flow'], []) if chs[k]['dir'] == 'S2MM']
    return bool(rx) and all(_starved(r, obs) for r in rx)


def _kernel_blockers(bundle, entry, kn):
    """Channels whose window the kernel on this tile is waiting to acquire.

    For an input window the kernel acquires the lock its S2MM releases; for
    an output window, the lock its MM2S releases.  A zero value on that lock
    means the kernel's acquire is the one blocked.
    """
    out = []
    for c in channels(bundle).values():
        if c['type'] != 'core' or tuple(c['loc']) != kn[1:] or not c['chain']:
            continue
        rel = (c['chain'][0].get('release_lock') or [{}])[0].get('id', -1)
        if rel >= 0 and _lock_value(entry, rel % 16) == 0:
            out.append(c)
    return out


def _stage_findings(findings):
    """Index findings by the channel or tile they implicate.

    A flow-level finding (the ends of a flow disagree) is indexed under every
    end it lists, marked so the walk can tell it from a finding about one
    stage.
    """
    idx = {}
    for f in findings:
        ends = f.get('suspects') if f.get('kind') == 'fires' else None
        for ch in ends or ([f['channel']] if f.get('channel') else []):
            idx.setdefault(ch, []).append(f)
        if not ends and not f.get('channel') and f.get('loc') is not None:
            idx.setdefault('tile %d,%d' % tuple(f['loc']), []).append(f)
    return idx


def walk(bundle, snap, findings):
    """Localize every stalled flow to its first stage that cannot carry it.

    Starting from each stalled channel, follow wait edges.  A node stops the
    walk when a check implicates it (its contract does not cover the flow,
    its registers differ from its contract, or its state is unreachable), or
    when it waits for nothing (an idle end).  Revisiting a node on the
    current path is a circular wait.
    """
    obs = observe(bundle, snap)
    edges = wait_edges(bundle, snap, obs)
    idx = _stage_findings(findings)
    chs = channels(bundle)
    by_node = {_node(c): c for c in chs.values()}
    culprits, cycles = {}, []

    route_tiles = {}

    def implicated(n):
        if n[0] == 'T':
            if n[1] not in route_tiles:
                route_tiles[n[1]] = flow_route_tiles(bundle, n[1])
            return [f for f in findings if f['kind'].startswith('route-')
                    and tuple(f.get('loc') or ()) in route_tiles[n[1]]]
        if n[0] == 'K':
            return idx.get('tile %d,%d' % n[1:], [])
        c = by_node.get(n)
        fs = list(idx.get(_ch_name(c), [])) if c else []
        return fs + [f for f in idx.get('tile %d,%d' % n[1:3], [])
                     if f['check'] == 'B' and not f['kind'].startswith('route-')]

    def visit(n, path):
        if n in path:
            cycles.append(path[path.index(n):] + [n])
            return
        fs = implicated(n)
        if edges.get(n) and fs and all(f.get('kind') == 'fires' for f in fs):
            # A disagreement between the ends of a flow blames the end that
            # stopped carrying it, not a stalled end still waiting on the other.
            fs = []
        if not fs and n[0] == 'K' and (obs.get(n) or {}).get('done') and path:
            culprits.setdefault(n, {'node': _name(n), 'findings': [],
                                    'state': {'state': 'kernel finished'}, 'paths': []})
            culprits[n]['paths'].append([_name(p) for p in path + [n]])
            return
        if fs:
            culprits.setdefault(n, {'node': _name(n), 'findings': fs, 'paths': []})
            culprits[n]['paths'].append([_name(p) for p in path + [n]])
            return
        nxt = edges.get(n, [])
        if not nxt and n[0] == 'T':
            culprits.setdefault(n, {'node': _name(n), 'findings': [],
                                    'state': {'state': 'sender back-pressured while its receivers starve'},
                                    'paths': []})
            culprits[n]['paths'].append([_name(p) for p in path + [n]])
            return
        if not nxt:
            if path:
                culprits.setdefault(n, {'node': _name(n), 'findings': [],
                                        'state': obs.get(n), 'paths': []})
                culprits[n]['paths'].append([_name(p) for p in path + [n]])
            return
        for m in nxt:
            visit(m, path + [n])

    starts = _walk_starts(by_node, obs, edges)
    for n in sorted(starts):
        visit(n, [])
    # Culprits a check implicates come first, then broken routes, then ends
    # that merely wait for nothing (often channels the blocked host never
    # restarted).
    rank = lambda c: (0 if c['findings'] else 1 if c['node'].startswith('route') else 2,
                      -len(c['paths']))
    return {'culprits': sorted(culprits.values(), key=rank),
            'cycles': _unique_cycles(cycles), 'stalled': [_name(n) for n in starts]}


def _walk_starts(by_node, obs, edges):
    """Stalled channels that still owe the launch some work.

    A finished launch leaves every core-tile channel waiting in its
    ping-pong chain, so a waiting core channel is a symptom only while its
    kernel has not finished.  A host-started channel is a symptom while it
    is still running or has tasks queued.
    """
    out = []
    for n in edges:
        if n[0] != 'C':
            continue
        st, c = obs.get(n) or {}, by_node.get(n)
        if not st.get('stall') or c is None:
            continue
        if c['type'] == 'core':
            k = obs.get(('K', n[1], n[2])) or {}
            if k.get('done'):
                continue
        elif not (st.get('running') or st.get('queue')):
            continue
        out.append(n)
    return out


def flow_route_tiles(bundle, fi):
    """Tiles a flow's route touches: its ends and every switch on its path."""
    chs = channels(bundle)
    ends = {tuple(chs[k]['loc']) for k in flows(bundle).get(fi, [])}
    tiles = set(ends)
    for p in bundle['view'].get('comm_paths', []):
        pe = set()
        for st in p.get('stages', []):
            for t in ([st['tile']] if 'tile' in st else []) + st.get('tiles', []):
                pe.add((t['col'], t['row']))
        if pe and pe <= ends:
            for c in p.get('routing_connections', []):
                t = c.get('tile') or {}
                if 'col' in t:
                    tiles.add((t['col'], t['row']))
    return tiles


def _unique_cycles(cycles):
    seen, out = set(), []
    for cyc in cycles:
        key = frozenset(cyc)
        if key not in seen:
            seen.add(key)
            out.append([_name(n) for n in cyc])
    return out


# ── report ───────────────────────────────────────────────────────────────────

def run_checks(bundle, snap=None):
    """Every check that the available inputs allow, as one report."""
    rep = {'app': bundle['dir'], 'A': check_a(bundle),
           'compiler': compiler_invariants(bundle)}
    if snap is not None:
        rep['B'] = check_b(bundle, snap)
        rep['P'] = check_progress(bundle, snap)
        rep['walk'] = walk(bundle, snap, rep['A'] + rep['B'] + rep['P'])
        rep['scan'] = {k: snap.get(k) for k in ('scan_seconds', 'reads', 'words')}
    return rep


def format_report(rep):
    lines = ['TileDbg contract check: %s' % rep['app']]
    for key, title in (('A', 'A  consistency (no device)'),
                       ('B', 'B  conformance (device vs contract)'),
                       ('P', 'P  progress (device vs bounds)')):
        if key not in rep:
            continue
        fs = rep[key]
        lines.append('%s: %s' % (title, 'pass' if not fs else '%d finding(s)' % len(fs)))
        lines.extend('    ' + f['msg'] for f in fs)
    if 'walk' in rep:
        w = rep['walk']
        lines.append('stall walk: %d stalled channel(s)' % len(w['stalled']))
        for c in w['culprits']:
            why = '; '.join(f['msg'] for f in c['findings']) or (
                'waits for nothing: state %s' % (c.get('state') or {}).get('state'))
            lines.append('    culprit %s <- %s' % (c['node'], why))
            lines.append('        via ' + ' -> '.join(c['paths'][0]))
        for cyc in w['cycles']:
            lines.append('    circular wait: ' + ' -> '.join(cyc))
    if rep.get('compiler'):
        lines.append('(compiler static invariants: %d warning(s))' % len(rep['compiler']))
    return '\n'.join(lines)


def _mem_reader(target):
    if target.startswith('xsdb://'):
        from aiedbg.transport.xsdb_py import XsdbPyClient
        cl = XsdbPyClient.from_target(target)

        def rd(c, r, a, n):
            try:
                return cl.read_mem(c, r, a, n)
            except Exception:
                return None
        return rd, cl.close
    if target.startswith('sim://'):
        from aiedbg.transport.sim import SimBackend
        b = SimBackend.from_target(target) if hasattr(SimBackend, 'from_target') else SimBackend(target[6:])
        return (lambda c, r, a, n: b.read_mem(c, r, a, n)), getattr(b, 'close', lambda: None)
    raise SystemExit('unsupported target %s' % target)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        prog='aiedbg-check',
        description='Check an app against its compiler contracts: A without a '
                    'device, B/P and the stall walk from a live target or a snapshot.')
    ap.add_argument('app', help='app dir holding the provenance maps (aout/worklocal)')
    ap.add_argument('-t', '--target', help='xsdb://HOST:PORT or sim://SOCKET to read now')
    ap.add_argument('--snapshot', help='read device state from this snapshot JSON')
    ap.add_argument('--save-snapshot', help='write the captured snapshot here')
    ap.add_argument('--json', help='write the full report as JSON here')
    a = ap.parse_args(argv)
    bundle = load_bundle(a.app)
    snap = None
    if a.snapshot:
        snap = _load(a.snapshot)
    elif a.target:
        reader, close = _mem_reader(a.target)
        try:
            snap = capture_snapshot(bundle, reader, label=a.target)
        finally:
            close()
        if a.save_snapshot:
            with open(a.save_snapshot, 'w') as f:
                json.dump(snap, f)
    rep = run_checks(bundle, snap)
    print(format_report(rep))
    if a.json:
        with open(a.json, 'w') as f:
            json.dump(rep, f, indent=1, default=str)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
