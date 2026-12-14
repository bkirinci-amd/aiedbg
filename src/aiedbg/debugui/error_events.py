"""Hang and error classification from sticky event status, core status and DMA status.

Adapted from MLDebugger's status-based hang classification: a core in error halt
means the kernel crashed; every running core lock-stalled means a data-movement
deadlock; cores left in reset or disabled never ran; latched error events (memory
out of range, control-packet framing, DMA, lock, arithmetic) point at the first
hardware-detected fault.  Event status registers are sticky, so a capture taken
after the hang still holds every event raised since the last clear.

Works on any register reader ``read(col, row, addr) -> int | None`` (a live board
or a replayed capture), AIE2PS register offsets, partition-relative columns.

    classify(read, tiles)   tiles = [(col, row, 'core'|'memtile'|'shim'), ...]
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

from aiedbg.decode import events as _events
from aiedbg.device.regdata import data_dir

# event status banks: (module for the event table, first register, number of words)
EVENT_BANKS = {
    'core': (('core', 0x34200, 4), ('coremem', 0x14200, 4)),
    'memtile': (('mem', 0x94200, 6),),
    'shim': (('shim', 0x34200, 8),),
}
CORE_STATUS = 0x38004
ERROR_HALT_EVENT = 0x38034

# AIE2PS core status bits (same positions as XAIE_CORE_STATUS_*_BIT)
_ENABLE, _RESET, _DEBUG_HALT, _ERROR_HALT, _DONE = 0, 1, 16, 19, 20
_LOCK_STALL = (6, 7, 8, 9)
_MEM_STALL = (2, 3, 4, 5)
_STREAM_STALL = (10, 12)
_CASCADE_STALL = (14, 15)

# Event names that mean a hardware-detected fault, grouped by what they imply.
ERROR_CLASSES = (
    ('memory access', ('DM_ADDRESS_OUT_OF_RANGE', 'PM_ADDRESS_OUT_OF_RANGE',
                       'DM_ACCESS_TO_UNAVAILABLE', 'LOCK_ACCESS_TO_UNAVAILABLE',
                       'PM_REG_ACCESS_FAILURE', 'AXI_MM_SLAVE_ERROR')),
    ('control packet', ('CONTROL_PKT_ERROR', 'TLAST_IN_WSS')),
    ('stream', ('STREAM_PKT_PARITY_ERROR', 'STREAM_PKT_ERROR', 'STREAM_SWITCH_PARITY_ERROR',
                'SS_OVERFLOW')),
    ('dma', ('DMA_S2MM_0_ERROR', 'DMA_S2MM_1_ERROR', 'DMA_MM2S_0_ERROR', 'DMA_MM2S_1_ERROR',
             'DMA_S2MM_ERROR', 'DMA_MM2S_ERROR')),
    ('lock', ('LOCK_ERROR',)),
    ('arithmetic', ('FP_OVERFLOW', 'FP_UNDERFLOW', 'FP_INVALID', 'FP_DIV_BY_ZERO',
                    'SRS_OVERFLOW', 'UPS_OVERFLOW')),
    ('instruction', ('INSTR_DECOMPRSN_ERROR', 'INSTR_ERROR')),
    ('memory ecc/parity', ('ECC_ERROR_2BIT', 'PARITY_ERROR')),
)


def _error_class(name):
    for cls, keys in ERROR_CLASSES:
        if any(k in name for k in keys):
            return cls
    return None


@lru_cache(maxsize=None)
def _dma_error_fields():
    """{tile type: {status register offset: [(field, lo, hi)]}} for Error_* fields."""
    out = {'core': {}, 'memtile': {}, 'shim': {}}
    files = {'core': 'aie2pstiledmastatus.json', 'memtile': 'aie2pstiledmastatus.json',
             'shim': 'aie2psshimdmastatus.json'}
    d = data_dir('aie2ps', require=False)
    for ttype, fn in files.items():
        p = os.path.join(str(d), fn)
        if not os.path.exists(p):
            continue
        regs = []

        def walk(o):
            if isinstance(o, dict):
                if 'register_name' in o and 'fields' in o:
                    regs.append(o)
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.load(open(p)))
        for r in regs:
            if 'status' not in r['register_name'].lower():
                continue
            flds = []
            for f in r['fields']:
                if f['field_name'].lower().startswith('error'):
                    b = [int(x) for x in str(f['bits']).split(':')]
                    flds.append((f['field_name'], min(b), max(b)))
            if flds:
                out[ttype][int(r['register_address'], 16) & 0xFFFFF] = flds
    return out


def tile_events(read, col, row, ttype):
    """Active events on one tile: [(module, event id, name)]."""
    out = []
    for module, base, n in EVENT_BANKS.get(ttype, ()):
        table = dict(_events.load_events(module))
        for i in range(n):
            v = read(col, row, base + 4 * i)
            if not v:
                continue
            for bit in range(32):
                if v >> bit & 1:
                    eid = 32 * i + bit
                    out.append((module, eid, table.get(eid, 'EVENT_%d' % eid)))
    return out


def core_state(v):
    if v is None:
        return 'unread'
    if v >> _ERROR_HALT & 1:
        return 'error_halt'
    if v >> _DONE & 1:
        return 'done'
    if v >> _DEBUG_HALT & 1:
        return 'debug_halt'
    if v >> _RESET & 1:
        return 'reset'
    if not v >> _ENABLE & 1:
        return 'disabled'
    for bits, name in ((_LOCK_STALL, 'lock_stall'), (_STREAM_STALL, 'stream_stall'),
                       (_MEM_STALL, 'memory_stall'), (_CASCADE_STALL, 'cascade_stall')):
        if any(v >> b & 1 for b in bits):
            return name
    return 'running'


def _classify_cores(cores):
    """MLDebugger-style hang class from the per-core states."""
    by = {}
    for (c, r), s in cores.items():
        by.setdefault(s, []).append((c, r))
    n = len(cores)
    out = []
    if by.get('error_halt'):
        out.append(('kernel crash', 'cores in error halt: %s' % by['error_halt']))
    if by.get('reset') or by.get('disabled'):
        idle = sorted(by.get('reset', []) + by.get('disabled', []))
        out.append(('cores not running', '%d of %d cores in reset or disabled: %s' % (len(idle), n, idle)))
    if by.get('debug_halt'):
        out.append(('debug halt', 'cores halted by a debug event: %s' % by['debug_halt']))
    live = [k for k, s in cores.items() if s not in ('done', 'reset', 'disabled', 'unread')]
    stalled = by.get('lock_stall', [])
    if live and len(stalled) == len(live):
        out.append(('deadlock', 'every running core (%d) is lock-stalled: a data-movement stall, '
                    'not a kernel fault' % len(stalled)))
    elif stalled:
        out.append(('partial stall', '%d cores lock-stalled, %d done, %d other: %s' % (
            len(stalled), len(by.get('done', [])), n - len(stalled) - len(by.get('done', [])),
            sorted(stalled))))
    if by.get('done') and len(by['done']) == n:
        out.append(('all cores done', 'every core finished its kernel'))
    return out


def classify(read, tiles, control=None):
    """Hang class, per-core states, latched error events and DMA error bits.

    ``control`` is the result of classify() on a correct build of the same
    workload.  Every capture latches some events of its own (the register dump
    reads addresses a tile does not back, raising DM_ACCESS_TO_UNAVAILABLE,
    DM_ADDRESS_OUT_OF_RANGE, AXI_MM_SLAVE_ERROR), so an event the control
    also shows on the same tile is dropped; without a control those events are
    only listed as unreliable.
    """
    cores, errors, dma = {}, [], []
    derr = _dma_error_fields()
    for col, row, ttype in tiles:
        if ttype == 'core':
            v = read(col, row, CORE_STATUS)
            cores[(col, row)] = core_state(v)
            if cores[(col, row)] == 'error_halt':
                h = read(col, row, ERROR_HALT_EVENT)
                if h is not None:
                    errors.append({'tile': [col, row], 'class': 'kernel crash',
                                   'event': 'ERROR_HALT_EVENT=%d' % (h & 0x7F)})
        for module, eid, name in tile_events(read, col, row, ttype):
            cls = _error_class(name)
            if cls:
                errors.append({'tile': [col, row], 'class': cls, 'module': module,
                               'event': name, 'id': eid})
        for off, flds in derr.get(ttype, {}).items():
            v = read(col, row, off)
            if not v:
                continue
            for name, lo, hi in flds:
                f = (v >> lo) & ((1 << (hi - lo + 1)) - 1)
                if f:
                    dma.append({'tile': [col, row], 'register': '0x%05X' % off, 'field': name})
    noise = []
    if control is not None:
        seen = {(tuple(e['tile']), e['event']) for e in control.get('error_events_all', [])}
        dseen = {(tuple(d['tile']), d['field']) for d in control.get('dma_errors_all', [])}
        kept = [e for e in errors if (tuple(e['tile']), e['event']) not in seen]
        dkept = [d for d in dma if (tuple(d['tile']), d['field']) not in dseen]
        noise = sorted({e['event'] for e in errors} - {e['event'] for e in kept})
    else:
        kept, dkept = errors, dma
    hang = _classify_cores(cores)
    summary = [h[0] + ': ' + h[1] for h in hang]
    for cls in sorted({e['class'] for e in kept}):
        tl = sorted({tuple(e['tile']) for e in kept if e['class'] == cls})
        ev = sorted({e['event'] for e in kept if e['class'] == cls})
        summary.append('%s error events on %d tile(s) %s: %s' % (cls, len(tl), tl[:8], ', '.join(ev)))
    if dkept:
        summary.append('DMA status error bits: ' + '; '.join(
            '(%d,%d) %s' % (d['tile'][0], d['tile'][1], d['field']) for d in dkept[:12]))
    if control is None:
        summary.append('no control capture: DM_ACCESS_TO_UNAVAILABLE, DM_ADDRESS_OUT_OF_RANGE and '
                       'AXI_MM_SLAVE_ERROR are also raised by the capture itself')
    elif not kept and not dkept:
        summary.append('no hardware error event beyond those a correct build also shows: the '
                       'fault is a configuration or schedule mismatch, not a hardware-detected error')
    if noise:
        summary.append('ignored (also latched on the correct build): ' + ', '.join(noise))
    return {'summary': summary, 'hang_class': [h[0] for h in hang],
            'core_states': {'%d,%d' % k: s for k, s in sorted(cores.items())},
            'error_events': kept, 'dma_errors': dkept,
            'error_events_all': errors, 'dma_errors_all': dma}
