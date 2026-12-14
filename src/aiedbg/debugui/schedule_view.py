#!/usr/bin/env python3
###############################################################################
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
###############################################################################
"""
schedule_view.py - Readable spatial schema + HTML viewer for the machine-generated
`host_canonicalized` function in <workdir>/host.cc.

It consumes:
  - <workdir>/dfscheduleprovenancemap.json  (high-level, already grouped by tile/data)
  - <workdir>/host.cc                        (low-level, final emitted C++)

and produces:
  - <workdir>/schedule_view.json             (readable schema: grid + per-tile hi/lo)
  - <workdir>/host_schedule.html             (self-contained interactive tile grid)

host.cc is never modified.

Usage:
    python3 -m aiedbg.debugui.schedule_view [workdir]
    (workdir defaults to aout/worklocal)
"""


# Runnable both as `python3 -m aiedbg.debugui.<mod>` and as a plain script
# path; see _bootstrap.py. No-op when imported as part of the package.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import glob
import json
import os
import re
import sys


# ----------------------------------------------------------------------------
# host.cc parsing -> attribute each line to a spatial owner: (col,row) or "__global__"
# ----------------------------------------------------------------------------

RE_TILELOC_DECL = re.compile(
    r'XAie_LocType\s+(v\d+)\s*=\s*XAie_TileLoc\(\s*(\d+)\s*,\s*(\d+)\s*\)')
RE_BD_CONFIG = re.compile(
    r'__Runtime_dma_bd_config\w*\(\s*v\d+\s*,\s*(v\d+)\s*,')
RE_CREATEIO = re.compile(
    r'__Runtime_dma_createio_\d+\(\s*(v\d+)\s*,')
RE_ENABLE_OOO = re.compile(
    r'__Runtime_dma_channel_enable_ooo\(\s*v\d+\s*,\s*(v\d+)\s*,')
RE_LOCKSET = re.compile(
    r'XAie_LockSetValue\(\s*\w+\s*,\s*XAie_TileLoc\(\s*(\d+)\s*,\s*(\d+)\s*\)')
RE_COMMENT_TILE = re.compile(
    r'tile[ =]\(\s*(\d+)\s*,\s*(\d+)\s*\)')
RE_LAUNCH = re.compile(
    r'(v\d+)\s*=\s*__Runtime_launch_kernel_group')

# for-loop context: header detection + provenance-comment boundary for preamble.
RE_FOR = re.compile(r'\bfor\s*\(')
RE_PROV_COMMENT = re.compile(
    r'/\*\s*(Allocated BD|DMA BD Config|Create IO|Enable out-of-order)')


def find_loops(lines, fstart, fend):
    """Flat/nested for-loops in [fstart,fend]. Returns list of dicts:
    {header, end, preamble} (0-based line indices). preamble = the loop's
    index/offset math: statement lines after the `for(` header up to the first
    provenance comment (/* Allocated BD | DMA BD Config | ... */)."""
    loops, stack, depth = [], [], 0
    for i in range(fstart, fend + 1):
        ln = lines[i]
        if RE_FOR.search(ln):
            stack.append([i, depth])          # body { opens on this line
        depth += ln.count('{') - ln.count('}')
        while stack and depth <= stack[-1][1]:
            hdr, _ = stack.pop()
            loops.append({'header': hdr, 'end': i})
    for lp in loops:                          # compute preamble (index math)
        pre = []
        for j in range(lp['header'] + 1, lp['end']):
            s = lines[j]
            if RE_PROV_COMMENT.search(s):
                break
            if _is_comment_or_blank(s):
                continue
            pre.append(j)
        lp['preamble'] = pre
    return loops


# Simple SSA constant assignments: `<type> vN = <literal>;` (RHS is a bare int).
RE_CONST_ASSIGN = re.compile(r'\b(v\d+)\s*=\s*(-?\d+)\s*;')
RE_VAR = re.compile(r'\bv\d+\b')
# LHS assignment to vN (`<type> vN = ...` or `vN = ...`). Negative lookahead on
# `=` excludes the `==` comparison operator; `<=`/`>=`/`!=` never match because
# the leading operator char sits between vN and `=`.
RE_VAR_DEF = re.compile(r'\b(v\d+)\s*=(?!=)')


def build_const_map(lines, fstart, fend):
    """Map SSA var -> literal string for `vN = <int>;` assignments (SSA: once)."""
    cmap = {}
    for i in range(fstart, fend + 1):
        m = RE_CONST_ASSIGN.search(lines[i])
        if m:
            cmap.setdefault(m.group(1), m.group(2))
    return cmap


def build_var_def_map(lines, fstart, fend):
    """Map SSA var -> 1-based line where it is first assigned/declared.

    Function parameters (the `vN` on the signature line at `fstart`) have no `=`
    assignment, so they are seeded first, all pointing at the signature line;
    this lets the full-block trace-back surface the whole function signature
    (every parameter) when a param like `v1`/`v2` is referenced. SSA guarantees a
    single def per var, so the first match wins (setdefault)."""
    var_def = {}
    for m in RE_VAR.finditer(lines[fstart]):        # function parameters
        var_def.setdefault(m.group(0), fstart + 1)
    for i in range(fstart, fend + 1):
        for m in RE_VAR_DEF.finditer(lines[i]):
            var_def.setdefault(m.group(1), i + 1)
    return var_def


def channel_full_block(host_lines, entries, cmap, var_def, var2loc):
    """Contiguous host.cc block for ONE channel, with arg-def trace-back.

    `entries` are the channel-scoped mapping records (already include the
    enclosing loop header/index/close context). We union those lines with the
    defining line of every SSA `vN` referenced on them, following the def chain
    TRANSITIVELY (a pulled-in def line like `v174 = buffer_arg(v44)` drags in
    v44's def too, and so on) so the whole argument provenance is visible. SSA
    (one def per var) guarantees the closure terminates. Returns the same shape
    as the tile full block (`ranges/line_start/line_end/code_lines`) plus a
    `params` list annotating each referenced var's resolved value.
    """
    base = {e['line'] for e in entries}          # 1-based, channel scoped

    def resolve(v):
        val = cmap.get(v)
        if val is None and v in var2loc:
            c, r = var2loc[v]
            val = 'TileLoc(%d,%d)' % (c, r)
        return val

    # Transitive closure over the def chain. Seed the worklist with every var
    # referenced on a base line, then for each var pull its def line into the
    # block and enqueue the vars referenced on THAT def line. `varset` collects
    # all vars seen (for param annotation); SSA bounds the loop to finite vars.
    union = set(base)
    varset = set()
    work = []
    for n in base:
        work.extend(m.group(0) for m in RE_VAR.finditer(host_lines[n - 1]))
    while work:
        v = work.pop()
        if v in varset:
            continue
        varset.add(v)
        dl = var_def.get(v)
        if dl is None or dl in union:
            continue
        union.add(dl)                            # pull arg-def line into block
        work.extend(m.group(0)                   # trace vars on the def line
                    for m in RE_VAR.finditer(host_lines[dl - 1]))

    ordered = sorted(union)
    ranges = contiguous_ranges(ordered)
    code_lines = [{'line': n, 'code': host_lines[n - 1]} for n in ordered]

    params = []
    for v in sorted(varset):
        val = resolve(v)
        dl = var_def.get(v)
        if val is None and dl is None:
            continue                             # nothing meaningful to annotate
        params.append({'var': v, 'value': val, 'def_line': dl})

    return {
        'ranges': ranges,
        'line_start': ranges[0][0] if ranges else None,
        'line_end': ranges[-1][1] if ranges else None,
        'code_lines': code_lines,
        'params': params,
    }


def loop_note(header_text, cmap):
    """`v7=0, v11=7168, v5=1` for every const-valued var referenced in the header.
    The induction var (assigned in the header) is not a const, so it's skipped."""
    seen, parts = [], []
    for m in RE_VAR.finditer(header_text):
        v = m.group(0)
        if v in cmap and v not in seen:
            seen.append(v)
            parts.append('%s=%s' % (v, cmap[v]))
    return ', '.join(parts)

# ----------------------------------------------------------------------------
# Rename-robust anchors for the filtered per-channel mapping.
#
# These key on the provenance COMMENTS emitted by passdfscheduletoapi.cpp (from
# IR attributes, independent of the C API name) plus the stable runtime RETURN
# TYPES (io / ioevent / XAie_DmaDesc, typedef'd in aie_runtime.h).  They do NOT
# depend on the __Runtime_* wrapper names, so renaming any wrapper changes nothing
# the mapper reads.  Join key everywhere is (col,row,direction,channel).
# ----------------------------------------------------------------------------

# /* Create IO: channel_id=C, bd_id=B, tile=(col,row), direction=DIR */
RE_C_IO = re.compile(
    r'/\*\s*Create IO:\s*channel_id=(\d+),\s*bd_id=(-?\d+),\s*'
    r'tile=\((\d+),\s*(\d+)\),\s*direction=(\w+)')
# /* DMA BD Config: bd_id=B, len=L, ..., acquire_lock_id=A, ..., release_lock_id=R, ... */
RE_C_BD = re.compile(
    r'/\*\s*DMA BD Config:\s*bd_id=(-?\d+),\s*len=(\d+).*?'
    r'acquire_lock_id=(-?\d+),\s*acquire_lock_val=(-?\d+),\s*'
    r'release_lock_id=(-?\d+),\s*release_lock_val=(-?\d+)')
# /* Enable out-of-order BD on tile(col,row) ch=C dir=DIR */
RE_C_OOO = re.compile(
    r'/\*\s*Enable out-of-order BD on tile\((\d+),\s*(\d+)\)\s*ch=(\d+)\s*dir=(\w+)')
# __Runtime_dma_bd_config(dev, tile, BUFVAR, BD_ID, ...) -> buffer var + bd_id
RE_C_BDCALL = re.compile(
    r'__Runtime_dma_bd_config\(\s*\w+\s*,\s*\w+\s*,\s*(\w+)\s*,\s*(-?\d+)')
# void* vN = __runtime_buffer_arg((void*)ADDR);  -> literal DMA-view address
RE_C_BUFARG = re.compile(r'__runtime_buffer_arg\(\s*\(void\s*\*\)\s*(\d+)\s*\)')

# Stable runtime return types -> capture the LHS SSA var of a call statement.
RE_RET_BD = re.compile(r'\bXAie_DmaDesc\s+(v\d+)\s*=')
RE_RET_IO = re.compile(r'\bio\s+(v\d+)\s*=')       # NOT 'ioevent' (no ws after 'io')
RE_RET_SIO = re.compile(r'\bioevent\s+(v\d+)\s*=')
# Per-channel wait on a startio event: __Runtime_wait(device, <event_var>). The
# event var is the LHS of the matching `ioevent vN = __Runtime_startio(...)`.
RE_WAIT_EVENT = re.compile(r'__Runtime_wait\w*\(\s*\w+\s*,\s*(v\d+)\s*\)')
# LockSetValue is an XAie_ driver call (stable, not a __Runtime_ wrapper).
RE_LOCK_FULL = re.compile(
    r'XAie_LockSetValue\(\s*\w+\s*,\s*XAie_TileLoc\((\d+),\s*(\d+)\)\s*,\s*XAie_LockInit\((-?\d+)')

GLOBAL_MARKERS = (
    'load_kernel_group',
    'launch_kernel_group',
    'AieRt_DebugSnapshot',
    '_dbg_',
)


def find_function_range(lines, fname='host_canonicalized'):
    """Return (start_idx, end_idx) 0-based inclusive line indices of the function body."""
    start = None
    for i, ln in enumerate(lines):
        if fname in ln and '(' in ln and ln.rstrip().endswith('{'):
            start = i
            break
    if start is None:
        raise RuntimeError('could not find function %s in host.cc' % fname)
    depth = 0
    for i in range(start, len(lines)):
        depth += lines[i].count('{') - lines[i].count('}')
        if depth == 0 and i > start:
            return start, i
    return start, len(lines) - 1


def attribute_lines(lines, fstart, fend):
    """Return owner[] (same length as lines) for the function body.

    owner[i] is a (col,row) tuple, the string '__global__', or None (outside fn).
    """
    n = len(lines)
    owner = [None] * n
    var2loc = {}
    launch_var = None

    # First pass: collect var->loc and explicit per-line anchors.
    for i in range(fstart, fend + 1):
        ln = lines[i]
        m = RE_TILELOC_DECL.search(ln)
        if m:
            var2loc[m.group(1)] = (int(m.group(2)), int(m.group(3)))
        m = RE_LAUNCH.search(ln)
        if m:
            launch_var = m.group(1)

    for i in range(fstart, fend + 1):
        ln = lines[i]

        # Global markers first (kernel group load/launch, debug snapshot arrays).
        if any(mk in ln for mk in GLOBAL_MARKERS):
            owner[i] = '__global__'
            continue
        # The single outer wait on the launch event.
        if launch_var and '__Runtime_wait' in ln and re.search(
                r'\b%s\b' % re.escape(launch_var), ln):
            owner[i] = '__global__'
            continue

        # Explicit tile-typed function arguments (highest fidelity).
        m = RE_BD_CONFIG.search(ln) or RE_CREATEIO.search(ln) or RE_ENABLE_OOO.search(ln)
        if m and m.group(1) in var2loc:
            owner[i] = var2loc[m.group(1)]
            continue
        m = RE_LOCKSET.search(ln)
        if m:
            owner[i] = (int(m.group(1)), int(m.group(2)))
            continue
        m = RE_TILELOC_DECL.search(ln)
        if m:
            owner[i] = var2loc[m.group(1)]
            continue
        # Comment mentioning a tile (fallback anchor).
        m = RE_COMMENT_TILE.search(ln)
        if m:
            owner[i] = (int(m.group(1)), int(m.group(2)))
            continue

    # Backward-fill: an unanchored helper line belongs to the nearest anchored
    # line *below* it (helpers precede the call they feed).
    current = None
    for i in range(fend, fstart - 1, -1):
        if owner[i] is not None:
            current = owner[i]
        else:
            owner[i] = current if current is not None else '__global__'

    return owner, var2loc, launch_var


def contiguous_ranges(line_nums):
    """Given sorted 1-based line numbers, return list of [start,end] inclusive ranges."""
    ranges = []
    for ln in line_nums:
        if ranges and ln == ranges[-1][1] + 1:
            ranges[-1][1] = ln
        else:
            ranges.append([ln, ln])
    return ranges


# ----------------------------------------------------------------------------
# Rename-robust, filtered line -> schedule mapping.
#
# For each schedule element (bd_config / createio / startio / enable_ooo / lock)
# we discover its directly-implementing host.cc line via provenance COMMENTS and
# stable return TYPES, never via the renameable __Runtime_* wrapper names.
# Result: channel_map[(col,row,dir,channel)] = [ {line,kind,bd_id,comment_line,code}, ... ]
# ----------------------------------------------------------------------------

def _is_comment_or_blank(s):
    t = s.strip()
    return (not t) or t.startswith('/*') or t.startswith('//')


def _next_type_line(lines, i, end, rx):
    """First index in [i,end] whose text matches a return-type regex (call stmt)."""
    for j in range(i, end + 1):
        if rx.search(lines[j]):
            return j
    return None


def _next_stmt_line(lines, i, end):
    """First index in [i,end] that is not a comment/blank (the actual statement)."""
    for j in range(i, end + 1):
        if not _is_comment_or_blank(lines[j]):
            return j
    return None


def map_relevant_lines(host_lines, fstart, fend, prov, loops=None):
    """Map each schedule element to only its directly-implementing host.cc line(s).

    Returns channel_map[(col,row,dir,channel)] -> list of entries
        {line, kind, bd_id, comment_line, code}
    where kind in {createio, bd_config, enable_ooo, startio, wait, lock} and `line` is
    a 1-based host.cc line number.
    """
    # Precompute, per channel key, the bd-id set and lock-id set for exact join.
    chan_bd = {}                 # key -> set(bd_id)
    tile_lock_keys = {}          # (col,row) -> {lock_id: set(key)}
    for t in prov.get('tiles', []):
        col, row = t['col'], t['row']
        for c in t.get('dma_channels', []):
            key = (col, row, c['direction'], c['channel'])
            bds = set()
            locks = set()
            for bd in c.get('bd_chain', []):
                bds.add(bd.get('bd_id'))
                for lk in (bd.get('acquire_lock', []) + bd.get('release_lock', [])):
                    lid = lk.get('id')
                    if lid is not None and lid >= 0:
                        locks.add(lid)
            chan_bd[key] = bds
            for lid in locks:
                tile_lock_keys.setdefault((col, row), {}).setdefault(lid, set()).add(key)

    channel_map = {}

    def emit(key, entry):
        channel_map.setdefault(key, []).append(entry)

    pending_bd = []      # [{comment_line, bd_id, code_line}] since last createio
    io_var2key = {}      # io SSA var -> channel key (for name-free startio linking)

    for i in range(fstart, fend + 1):
        ln = host_lines[i]

        m = RE_C_BD.search(ln)
        if m:
            bd_id = int(m.group(1))
            j = _next_type_line(host_lines, i + 1, fend, RE_RET_BD)
            pending_bd.append({
                'comment_line': i + 1,
                'bd_id': bd_id,
                'code_line': (j + 1) if j is not None else (i + 1),
            })
            continue

        m = RE_C_OOO.search(ln)
        if m:
            # The OOO comment carries the full channel key, so emit directly
            # (its call line is the next statement, the void enable_ooo call).
            col, row = int(m.group(1)), int(m.group(2))
            ch, dr = int(m.group(3)), m.group(4)
            key = (col, row, dr, ch)
            j = _next_stmt_line(host_lines, i + 1, fend)
            code_line = (j + 1) if j is not None else (i + 1)
            emit(key, {
                'line': code_line, 'kind': 'enable_ooo', 'bd_id': None,
                'comment_line': i + 1, 'code': host_lines[code_line - 1].strip(),
            })
            continue

        m = RE_C_IO.search(ln)
        if m:
            ch, bd_id = int(m.group(1)), int(m.group(2))
            col, row, dr = int(m.group(3)), int(m.group(4)), m.group(5)
            key = (col, row, dr, ch)
            # createio call = next stmt whose LHS type is `io` (skips OOO call).
            j = _next_type_line(host_lines, i + 1, fend, RE_RET_IO)
            code_line = (j + 1) if j is not None else (i + 1)
            if j is not None:
                vm = RE_RET_IO.search(host_lines[j])
                if vm:
                    io_var2key[vm.group(1)] = key
            emit(key, {
                'line': code_line, 'kind': 'createio', 'bd_id': bd_id,
                'comment_line': i + 1,
                'code': host_lines[code_line - 1].strip(),
            })
            # Flush every pending BD whose bd_id belongs to this channel.
            keep = []
            for pb in pending_bd:
                if pb['bd_id'] in chan_bd.get(key, set()):
                    emit(key, {
                        'line': pb['code_line'], 'kind': 'bd_config',
                        'bd_id': pb['bd_id'], 'comment_line': pb['comment_line'],
                        'code': host_lines[pb['code_line'] - 1].strip(),
                        'bd_comment': host_lines[pb['comment_line'] - 1].strip(),
                    })
                else:
                    keep.append(pb)
            pending_bd = keep
            continue

    # startio: any `ioevent v = ...` statement referencing a known io var.
    # Also record event_var -> key so the matching __Runtime_wait can be linked.
    event_var2key = {}   # ioevent SSA var -> channel key
    for i in range(fstart, fend + 1):
        ms = RE_RET_SIO.search(host_lines[i])
        if not ms:
            continue
        for var, key in io_var2key.items():
            if re.search(r'\b%s\b' % re.escape(var), host_lines[i]):
                emit(key, {
                    'line': i + 1, 'kind': 'startio', 'bd_id': None,
                    'comment_line': None, 'code': host_lines[i].strip(),
                })
                event_var2key[ms.group(1)] = key
                break

    # wait: __Runtime_wait(device, <event_var>) where event_var is a per-channel
    # startio result. The single outer wait on the launch event is not a startio
    # event (not in event_var2key), so it is correctly excluded here.
    for i in range(fstart, fend + 1):
        m = RE_WAIT_EVENT.search(host_lines[i])
        if not m:
            continue
        key = event_var2key.get(m.group(1))
        if key is None:
            continue
        emit(key, {
            'line': i + 1, 'kind': 'wait', 'bd_id': None,
            'comment_line': None, 'code': host_lines[i].strip(),
        })

    # locks: XAie_LockSetValue(...) -> channel on same tile whose lock set has id.
    for i in range(fstart, fend + 1):
        m = RE_LOCK_FULL.search(host_lines[i])
        if not m:
            continue
        col, row, lid = int(m.group(1)), int(m.group(2)), int(m.group(3))
        keys = tile_lock_keys.get((col, row), {}).get(lid, set())
        if not keys:
            continue
        if len(keys) == 1:
            chosen = next(iter(keys))
        else:
            # Disambiguate by nearest preceding createio line.
            chosen, best = None, -1
            for key in keys:
                for e in channel_map.get(key, []):
                    if e['kind'] == 'createio' and e['line'] <= i + 1 and e['line'] > best:
                        best, chosen = e['line'], key
            if chosen is None:
                chosen = sorted(keys)[0]
        emit(chosen, {
            'line': i + 1, 'kind': 'lock', 'bd_id': None,
            'comment_line': None, 'code': host_lines[i].strip(),
        })

    # Attach enclosing-loop context (for-header + index math + closing brace) to
    # every channel whose captured ops fall inside a loop body. Emits new kinds
    # loop / loopidx / loopend; the header + idx sort ahead of the ops (lowest
    # line numbers) and the closing brace sorts after them (highest line number).
    # The loop header also carries a `note` resolving its SSA const parameters
    # (e.g. v7=0, v11=7168, v5=1).
    cmap = build_const_map(host_lines, fstart, fend)
    for key, entries in list(channel_map.items()):
        lset = {e['line'] for e in entries}                 # 1-based
        for lp in (loops or []):
            body_lo, body_hi = lp['header'] + 2, lp['end'] + 1
            if any(body_lo <= ln <= body_hi for ln in lset):
                hdr_code = host_lines[lp['header']].strip()
                emit(key, {'line': lp['header'] + 1, 'kind': 'loop',
                           'bd_id': None, 'comment_line': None,
                           'code': hdr_code, 'note': loop_note(hdr_code, cmap)})
                for pj in lp['preamble']:
                    emit(key, {'line': pj + 1, 'kind': 'loopidx',
                               'bd_id': None, 'comment_line': None,
                               'code': host_lines[pj].strip()})
                emit(key, {'line': lp['end'] + 1, 'kind': 'loopend',
                           'bd_id': None, 'comment_line': None,
                           'code': host_lines[lp['end']].strip()})

    return channel_map


# ----------------------------------------------------------------------------
# high-level rollup from provenance JSON
# ----------------------------------------------------------------------------

def kernel_for_tile(prov, col, row):
    for grp in prov.get('load_kernel_group', []):
        for t in grp.get('tiles', []):
            if t.get('col') == col and t.get('row') == row:
                return grp.get('callee')
    return None


def tile_role(ttype, channels):
    dirs = {c.get('direction') for c in channels}
    if ttype == 'shim':
        if dirs == {'MM2S'}:
            return 'dma-in (host->array)'
        if dirs == {'S2MM'}:
            return 'dma-out (array->host)'
        return 'shim-io (in+out)'
    return 'compute'


def build_summary(channels):
    out = []
    for c in channels:
        d = c.get('direction')
        ch = c.get('channel')
        bd = c.get('bd_chain', [])
        length = bd[0].get('len') if bd else '?'
        acq = bd[0].get('acquire_lock', [{}])[0] if bd else {}
        rel = bd[0].get('release_lock', [{}])[0] if bd else {}
        verb = 'recv' if d == 'S2MM' else 'send'
        reps = ''
        si = c.get('start_io', [])
        if si:
            rc = si[0].get('repeat_count')
            if rc and rc != 1:
                reps = ' x%d' % rc
        lock = ''
        if acq or rel:
            lock = ' lock%s/%s' % (acq.get('id'), rel.get('id'))
        out.append('%s %sB ch%s %s%s%s' % (verb, length, ch, d, reps, lock))
    return out


# ----------------------------------------------------------------------------
#
# ----------------------------------------------------------------------------

def _loop_trips(entry):
    """Number of outer-loop iterations from a flow_summary entry's loop_range
    ('a..b' -> b-a). Returns 1 when there is no enclosing scf.for."""
    lr = entry.get('loop_range')
    if not lr or '..' not in lr:
        return 1
    try:
        a, b = lr.split('..', 1)
        n = int(b) - int(a)
        return n if n > 0 else 1
    except (ValueError, TypeError):
        return 1


def _entry_fires(entry):
    """Explicit BD fire count = repeat_count * outer-loop trips (default 1)."""
    rc = entry.get('repeat_count') or 1
    return rc * _loop_trips(entry)


def compute_flow_balance(flow_summary):
    """Analyze each flow's producer (MM2S) vs consumer (S2MM) byte coverage.

    Returns a list of per-flow dicts:
      {flow_index, direction, pattern, supply_per_round, demand_per_round,
       balanced, note, participants:[{loc,io_direction,channel,bd_len,fires,
       is_shim,role}]}
    `balanced` is None when the pattern is not one we can check reliably.
    """
    out = []
    for f in flow_summary or []:
        entries = f.get('entries', []) or []
        parts = []
        producers, consumers = [], []
        for e in entries:
            io = e.get('io_direction')
            is_shim = e.get('tile_row') == 0
            rec = {
                'loc': [e.get('tile_col'), e.get('tile_row')],
                'io_direction': io,
                'channel': e.get('channel'),
                'bd_len': e.get('bd_len') or 0,
                'fires': _entry_fires(e),
                'repeat_count': e.get('repeat_count') or 1,
                'is_shim': is_shim,
                'role': 'producer' if io == 'MM2S' else 'consumer',
            }
            parts.append(rec)
            (producers if io == 'MM2S' else consumers).append(rec)

        shim_prod = [p for p in producers if p['is_shim']]
        core_prod = [p for p in producers if not p['is_shim']]
        shim_cons = [c for c in consumers if c['is_shim']]
        core_cons = [c for c in consumers if not c['is_shim']]

        pattern = 'unknown'
        supply = demand = None
        balanced = None
        note = ''

        if len(shim_prod) == 1 and core_cons and not core_prod and not shim_cons:
            # One shim stream to several cores is either a multicast (the
            # switch fans every fire out to all of them, so each core reads the
            # whole fire) or a scatter (each core reads its own slice, summing
            # to the fire). The BD lengths say which.
            supply = shim_prod[0]['bd_len']
            lens = [c['bd_len'] for c in core_cons]
            n = len(core_cons)
            if all(l == supply for l in lens):
                pattern = 'broadcast'
                demand = supply
                balanced = True
                note = 'multicast: each of %d core reads takes the whole shim fire' % n
            else:
                pattern = 'scatter'
                demand = sum(lens)
                balanced = (supply == demand)
                note = ('shim per-fire bytes vs sum of %d core reads '
                        '(multicast would need every read == %dB)' % (n, supply))
        elif len(shim_cons) == 1 and core_prod and not core_cons and not shim_prod:
            pattern = 'gather'
            supply = sum(p['bd_len'] for p in core_prod)
            demand = shim_cons[0]['bd_len'] * len(core_prod)
            balanced = (supply == demand)
            note = 'sum of %d core writes vs shim per-fire x %d gather fires' % (
                len(core_prod), len(core_prod))
        elif len(producers) == 1 and len(consumers) == 1:
            pattern = 'p2p'
            supply = producers[0]['bd_len']
            demand = consumers[0]['bd_len']
            balanced = (supply == demand)
            note = 'producer per-fire vs consumer per-fire'
        else:
            note = 'unrecognized fan pattern; coverage check skipped'

        out.append({
            'flow_index': f.get('flow_index'),
            'direction': f.get('direction'),
            'pattern': pattern,
            'supply_per_round': supply,
            'demand_per_round': demand,
            'balanced': balanced,
            'note': note,
            'participants': parts,
        })
    return out


# ----------------------------------------------------------------------------
# Kernel code show (core tiles): parse kernel.cc and correlate each core-tile
# DMA channel with the kernel window/argument it feeds or drains.
#
# The generated kernel.cc carries stable, parseable markers:
#   #define LOCK_window_<name>_ACQ <n> / _REL <n>   -> per-window lock ids
#   // window_def window_<name>                       -> window declaration
#   window_init(window_window_<name>, .., LOCK_..ACQ, .., LOCK_..REL, size, ..)
#   // kernel_invoke <fn>
#   <fn>(get_input_async_window_..(window_window_<name>), ...)  -> arg order/dir
# ----------------------------------------------------------------------------

RE_KLOCK = re.compile(r'#define\s+LOCK_window_(\w+)_(ACQ|REL)\s+(\d+)')
RE_KWINDEF = re.compile(r'//\s*window_def\s+window_(\w+)')
RE_KWININIT = re.compile(
    r'window_init\(\s*window_window_(\w+)\s*,.*?LOCK_window_\w+_ACQ\s*,'
    r'.*?LOCK_window_\w+_REL\s*,\s*(\d+)\s*,')
RE_KINVOKE = re.compile(r'//\s*kernel_invoke\s+(\w+)')
RE_KARG = re.compile(r'get_(input|output)_async_window\w*\(\s*window_window_(\w+)\s*\)')
# Ping/pong buffer names referenced by a window_init(...) call (positional
# buffer args) and the .bcf symbol lines that map each buffer name -> address.
RE_KBUF = re.compile(r'\bbuf_\w+')
RE_BCF_SYMBOL = re.compile(r'^\s*_symbol\s+(\S+)\s+(0x[0-9A-Fa-f]+)')

RE_KWININIT_BC = re.compile(
    r'window_init\(\s*window_(\w+)\s*,\s*\d+\s*,'
    r'\s*(\w+)\s*,'
    r'\s*LOCK_\w+\s*,'
    r'\s*(\w+)\s*,'
    r'\s*LOCK_\w+\s*,'
    r'\s*(\d+)\s*,')
RE_KARG_BC = re.compile(r'get_(input|output)_async_window\w*\(\s*window_(\w+)\s*\)')
RE_KINVOKE_BC = re.compile(r'//\s*Kernel call\s*:\s*\w+:(\w+)')
RE_KBUF_BC = re.compile(r'\b(buf\w+)\b')
RE_KWININIT_RAW = re.compile(
    r'window_init\(\s*\w+\s*,\s*\d+\s*,\s*(\w+)\s*,\s*([^,\s]+)')
RE_KARG_RAW = re.compile(
    r'(input|output)_window\w*\s*\*\s*(\w+)_win_ptr\s*='
    r'\s*get_(?:input|output)_async_window\w*\(')
RE_KINVOKE_RAW = re.compile(
    r'^\s*(\w+)\s*\([^;]*\b\w+_win_ptr\b[^;]*\)\s*;\s*$')


def _win_dir(name):
    """Window direction from its generated name prefix (in_* / out_*)."""
    head = name.split('_', 1)[0]
    if head == 'in':
        return 'input'
    if head == 'out':
        return 'output'
    return 'unknown'


RE_KINCLUDE = re.compile(r'#include\s+"([^"]+\.cc)"')


def _strip_cc_comments(s):
    """Drop // and /* */ comments so structural scanning ignores commas/braces
    that appear inside comments (kernel signatures carry [K, tile_N] comments)."""
    s = re.sub(r'/\*.*?\*/', '', s)
    s = re.sub(r'//.*$', '', s)
    return s


def _split_top_commas(s):
    """Split on top-level commas (ignore commas nested in ()/[]/{})."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append(''.join(cur))
    return out


def _parse_kernel_func(flines, def_idx, function):
    """Parse the kernel function definition starting at/near line def_idx.

    Returns None if this occurrence is a call/declaration (no '{' body) rather
    than a definition. On success returns {function, start_line, end_line,
    lines[], params[]} where each param is {pos, name, dir, ref_lines[]}.
    """
    stripped = [_strip_cc_comments(l) for l in flines]
    # flatten (line_idx, char) from the def line onward for brace/paren matching
    flat = []
    for li in range(def_idx, len(flines)):
        for ch in stripped[li]:
            flat.append((li, ch))
        flat.append((li, '\n'))
    s = ''.join(ch for _, ch in flat)
    mname = re.search(r'\b' + re.escape(function) + r'\s*\(', s)
    if not mname:
        return None
    popen = s.index('(', mname.start())
    depth, pclose = 0, -1
    for k in range(popen, len(s)):
        if s[k] == '(':
            depth += 1
        elif s[k] == ')':
            depth -= 1
            if depth == 0:
                pclose = k
                break
    if pclose < 0:
        return None
    sig = s[popen + 1:pclose]
    # a definition has '{' after the signature; a call/decl has ';'
    j = pclose + 1
    while j < len(s) and s[j] in ' \t\n':
        j += 1
    if j >= len(s) or s[j] != '{':
        return None
    depth, bclose = 0, -1
    for k in range(j, len(s)):
        if s[k] == '{':
            depth += 1
        elif s[k] == '}':
            depth -= 1
            if depth == 0:
                bclose = k
                break
    if bclose < 0:
        return None
    start_li = def_idx
    end_li = flat[bclose][0]

    params = []
    for pos, part in enumerate(p for p in _split_top_commas(sig) if p.strip()):
        toks = re.findall(r'[A-Za-z_]\w*', part)
        if not toks:
            continue
        if 'output_window' in part or re.search(r'\boutput\b', part):
            d = 'output'
        elif 'input_window' in part or re.search(r'\binput\b', part):
            d = 'input'
        else:
            d = 'unknown'
        params.append({'pos': pos, 'name': toks[-1], 'dir': d, 'ref_lines': []})

    lines = [{'line': n + 1, 'code': flines[n]}
             for n in range(start_li, end_li + 1)]
    for p in params:
        rex = re.compile(r'\b' + re.escape(p['name']) + r'\b')
        p['ref_lines'] = [n + 1 for n in range(start_li, end_li + 1)
                          if rex.search(stripped[n])]
    return {'function': function, 'start_line': start_li + 1,
            'end_line': end_li + 1, 'lines': lines, 'params': params}


def _find_kernel_source(kernel_cc_path, src_lines, function):
    """Locate the file+lines that DEFINE `function`, following #include "*.cc".

    Searches the included .cc files first (that is where the user kernel body
    lives), then kernel.cc itself. Returns the parsed function dict augmented
    with {file, path}, or None when no definition is found (graceful).
    """
    if not function:
        return None
    base = os.path.dirname(kernel_cc_path)
    candidates = []
    for ln in src_lines:
        m = RE_KINCLUDE.search(ln)
        if m:
            p = os.path.join(base, m.group(1))
            if os.path.isfile(p):
                try:
                    with open(p) as f:
                        candidates.append((m.group(1), p, f.read().split('\n')))
                except OSError:
                    pass
    candidates.append((os.path.basename(kernel_cc_path), kernel_cc_path, src_lines))
    defre = re.compile(r'\b' + re.escape(function) + r'\s*\(')
    for fname, fpath, flines in candidates:
        for i, ln in enumerate(flines):
            if defre.search(ln):
                parsed = _parse_kernel_func(flines, i, function)
                if parsed:
                    parsed['file'] = fname
                    parsed['path'] = os.path.abspath(fpath)
                    return parsed
    return None


def parse_kernel(kernel_cc_path):
    """Parse a generated kernel.cc into a window/argument model.

    Returns None if the file is absent (graceful skip). On success returns a
    dict {path, function, windows[], args[], lines[]} where each window has
    {name, dir, acq_lock, rel_lock, buf_size, def_line, init_line} and each arg
    has {arg, window, dir, line}. `lines` holds the marker line records for the
    relevant-slice render.
    """
    if not kernel_cc_path or not os.path.isfile(kernel_cc_path):
        return None
    try:
        with open(kernel_cc_path) as f:
            text = f.read()
    except OSError:
        return None
    src = text.split('\n')
    raw_defs = {}
    for ln in src:
        match = re.match(r'\s*#define\s+(\w+)\s+(\d+)\s*$', ln)
        if match:
            raw_defs[match.group(1)] = int(match.group(2))

    windows = {}         # name -> window dict
    order = []           # window names in first-seen order
    marker_lines = []    # (line_no, code) records for the render slice

    def _win(name):
        if name not in windows:
            windows[name] = {'name': name, 'dir': _win_dir(name),
                             'acq_lock': None, 'rel_lock': None,
                             'buf_size': None, 'def_line': None,
                             'init_line': None, 'lock_lines': [],
                             'buffers': [], 'buf_decl_lines': []}
            order.append(name)
        return windows[name]

    function = None
    invoke_line = None
    for i, ln in enumerate(src, 1):
        m = RE_KLOCK.search(ln)
        if m:
            w = _win(m.group(1))
            w['acq_lock' if m.group(2) == 'ACQ' else 'rel_lock'] = int(m.group(3))
            w['lock_lines'].append(i)
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KWINDEF.search(ln)
        if m:
            w = _win(m.group(1))
            w['def_line'] = i
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KWININIT.search(ln)
        if m:
            w = _win(m.group(1))
            w['buf_size'] = int(m.group(2))
            w['init_line'] = i
            # Positional ping/pong buffer names -> .bcf address correlation.
            for bm in RE_KBUF.finditer(ln):
                if bm.group(0) not in w['buffers']:
                    w['buffers'].append(bm.group(0))
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KWININIT_BC.search(ln)
        if m and not RE_KWININIT.search(ln):
            win_name  = m.group(1)
            ping_buf  = m.group(2)
            pong_buf  = m.group(3)
            buf_size  = int(m.group(4))
            w = _win(win_name)
            w['buf_size']  = buf_size
            w['init_line'] = i
            for buf in (ping_buf, pong_buf):
                if buf and buf not in w['buffers']:
                    w['buffers'].append(buf)
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KWININIT_RAW.search(ln)
        if m:
            w = _win(m.group(1))
            w['buffers'].append(m.group(1))
            w['buf_size'] = raw_defs.get(m.group(2))
            w['init_line'] = i
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KINVOKE.search(ln)
        if m:
            function = m.group(1)
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KINVOKE_BC.search(ln)
        if m and function is None:
            function = m.group(1)
            marker_lines.append({'line': i, 'code': ln})
            continue
        m = RE_KINVOKE_RAW.search(ln)
        if m and function is None:
            function = m.group(1)
            marker_lines.append({'line': i, 'code': ln})
            continue

    # Buffer declaration lines (`<type> buf_xxx[N];`) per window, for highlight.
    for w in windows.values():
        for buf in w['buffers']:
            decl_re = re.compile(r'\b' + re.escape(buf) + r'\s*\[')
            for i, ln in enumerate(src, 1):
                if decl_re.search(ln) and '=' not in ln.split(buf, 1)[0]:
                    if i not in w['buf_decl_lines']:
                        w['buf_decl_lines'].append(i)

    # Invoke call line: the call to <function>( ... ) with the arg windows.
    args = []
    win_dir_by_line = {}
    for i, ln in enumerate(src, 1):
        for am in list(RE_KARG.finditer(ln)) + list(RE_KARG_BC.finditer(ln)):
            d = 'input' if am.group(1) == 'input' else 'output'
            wn = am.group(2)
            win_dir_by_line[i] = (d, wn)
            if wn in windows:
                windows[wn]['dir'] = d
        for am in RE_KARG_RAW.finditer(ln):
            d = 'input' if am.group(1) == 'input' else 'output'
            wn = am.group(2)
            win_dir_by_line[i] = (d, wn)
            _win(wn)['dir'] = d
    if function:
        call_re = re.compile(r'\b' + re.escape(function) + r'\s*\(')
        for i, ln in enumerate(src, 1):
            if call_re.search(ln):
                arg_matches = list(RE_KARG.finditer(ln)) + list(RE_KARG_BC.finditer(ln))
                if arg_matches:
                    invoke_line = i
                    marker_lines.append({'line': i, 'code': ln})
                    for pos, am in enumerate(arg_matches):
                        d = 'input' if am.group(1) == 'input' else 'output'
                        win_name = am.group(2)
                        args.append({'arg': pos, 'window': win_name, 'dir': d})
                        if win_name in windows:
                            windows[win_name]['dir'] = d
                    break
                if 'get_' not in ln and win_dir_by_line:
                    invoke_line = i
                    marker_lines.append({'line': i, 'code': ln})
                    for pos, (d, wn) in enumerate(
                            v for _, v in sorted(win_dir_by_line.items())):
                        args.append({'arg': pos, 'window': wn, 'dir': d})
                    break

    marker_lines.sort(key=lambda r: r['line'])
    # Resolve and parse the actual kernel function body (follows #include "*.cc").
    source = _find_kernel_source(kernel_cc_path, src, function)
    return {
        'path': os.path.abspath(kernel_cc_path),
        'file': os.path.basename(kernel_cc_path),
        'function': function,
        'invoke_line': invoke_line,
        'windows': [windows[n] for n in order],
        'args': args,
        'lines': marker_lines,
        # Full kernel.cc text (window_init / lock / buffer decls) for the new
        # "kernel.cc" sub-tab; highlighted per focused window.
        'kernel_lines': [{'line': i, 'code': ln} for i, ln in enumerate(src, 1)],
        'source': source,
    }


def find_bcf(workdir):
    """Locate the linker .bcf (buffer symbol map) in workdir; None if absent."""
    matches = sorted(glob.glob(os.path.join(workdir, '*.bcf')))
    return matches[0] if matches else None


def parse_bcf(bcf_path):
    """Parse a .bcf into {path, file, lines[], symbols[]}.

    Each `_symbol <name> <0xADDR>` line maps a kernel buffer name to its tile
    memory address; `symbols` records {name, addr, line} for buffer<->address
    correlation with the focused channel's window. Graceful None if absent.
    """
    if not bcf_path or not os.path.isfile(bcf_path):
        return None
    try:
        with open(bcf_path) as f:
            text = f.read()
    except OSError:
        return None
    src = text.split('\n')
    symbols = []
    for i, ln in enumerate(src, 1):
        m = RE_BCF_SYMBOL.match(ln)
        if m:
            symbols.append({'name': m.group(1), 'addr': m.group(2), 'line': i})
    return {
        'path': os.path.abspath(bcf_path),
        'file': os.path.basename(bcf_path),
        'lines': [{'line': i, 'code': ln} for i, ln in enumerate(src, 1)],
        'symbols': symbols,
    }


# Buffer base offset: a core-tile proc address minus this yields the DMA-view
# address literal that host.cc passes to __runtime_buffer_arg((void*)ADDR); the
# .bcf `_symbol <name> 0x...` addresses are proc addresses (ADDR + WIN_BASE).
WIN_BASE = 0x70000


def match_channels_to_kernel(channels, kernel_view, bcf_view, host_lines, var_def,
                             win_base=WIN_BASE):
    """Correlate each core-tile DMA channel with a kernel window/argument by the
    BD buffer address (deterministic, no lock/positional heuristics).

    Chain per channel BD:
      1. host.cc `__Runtime_dma_bd_config(dev, tile, BUFVAR, bd_id, ...)` names a
         buffer SSA var whose def is
         `void* BUFVAR = __runtime_buffer_arg((void*)ADDR);` where ADDR is the
         DMA-view tile address (proc_addr - WIN_BASE).
      2. ADDR + WIN_BASE == a `.bcf` `_symbol <name> 0x...` address -> buffer
         name (e.g. buf_in_ping_1).
      3. That buffer name appears in a kernel.cc `window_init(...)` -> its window.

    Primary path uses host.cc SSA (`method='addr'`). When the host.cc parse
    fails, falls back to the provenance `bd_chain[i]['buffer_offset']` (already
    the DMA-view ADDR, `method='addr(prov)'`). `method='none'` if no address is
    recoverable. Shim tiles use a symbolic (DDR) buffer arg and are not matched
    here (this runs for core tiles only).
    """
    if not kernel_view:
        return {'matches': []}
    wins = kernel_view.get('windows', [])
    arg_of = {}
    for a in kernel_view.get('args', []):
        arg_of[a['window']] = a['arg']
    # buffer name -> owning window (from kernel.cc window_init buffer lists).
    buf2win = {}
    for w in wins:
        for buf in w.get('buffers', []):
            buf2win.setdefault(buf, w)
    # DMA-view address -> window / symbol name (via .bcf symbol table).
    dmaview2win = {}
    addr2sym = {}
    for s in (bcf_view or {}).get('symbols', []):
        try:
            proc_addr = int(s['addr'], 16)
        except (ValueError, TypeError, KeyError):
            continue
        dmaview = proc_addr - win_base
        addr2sym[dmaview] = s['name']
        w = buf2win.get(s['name'])
        if w is not None:
            dmaview2win.setdefault(dmaview, w)

    def _bd_addr(entry):
        """Resolve one bd_config entry -> DMA-view ADDR via host.cc SSA, or None.

        Reads the __Runtime_dma_bd_config call line for the buffer SSA var, then
        follows that var's def (`__runtime_buffer_arg((void*)ADDR)`)."""
        ln = host_lines[entry['line'] - 1]
        mc = RE_C_BDCALL.search(ln)
        if not mc:
            return None
        bufvar = mc.group(1)
        def_line = var_def.get(bufvar)
        if not def_line:
            return None
        ma = RE_C_BUFARG.search(host_lines[def_line - 1])
        if not ma:
            return None
        return int(ma.group(1))

    win_by_name = {w['name']: w for w in wins}

    matches = []
    for c in channels:
        direction = c.get('direction')

        pwin = c.get('kernel_window')
        if pwin and pwin in win_by_name:
            w = win_by_name[pwin]
            matches.append({
                'direction': direction,
                'channel': c.get('channel'),
                'window': w['name'],
                'arg': arg_of.get(w['name']),
                'buf_size': w.get('buf_size'),
                'method': 'port',
                'bcf_syms': list(c.get('kernel_buffers', []) or w.get('buffers', [])),
                'addrs': [],
                'addrs_hex': [],
                'port_id': c.get('kernel_port_id'),
            })
            continue

        addrs = []
        method = 'none'
        # Primary: host.cc SSA (user's path) for every BD line of this channel.
        for e in c.get('host_lines', []) or []:
            if e.get('kind') != 'bd_config':
                continue
            a = _bd_addr(e)
            if a is not None:
                addrs.append(a)
        if addrs:
            method = 'addr'
        else:
            # Fallback: provenance bd_chain buffer_offset (already DMA-view ADDR).
            for bd in c.get('bd_chain', []) or []:
                off = bd.get('buffer_offset')
                if off is not None:
                    addrs.append(int(off))
            if addrs:
                method = 'addr(prov)'
        # Dedupe addresses preserving first-seen order (ping/pong collapse).
        seen = set()
        uaddrs = []
        for a in addrs:
            if a not in seen:
                seen.add(a)
                uaddrs.append(a)
        # Map addresses -> .bcf symbols + the single owning window.
        chosen = None
        bcf_syms = []
        for a in uaddrs:
            bcf_syms.append(addr2sym.get(a, '(unmatched-addr)'))
            w = dmaview2win.get(a)
            if w is not None and chosen is None:
                chosen = w
        matches.append({
            'direction': direction,
            'channel': c.get('channel'),
            'window': chosen['name'] if chosen else None,
            'arg': arg_of.get(chosen['name']) if chosen else None,
            'buf_size': chosen.get('buf_size') if chosen else None,
            'method': method,
            'bcf_syms': bcf_syms,
            'addrs': uaddrs,
            'addrs_hex': ['0x%x' % a for a in uaddrs],
        })
    return {'matches': matches}


# ----------------------------------------------------------------------------
# dfschedule IR slicing (Middle tab): verbatim per-tile / per-channel slice of
# the executable schedule dump 6_BlueprintToSchedulePass.mlir.
#
# The dfschedule dialect is a clean SSA def-use chain, so a scope-aware
# reachability slice extracts a tile's/channel's ops WITHOUT any compiler change.
# SSA names reset per region (each RoutingCreate round reuses %4, %5, ...), so
# operand resolution is scope-aware: a use binds to the nearest prior def whose
# enclosing region is an ancestor-or-equal of the use's region.
# ----------------------------------------------------------------------------

DFSCHED_IR_NAME = '6_BlueprintToSchedulePass.mlir'

# Region-carrying ops in this IR. A line ending with '{' that mentions one of
# these opens a nested-op region; any other line ending with '{' opens an
# attribute dict on a single op (closed later by `} : <types>`).
_MLIR_REGION_KEYWORDS = ('module', 'func.func', 'scf.', 'affine.', 'RoutingCreate')

RE_MLIR_DEF = re.compile(r'^\s*(%[A-Za-z0-9_]+)\s*=')
RE_MLIR_SSA = re.compile(r'%[A-Za-z0-9_]+')
RE_MLIR_DECLTILE = re.compile(
    r'dfschedule\.declaretile\s*\{\s*col\s*=\s*(-?\d+)\s*:\s*i32\s*,\s*'
    r'row\s*=\s*(-?\d+)\s*:\s*i32')


def find_dfschedule_ir(workdir):
    """Locate 6_BlueprintToSchedulePass.mlir; return path or None (graceful)."""
    candidates = []
    env = os.environ.get('SCHEDULE_VIEW_IR_DIR')
    if env:
        candidates.append(os.path.join(env, DFSCHED_IR_NAME))
    wd = os.path.abspath(workdir)
    for up in ('ir/dfschedule', '../ir/dfschedule', '../../ir/dfschedule'):
        candidates.append(os.path.join(wd, up, DFSCHED_IR_NAME))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def _mlir_is_region_open(s):
    return s.endswith('{') and any(k in s for k in _MLIR_REGION_KEYWORDS)


def _brace_delta(s):
    return (s.count('(') + s.count('[') + s.count('{')
            - s.count(')') - s.count(']') - s.count('}'))


class DfscheduleSlicer:
    """Statement-level def-use slicer over a dfschedule .mlir dump."""

    def __init__(self, text):
        self.stmts = []          # {idx,text,result,operands,scope,region_stack}
        self.def_by_name = {}    # ssa name -> [(idx, scope), ...]
        self.tile_ssa = {}       # (col,row) -> set(declaretile stmt idx)
        self._parse(text)
        self._resolve()

    # -- parsing --------------------------------------------------------------
    def _parse(self, text):
        lines = text.split('\n')
        region_stack = []        # raw header lines (context)
        scope_stack = []         # region ids -> current scope tuple
        rid = [0]
        cur, depth, cur_start = [], 0, 0
        for lineno, raw in enumerate(lines, 1):   # 1-based source line numbers
            s = raw.strip()
            if depth == 0:
                if s == '':
                    continue
                if s == '}':                      # region close
                    if scope_stack:
                        scope_stack.pop()
                    if region_stack:
                        region_stack.pop()
                    continue
                if _mlir_is_region_open(s):        # region open (context header)
                    region_stack.append(raw)
                    rid[0] += 1
                    scope_stack.append(rid[0])
                    continue
                if s.startswith('^') and s.endswith(':'):   # block label
                    continue
                cur = [raw]
                cur_start = lineno
                depth += _brace_delta(s)
                if depth <= 0:
                    depth = 0
                    self._add_stmt(cur, cur_start, tuple(scope_stack), region_stack)
                    cur = []
            else:                                 # inside a multi-line statement
                cur.append(raw)
                depth += _brace_delta(s)
                if depth <= 0:
                    depth = 0
                    self._add_stmt(cur, cur_start, tuple(scope_stack), region_stack)
                    cur = []

    def _add_stmt(self, raw_lines, start_line, scope, region_stack):
        idx = len(self.stmts)
        text = '\n'.join(raw_lines)
        mdef = RE_MLIR_DEF.match(raw_lines[0])
        result = mdef.group(1) if mdef else None
        operands = []
        for j, rl in enumerate(raw_lines):
            body = rl
            if j == 0 and result and '=' in rl:
                body = rl.split('=', 1)[1]
            operands.extend(m.group(0) for m in RE_MLIR_SSA.finditer(body))
        self.stmts.append({
            'idx': idx, 'text': text, 'result': result, 'operands': operands,
            'scope': scope, 'region_stack': list(region_stack),
            'line': start_line, 'lines': list(raw_lines),
        })
        if result:
            self.def_by_name.setdefault(result, []).append((idx, scope))
        m = RE_MLIR_DECLTILE.search(text)
        if m:
            self.tile_ssa.setdefault((int(m.group(1)), int(m.group(2))),
                                     set()).add(idx)

    # -- def-use resolution ---------------------------------------------------
    def _resolve(self):
        self.fwd = {}    # producer idx -> set(consumer idx)
        self.bwd = {}    # consumer idx -> set(producer idx)
        for st in self.stmts:
            pset = set()
            for name in st['operands']:
                p = self._resolve_name(name, st['idx'], st['scope'])
                if p is not None:
                    pset.add(p)
            self.bwd[st['idx']] = pset
            for p in pset:
                self.fwd.setdefault(p, set()).add(st['idx'])

    def _resolve_name(self, name, use_idx, use_scope):
        best = None
        for (didx, dscope) in self.def_by_name.get(name, ()):
            if didx >= use_idx:
                continue
            if len(dscope) <= len(use_scope) and use_scope[:len(dscope)] == dscope:
                if best is None or didx > best:
                    best = didx
        return best

    def _close_backward(self, sel, seeds):
        stack = list(seeds)
        while stack:
            c = stack.pop()
            for p in self.bwd.get(c, ()):
                if p not in sel:
                    sel.add(p)
                    stack.append(p)

    # -- slices ---------------------------------------------------------------
    def tile_slice(self, col, row):
        seeds = self.tile_ssa.get((col, row))
        if not seeds:
            return '(no matching ops)'
        sel = set(seeds)
        stack = list(seeds)                       # forward reachability
        while stack:
            for c in self.fwd.get(stack.pop(), ()):
                if c not in sel:
                    sel.add(c)
                    stack.append(c)
        self._close_backward(sel, list(sel))      # backward completion
        return self._emit(sel)

    def channel_slice(self, col, row, direction, channel):
        tiles = self.tile_ssa.get((col, row), set())
        seeds = []
        for st in self.stmts:
            if 'dfschedule.config.create_io' not in st['text']:
                continue
            if not (self.bwd.get(st['idx'], set()) & tiles):
                continue
            if not re.search(r'channel\s*=\s*%d\b' % channel, st['text']):
                continue
            if not re.search(r'direction\s*=\s*"%s"' % re.escape(direction),
                             st['text']):
                continue
            seeds.append(st['idx'])
        if not seeds:
            return '(no matching ops)'
        sel = set(seeds)
        self._close_backward(sel, seeds)          # bd chain -> buffers -> tile
        frontier = list(seeds)                    # create_io -> start_io -> wait
        while frontier:
            nxt = []
            for f in frontier:
                for c in self.fwd.get(f, ()):
                    txt = self.stmts[c]['text']
                    if ('schedule.start_io' in txt or 'schedule.wait' in txt) \
                            and c not in sel:
                        sel.add(c)
                        nxt.append(c)
                        self._close_backward(sel, [c])   # pull getbdid, etc.
            frontier = nxt
        return self._emit(sel)

    # -- emission -------------------------------------------------------------
    def _emit(self, sel):
        # Returns a list of {line, code} rows preserving the ORIGINAL source line
        # number from 6_BlueprintToSchedulePass.mlir. Context headers, blank
        # separators and '// ...' elision markers carry line=None (no source
        # line). Multi-line statements number each physical line.
        idxs = sorted(sel)
        MAXN = 200
        trunc = len(idxs) > MAXN
        idxs = idxs[:MAXN]
        out, last_ctx, prev = [], None, None
        for idx in idxs:
            st = self.stmts[idx]
            ctx = [h.strip() for h in st['region_stack']
                   if ('scf.' in h or 'RoutingCreate' in h)]
            if ctx != last_ctx:
                if out:
                    out.append({'line': None, 'code': ''})
                out.extend({'line': None, 'code': '// ' + h} for h in ctx)
                last_ctx = ctx
            elif prev is not None and idx != prev + 1:
                out.append({'line': None, 'code': '// ...'})
            for off, code in enumerate(st['lines']):
                out.append({'line': st['line'] + off, 'code': code})
            prev = idx
        if trunc:
            out.append({'line': None,
                        'code': '// ... (slice truncated at %d statements)' % MAXN})
        return out


# ----------------------------------------------------------------------------
# ----------------------------------------------------------------------------

import re as _re



def _normalize_pkt_connect(conn):
    """Fill PKT slot metadata matching routinghwlower.cpp constants."""
    if conn.get('kind') != 'packet_connect':
        return
    for leg, defaults in (
        ('recv_slave', {'mask': 0, 'msel': 0, 'arbiter': 0, 'slot': 0}),
        ('local_dma', {'mask': 0x1f, 'msel': 0, 'arbiter': 0, 'slot': 0}),
    ):
        port = conn.setdefault(leg, {})
        if port.get('dir') in (None, 'NONE'):
            continue
        for k, v in defaults.items():
            port.setdefault(k, v)
    fm = conn.setdefault('forward_master', {})
    if fm.get('dir') not in (None, 'NONE'):
        fm.setdefault('arbiter', 0)
        fm.setdefault('msel_en', 1)


def _normalize_routing_groups(groups):
    for g in groups:
        for c in g.get('connections', []):
            _normalize_pkt_connect(c)


def _load_comm_paths(workdir):
    """Load comm_paths from dmaphopprovenacemap.json + optional routingprovenancemap.json.

    For each communication path, builds an ordered tile waypoint list and hop list.

    Push paths: shim is producer, data flows shim→cores.
      - dmaphop hops are in order: (shim→core0), (core0→core1), ...
    Pull paths: cores are producers, data flows cores→shim.
      - dmaphop hops are in REVERSE order: (coreN→shim), ..., (core0→core1)
      - We reverse them to get data-flow order.

    When routingprovenancemap.json exists, intermediate routing tiles (stream-switch path
    through MEM tiles) are filled in via circuit_connect chain reconstruction.
    """
    _OPPOSITE = {'NORTH': 'SOUTH', 'SOUTH': 'NORTH', 'EAST': 'WEST', 'WEST': 'EAST'}
    _DELTA    = {'NORTH': (0, 1), 'SOUTH': (0, -1), 'EAST': (1, 0), 'WEST': (-1, 0)}

    def parse_coord(s):
        m = _re.search(r'\((\d+),(\d+)\)', s)
        return (int(m.group(1)), int(m.group(2))) if m else None

    hop_path = os.path.join(workdir, 'dmaphopprovenacemap.json')
    if not os.path.exists(hop_path):
        return []
    try:
        with open(hop_path) as f:
            hop_data = json.load(f)
    except Exception:
        return []

    shim_row = 0

    rp_path = os.path.join(workdir, 'routingprovenancemap.json')
    rp_groups = []
    if os.path.exists(rp_path):
        try:
            with open(rp_path) as f:
                rp_groups = json.load(f).get('routing_groups', [])
            _normalize_routing_groups(rp_groups)
        except Exception:
            pass

    rp_by_dma_tiles = {}
    rp_by_flow_index = {}
    for g in rp_groups:
        conns = g.get('connections', [])
        dma_key = frozenset(
            (c['tile']['col'], c['tile']['row'])
            for c in conns
            if c.get('kind') == 'circuit_connect'
            and c.get('master', {}).get('dir') == 'DMA'
        )
        if dma_key:
            rp_by_dma_tiles[dma_key] = g
        if 'flow_index' in g:
            rp_by_flow_index[g['flow_index']] = g

    def routing_edges_for_flow(direction, nonshim_tiles, flow_index=None):
        """Extract adjacency edges from the routing group for this flow.

        When groups carry a `flow_index` (baremetal provenance), match on that —
        point-to-point nets can traverse identical tiles so a tile-set key is
        ambiguous.  Otherwise fall back to the DMA-tile frozenset key used by
        native aiehlc broadcast/gather groups.

        Row groups store both push and pull circuit_connect entries in one list,
        split at the shim_aie_to_ext marker. Col groups have push entries only.
        Off-grid edges (destination row < 0) are dropped.
        Returns (edges, tiles_seen, dma_tiles) where dma_tiles is the set of
        core tiles that are DMA consumers (used for intermediate-tap markers)."""
        g = None
        if rp_by_flow_index and flow_index is not None:
            g = rp_by_flow_index.get(flow_index)
        if g is None:
            g = rp_by_dma_tiles.get(frozenset(nonshim_tiles))
        if not g:
            return [], set(), set(), set()
        conns = g.get('connections', [])

        split_idx = next(
            (i for i, c in enumerate(conns) if c.get('kind') == 'shim_aie_to_ext'),
            None
        )
        if split_idx is not None:
            cc_conns = conns[:split_idx] if direction == 'push' else conns[split_idx + 1:]
        else:
            cc_conns = conns

        push_conns = conns[:split_idx] if split_idx is not None else conns
        packet_tiles = {(c['tile']['col'], c['tile']['row'])
                        for c in push_conns if c.get('kind') == 'packet_connect'}

        pc_tiles = {(c['tile']['col'], c['tile']['row'])
                    for c in cc_conns if c.get('kind') == 'packet_connect'}

        edges = []
        tiles_seen = set()
        dma_tiles = set()
        first_cc = True
        for c in cc_conns:
            if c.get('kind') != 'circuit_connect':
                continue
            t = c['tile']
            fc, fr = t['col'], t['row']
            mdir = c['master']['dir']
            if mdir == 'DMA':
                tiles_seen.add((fc, fr))
                dma_tiles.add((fc, fr))
                continue
            d = _DELTA.get(mdir)
            if not d:
                continue
            tc, tr = fc + d[0], fr + d[1]
            if tr < 0:
                continue
            if first_cc and pc_tiles:
                first_cc = False
                sdir = c.get('slave', {}).get('dir')
                sd = _DELTA.get(sdir)
                if sd:
                    src_c, src_r = fc + sd[0], fr + sd[1]
                    if (src_c, src_r) in pc_tiles and src_r >= 0:
                        edges.append([[src_c, src_r], [fc, fr]])
                        tiles_seen.add((src_c, src_r))
            else:
                first_cc = False
            edges.append([[fc, fr], [tc, tr]])
            tiles_seen.add((fc, fr))
            tiles_seen.add((tc, tr))

        # Groups that name their DMA endpoints directly (work2provenance) are
        # taken at their word; deriving them from a master.dir=='DMA' entry
        # only works for push, where the DMA is the master.
        for t in g.get('dma_tiles', []):
            dma_tiles.add((t[0], t[1]))
            tiles_seen.add((t[0], t[1]))

        if direction == 'pull' and split_idx is not None:
            for c in push_conns:
                if c.get('kind') != 'packet_connect':
                    continue
                t = c['tile']
                fc, fr = t['col'], t['row']
                fm = c.get('forward_master', {})
                fmdir = fm.get('dir')
                d = _DELTA.get(fmdir)
                if not d:
                    continue
                tc, tr = fc + d[0], fr + d[1]
                if tr < 0 or (tc, tr) not in packet_tiles:
                    continue
                edge = [[fc, fr], [tc, tr]]
                if edge not in edges:
                    edges.append(edge)
                    tiles_seen.add((fc, fr))
                    tiles_seen.add((tc, tr))

        return edges, tiles_seen, dma_tiles, packet_tiles

    result = []
    for p in hop_data.get('communication_paths', []):
        path_id  = p.get('id', '')
        direction = p.get('direction', 'push')

        producer = next((s for s in p.get('stages', []) if s.get('role') == 'producer'), None)
        consumer = next((s for s in p.get('stages', []) if s.get('role') == 'consumer'), None)
        channel  = next((s for s in p.get('stages', []) if s.get('role') == 'channel'),  None)

        if direction == 'push':
            port_sym = (producer or {}).get('port_sym', '')
            shim_tile = (producer or {}).get('tile') or {}
        else:
            port_sym = (consumer or {}).get('port_sym', '')
            shim_tile = (consumer or {}).get('tile') or {}

        fm = _re.match(r'f(\d+)_', port_sym)
        seq_m = _re.search(r'(\d+)$', path_id)
        flow_index = int(fm.group(1)) if fm else (int(seq_m.group(1)) if seq_m else 0)

        shim_col = shim_tile.get('col')
        shim_row_val = shim_tile.get('row', shim_row)

        raw_pairs = []
        if channel:
            for h in channel.get('hops', []):
                src = parse_coord(h.get('from', ''))
                dst = parse_coord(h.get('to', ''))
                if src and dst:
                    raw_pairs.append((src, dst, h.get('hop_type'), h.get('shmem_kind')))

        if direction == 'pull':
            raw_pairs = list(reversed(raw_pairs))

        nonshim_tiles = list({(c, r) for (c, r) in
                              [p for (s, d, hint, kind) in raw_pairs if hint != 'shmem'
                               for p in (s, d)]
                              if r != shim_row})

        routing_edges, routing_tiles, routing_dma_tiles, routing_packet_tiles = routing_edges_for_flow(direction, nonshim_tiles, flow_index)

        if routing_edges:
            edges_out      = routing_edges
            tiles_list     = [list(t) for t in routing_tiles]
            dma_tiles_out  = [list(t) for t in routing_dma_tiles]
            packet_tiles_out = [list(t) for t in routing_packet_tiles]
        else:
            edges_out  = [[[fc, fr], [tc, tr]] for (fc, fr), (tc, tr), hint, kind in raw_pairs
                          if hint != 'shmem' and abs(fc - tc) + abs(fr - tr) == 1]
            tiles_list = []
            seen = set()
            for (fc, fr), (tc, tr), hint, kind in raw_pairs:
                for t in ((fc, fr), (tc, tr)):
                    if t not in seen:
                        seen.add(t); tiles_list.append(list(t))
            dma_tiles_out    = []
            packet_tiles_out = []

        # Synthesize the missing shim-edge: routing_edges_for_flow drops the
        # DMA tile (row 0 shim) because it has master.dir=='DMA' and skips it.
        # Connect the shim to its row-1 neighbour so the arc reaches row 0.
        if shim_col is not None:
            shim_key  = (shim_col, shim_row_val)
            edge_set  = {(e[0][0], e[0][1], e[1][0], e[1][1]) for e in edges_out}
            edge_set |= {(e[1][0], e[1][1], e[0][0], e[0][1]) for e in edges_out}
            row1_key  = (shim_col, shim_row_val + 1)
            shim_edge_missing = (
                shim_key not in {(e[0][0], e[0][1]) for e in edges_out} and
                shim_key not in {(e[1][0], e[1][1]) for e in edges_out}
            )
            row1_present = row1_key in (
                {(e[0][0], e[0][1]) for e in edges_out} |
                {(e[1][0], e[1][1]) for e in edges_out}
            )
            if shim_edge_missing and row1_present:
                if direction == 'pull':
                    edges_out.append([list(row1_key), list(shim_key)])
                else:
                    edges_out.insert(0, [list(shim_key), list(row1_key)])
                tiles_list.append(list(shim_key))

        routing_edge_set = {(e[0][0], e[0][1], e[1][0], e[1][1]) for e in routing_edges}
        packet_tile_set  = {(t[0], t[1]) for t in routing_packet_tiles}
        hops_out = []
        for (fc, fr), (tc, tr), hint, kind in raw_pairs:
            dist = abs(fc - tc) + abs(fr - tr)
            if hint:
                htype = hint
            elif dist != 1:
                htype = 'stream'
            elif ((fc, fr, tc, tr) in routing_edge_set or
                  (tc, tr, fc, fr) in routing_edge_set):
                htype = 'stream'
            elif (fc, fr) in packet_tile_set and (tc, tr) in packet_tile_set:
                htype = 'stream'
            else:
                htype = 'shmem'
            hop = {'from_col': fc, 'from_row': fr,
                   'to_col': tc, 'to_row': tr,
                   'type': htype}
            if kind:
                hop['kind'] = kind
            hops_out.append(hop)

        prod = [shim_col, shim_row_val]

        rg = None
        if rp_by_flow_index and flow_index is not None:
            rg = rp_by_flow_index.get(flow_index)
        if rg is None:
            rg = rp_by_dma_tiles.get(frozenset(nonshim_tiles))
        rg_conns_all = rg.get('connections', []) if rg else []
        if rg_conns_all:
            _split = next((i for i, c in enumerate(rg_conns_all)
                           if c.get('kind') == 'shim_aie_to_ext'), None)
            if _split is not None:
                if direction == 'push':
                    # Packet entries in a split group are the gather segment:
                    # local_dma is a packet *slave*, i.e. the tile sourcing
                    # into the stream, which only happens on the way out.  A
                    # push consumer takes delivery on a circuit_connect whose
                    # master is DMA.  Leaving them in attributed the pull
                    # flow's gather config to the push flow as well.
                    rg_connections = [c for c in rg_conns_all[:_split]
                                      if c.get('kind') != 'packet_connect']
                else:
                    # Pull flows: keep only packet_connect entries from the push
                    # section (packet-switch gather config is shared) plus all
                    # entries after shim_aie_to_ext (the pull-side routing).
                    # Exclude push-section circuit_connect entries: they configure
                    # the input distribution stream switch and must not appear on
                    # pull flows or they get wrongly attributed to both.
                    push_pkts = [c for c in rg_conns_all[:_split]
                                 if c.get('kind') == 'packet_connect']
                    # Keep the shim_aie_to_ext marker itself: it is this pull
                    # flow's egress port, and dropping it left pull nets with
                    # no GMIO section and the port attributed to no flow.
                    pull_conns = rg_conns_all[_split:]
                    rg_connections = push_pkts + pull_conns
            else:
                rg_connections = rg_conns_all
        else:
            rg_connections = []

        stages_raw = p.get('stages', [])

        result.append({
            'id': path_id,
            'flow_index': flow_index,
            'direction': direction,
            'prod_col': prod[0],
            'prod_row': prod[1],
            'tiles':     tiles_list,
            'edges':     edges_out,
            'dma_tiles':    dma_tiles_out,
            'packet_tiles': packet_tiles_out,
            'hops':      hops_out,
            'routing_connections': rg_connections,
            'stages':    stages_raw,
        })

    return result


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------

def build_view(workdir):
    prov_path = os.path.join(workdir, 'dfscheduleprovenancemap.json')
    host_path = os.path.join(workdir, 'host.cc')
    with open(prov_path) as f:
        prov = json.load(f)
    with open(host_path) as f:
        host_lines = f.read().split('\n')

    kernel_view = parse_kernel(os.path.join(workdir, 'kernel.cc'))
    # .bcf buffer symbol map (buffer name -> tile address), for the new "*.bcf"
    # sub-tab correlated to the focused channel's window buffers.
    bcf_view = parse_bcf(find_bcf(workdir))

    _kernel_cache = {}
    _bcf_cache = {}
    def _tile_kernel_view(rel):
        if not rel:
            return None
        if rel not in _kernel_cache:
            p = os.path.join(workdir, rel)
            _kernel_cache[rel] = parse_kernel(p) if os.path.isfile(p) else None
        return _kernel_cache[rel]
    def _tile_bcf_view(rel):
        if not rel:
            return None
        if rel not in _bcf_cache:
            p = os.path.join(workdir, rel)
            _bcf_cache[rel] = parse_bcf(p) if os.path.isfile(p) else None
        return _bcf_cache[rel]

    # The tiling flow names its function host_canonicalized; the raw-XAie
    # single-kernel flow (static-xaie provenance) wraps its calls in a
    # differently named function surfaced as host_entry_fn. Fall back to the
    # default, then to the whole file, so the view renders rather than crashing.
    _entry_fn = prov.get('host_entry_fn') or 'host_canonicalized'
    try:
        fstart, fend = find_function_range(host_lines, _entry_fn)
    except RuntimeError:
        try:
            fstart, fend = find_function_range(host_lines)
        except RuntimeError:
            fstart, fend = 0, len(host_lines) - 1
    owner, var2loc, _ = attribute_lines(host_lines, fstart, fend)

    # for-loop context (headers + per-iteration index math), computed once.
    loops = find_loops(host_lines, fstart, fend)

    # Rename-robust, filtered per-channel line mapping (comment/type anchored).
    channel_map = map_relevant_lines(host_lines, fstart, fend, prov, loops)

    supply_demand = compute_flow_balance(prov.get('flow_summary', []))
    balance_by_flow = {b['flow_index']: b for b in supply_demand}

    # SSA value/def maps for the per-channel full-block arg trace-back.
    cmap = build_const_map(host_lines, fstart, fend)
    var_def = build_var_def_map(host_lines, fstart, fend)

    ir_path = None if prov.get('provenance_source') == 'static-xaie' \
        else find_dfschedule_ir(workdir)
    slicer = None
    ir_text = None
    if ir_path:
        try:
            with open(ir_path) as f:
                ir_text = f.read()
            slicer = DfscheduleSlicer(ir_text)
        except Exception:
            slicer = None
            ir_text = None
    mid_fallback = ('(dfschedule IR dump not found)' if slicer is None
                    else '(no matching ops)')

    # per-owner 1-based line numbers
    owner_lines = {}
    for i in range(fstart, fend + 1):
        o = owner[i]
        owner_lines.setdefault(o, []).append(i + 1)

    # Full-block view: augment each tile owner's line set with the for-header +
    # index math of any loop that wraps one of its lines, so multi-tile loops
    # show the `for(...)` header for every participating tile, not just the first.
    for okey, lns in list(owner_lines.items()):
        if not isinstance(okey, tuple):        # skip '__global__'
            continue
        lnset = set(lns)
        extra = set()
        for lp in loops:
            body_lo, body_hi = lp['header'] + 2, lp['end'] + 1
            if any(body_lo <= x <= body_hi for x in lnset):
                extra.add(lp['header'] + 1)
                extra.update(p + 1 for p in lp['preamble'])
                extra.add(lp['end'] + 1)
        owner_lines[okey] = sorted(lnset | extra)

    # grid derivation from JSON tiles
    cols = sorted({t['col'] for t in prov['tiles']})
    rows = sorted({t['row'] for t in prov['tiles']})
    shim_rows = sorted({t['row'] for t in prov['tiles'] if t['type'] == 'shim'})
    core_rows = sorted({t['row'] for t in prov['tiles'] if t['type'] == 'core'})
    # Physical device core start row: for all known AIE generations (Gen2, Gen5)
    # rows 0=shim, 1-2=mem, 3+=core. Emit this so the device map can synthesize
    # phantom mem tiles only for the real mem rows (1-2), not schedule-derived ones.
    _AIE_DEVICE_CORE_MIN_ROW = 3

    def code_for(line_nums):
        ordered = sorted(line_nums)
        ranges = contiguous_ranges(ordered)
        chunks = []
        for a, b in ranges:
            chunks.append('\n'.join(host_lines[a - 1:b]))
        # Per-line records (raw text, preserving indentation) so the full-block
        # view can prefix each line with its host.cc line number.
        code_lines = [{'line': n, 'code': host_lines[n - 1]} for n in ordered]
        return ranges, '\n'.join(chunks), code_lines

    tiles_out = []
    for t in prov['tiles']:
        col, row, ttype = t['col'], t['row'], t['type']
        channels = t.get('dma_channels', [])
        lns = owner_lines.get((col, row), [])
        ranges, code, code_lines = code_for(lns) if lns else ([], '', [])

        # Filtered, rename-robust mapping: attach directly-implementing lines to
        # each channel and aggregate a per-tile "relevant only" view.
        line_kinds = {}
        line_bd = {}
        line_note = {}
        for c in channels:
            key = (col, row, c['direction'], c['channel'])
            entries = sorted(channel_map.get(key, []), key=lambda e: e['line'])
            c['host_lines'] = entries
            # Channel-scoped full block (contiguous ops + enclosing loop context
            # + arg-def trace-back lines), plus resolved-value params for inline
            # annotation in the "Full block" sub-tab.
            c['low_level'] = channel_full_block(host_lines, entries, cmap,
                                                var_def, var2loc)
            c['middle_ir'] = (slicer.channel_slice(col, row, c['direction'],
                                                    c['channel'])
                              if slicer else mid_fallback)
            fb = balance_by_flow.get(c.get('flow_index'))
            if fb is not None:
                c['flow_balance'] = {
                    'flow_index': fb['flow_index'],
                    'pattern': fb['pattern'],
                    'supply_per_round': fb['supply_per_round'],
                    'demand_per_round': fb['demand_per_round'],
                    'balanced': fb['balanced'],
                    'note': fb['note'],
                }
            for e in entries:
                line_kinds.setdefault(e['line'], set()).add(e['kind'])
                if e.get('bd_comment'):
                    line_bd[e['line']] = e['bd_comment']
                if e.get('note'):
                    line_note[e['line']] = e['note']
        relevant_lines = sorted(line_kinds)
        relevant_detail = []
        for n in relevant_lines:
            d = {'line': n, 'kinds': sorted(line_kinds[n]), 'code': host_lines[n - 1].strip()}
            if n in line_bd:
                d['bd_comment'] = line_bd[n]
            if n in line_note:
                d['note'] = line_note[n]
            relevant_detail.append(d)
        relevant_code = '\n'.join(
            'L%d: %s' % (n, host_lines[n - 1].strip()) for n in relevant_lines)

        t_kernel_view = _tile_kernel_view(t.get('kernel_cc')) or kernel_view
        t_bcf_view    = _tile_bcf_view(t.get('bcf')) or bcf_view
        t_win_base    = t.get('win_base', prov.get('win_base', WIN_BASE))

        # Kernel channel<->argument correlation (core tiles only). None for
        # shim/other tiles or when kernel.cc is absent.
        kernel_match = (match_channels_to_kernel(channels, t_kernel_view, t_bcf_view,
                                                 host_lines, var_def,
                                                 win_base=t_win_base)
                        if ttype == 'core' and t_kernel_view else None)

        tile_out = {
            'loc': [col, row],
            'type': ttype,
            'high_level': {
                'role': tile_role(ttype, channels),
                'kernel': kernel_for_tile(prov, col, row),
                'summary': build_summary(channels),
                'contracts': [c.get('contract') for c in channels if c.get('contract')],
                'kernel_match': kernel_match,
            },
            'low_level': {
                'ranges': ranges,
                'line_start': ranges[0][0] if ranges else None,
                'line_end': ranges[-1][1] if ranges else None,
                'code': code,
                'code_lines': code_lines,
            },
            'middle_ir': (slicer.tile_slice(col, row) if slicer
                          else mid_fallback),
            'relevant_lines': relevant_lines,
            'relevant_detail': relevant_detail,
            'relevant_code': relevant_code,
            'dma_channels': channels,
        }
        if ttype == 'core':
            tk = _tile_kernel_view(t.get('kernel_cc'))
            tb = _tile_bcf_view(t.get('bcf'))
            if tk is not None:
                tile_out['kernel'] = tk
            if tb is not None:
                tile_out['bcf'] = tb
        tiles_out.append(tile_out)

    host_mapped = any(t['relevant_lines'] or t['low_level']['ranges']
                      for t in tiles_out)
    kernel_code = any(t.get('kernel') or t.get('bcf') for t in tiles_out) \
        or bool(kernel_view) or bool(bcf_view)

    # global (non-tile) lines: kernel group load/launch, final wait, dbg snapshot
    glns = owner_lines.get('__global__', [])
    granges, gcode, _ = code_for(glns) if glns else ([], '', [])

    view = {
        'capabilities': {
            'host_lines': bool(host_mapped),
            'ir': slicer is not None,
            'kernel_code': bool(kernel_code),
        },
        'source': {
            'host_cc': os.path.abspath(host_path),
            'provenance': os.path.abspath(prov_path),
            'function': 'host_canonicalized',
            'function_lines': [fstart + 1, fend + 1],
        },
        'grid': {
            'cols': (max(cols) + 1) if cols else 0,
            'rows': (max(rows) + 1) if rows else 0,
            'col_list': cols,
            'row_list': rows,
            'shim_rows': shim_rows,
            'core_rows': core_rows,
            'device_core_min_row': _AIE_DEVICE_CORE_MIN_ROW,
            # Partition origin (absolute physical start column) from the
            # provenance map; phys_col = col + startcol. None = no partition.
            'startcol': prov.get('startcol'),
        },
        'module_attrs': prov.get('module_attrs', []),
        'buffers': [
            {'arg': 'v2', 'role': 'aux'},
            {'arg': 'v3', 'role': 'input (A)'},
            {'arg': 'v4', 'role': 'output (C)'},
        ],
        'global': {
            'ranges': granges,
            'code': gcode,
            'note': 'kernel group load/launch, outer wait, debug snapshot',
        },
        'tiles': tiles_out,
        'kernel': kernel_view,
        'bcf': bcf_view,
        'invariant_checks': prov.get('invariant_checks', []),
        'flow_summary': prov.get('flow_summary', []),
        'supply_demand': supply_demand,
        'comm_paths': _load_comm_paths(workdir),
        'dfschedule_ir': {
            'name': DFSCHED_IR_NAME,
            'path': os.path.abspath(ir_path) if ir_path else None,
            'text': ir_text or '',
        },
    }
    return view


# The page is assembled from two assets rather than one 9,000-line string
# literal: assets/schedule_view.html (shell + CSS) and assets/schedule_view.js
# (the browser app). HTML_TEMPLATE stays a module attribute because
# streamswitch_crossref.extract_js_function() and several tests read it
# directly, and render_html() must keep emitting one self-contained file.
_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_JS_PLACEHOLDER = "@@JS@@\n"


def _load_template():
    with open(os.path.join(_ASSETS, "schedule_view.html")) as f:
        shell = f.read()
    with open(os.path.join(_ASSETS, "schedule_view.js")) as f:
        script = f.read()
    if _JS_PLACEHOLDER not in shell:
        raise RuntimeError(
            "assets/schedule_view.html lost its %s marker" % _JS_PLACEHOLDER.strip())
    return shell.replace(_JS_PLACEHOLDER, script)


HTML_TEMPLATE = _load_template()


_AIEDBG_DEVICE_FALLBACK = ("pal", "vck190", "vek280", "vek385")


def _aiedbg_devices():
    """Board options for the dropdown, taken from aiedbg's own device table.

    These values ARE the `aiedbg -d` names, so the UI selection and the debug
    device can no longer drift apart. Falls back to a fixed tuple when aiedbg
    is not importable (static host_schedule.html generation)."""
    try:
        from aiedbg.device.config import DEVICE_CONFIGS
        return sorted(DEVICE_CONFIGS)
    except Exception:
        return list(_AIEDBG_DEVICE_FALLBACK)


# ─────────────────────────────────────────────────────────────────────────────
# Per-tile / per-channel code-piece cache
# ─────────────────────────────────────────────────────────────────────────────
# For local-LLM cooperation we materialize the host.cc code that implements each
# tile and each DMA channel into standalone files under ./debugcache/code/. Each
# tile/channel in the view gets a `code_file` (absolute path) so the browser can
# (a) show the code-piece path at the top of the file frame and (b) auto-tell the
# LLM "the related code is <path>" on click.

def _tile_cache_content(t):
    col, row = t['loc']
    hl = t.get('high_level', {}) or {}
    lo = t.get('low_level', {}) or {}
    out = ['// AIE Schedule debug code piece',
           '// Tile (%d,%d)  type=%s' % (col, row, t.get('type'))]
    if hl.get('role'):
        out.append('// role: %s' % hl['role'])
    if hl.get('kernel'):
        out.append('// kernel: %s' % hl['kernel'])
    for s in hl.get('summary', []) or []:
        out.append('//   transfer: %s' % s)
    seen_fb = set()
    for c in t.get('dma_channels', []) or []:
        fb = c.get('flow_balance')
        if not fb or fb['flow_index'] in seen_fb:
            continue
        seen_fb.add(fb['flow_index'])
        if fb.get('balanced') is False:
            verd = 'OVER-SUPPLY' if (fb['supply_per_round'] or 0) > (fb['demand_per_round'] or 0) else 'UNDER-SUPPLY'
        elif fb.get('balanced') is True:
            verd = 'balanced'
        else:
            verd = 'unchecked'
        out.append('//   supply/demand flow %s (%s): %s  supply=%s demand=%s'
                   % (fb['flow_index'], fb['pattern'], verd,
                      fb['supply_per_round'], fb['demand_per_round']))
    km = hl.get('kernel_match')
    if km and km.get('matches'):
        out.append('// channel <-> kernel argument (by BD buffer address):')
        for m in km['matches']:
            adr = '/'.join(m.get('addrs_hex') or []) or '-'
            bsy = '/'.join(m.get('bcf_syms') or []) or '-'
            out.append('//   %s%s -> window %s arg %s  [bd %s = %s] via %s'
                       % (m.get('direction'), m.get('channel'),
                          m.get('window'),
                          ('arg%s' % m['arg']) if m.get('arg') is not None else '-',
                          adr, bsy, m.get('method')))
    rngs = lo.get('ranges') or []
    if rngs:
        out.append('// host.cc lines %s-%s (%d range(s))'
                   % (lo.get('line_start'), lo.get('line_end'), len(rngs)))
    out.append('')
    code_lines = lo.get('code_lines') or []
    if not code_lines:
        out.append('// (no attributed host.cc lines for this tile)')
    for rec in code_lines:
        out.append('/* L%-5d */ %s' % (rec['line'], rec['code']))
    return '\n'.join(out) + '\n'


def _channel_cache_content(t, c):
    col, row = t['loc']
    d, ch = c['direction'], c['channel']
    out = ['// AIE Schedule debug code piece',
           '// Tile (%d,%d) channel %s%s (flow %s)'
           % (col, row, d, ch, c.get('flow_index'))]
    if c.get('contract'):
        out.append('// contract: %s' % c['contract'])
    fb = c.get('flow_balance')
    if fb:
        if fb.get('balanced') is False:
            verd = 'OVER-SUPPLY' if (fb['supply_per_round'] or 0) > (fb['demand_per_round'] or 0) else 'UNDER-SUPPLY'
        elif fb.get('balanced') is True:
            verd = 'balanced'
        else:
            verd = 'unchecked'
        out.append('// supply/demand (%s): %s  supply=%s demand=%s  [%s]'
                   % (fb['pattern'], verd, fb['supply_per_round'],
                      fb['demand_per_round'], fb['note']))
    out.append('')
    entries = sorted(c.get('host_lines', []) or [], key=lambda e: e['line'])
    if not entries:
        out.append('// (no relevant host.cc lines for this channel)')
    for e in entries:
        if e.get('bd_comment'):
            out.append(e['bd_comment'])
        if e.get('note'):
            out.append('// %s' % e['note'])
        out.append('/* L%-5d %s */ %s' % (e['line'], e.get('kind', ''), e['code']))
    return '\n'.join(out) + '\n'


def write_code_cache(view, cache_dir=None, workdir=None):
    """Write one code-piece file per tile and per channel; annotate the view
    with absolute `code_file` paths. Returns (cache_dir_abs, file_count).

    Defaults to <workdir>/debugcache/code so each app owns its pieces. A
    CWD-relative default would make two apps generated from the same directory
    overwrite each other, and the paths are handed to the LLM to read."""
    if cache_dir is None:
        base = workdir if workdir else '.'
        cache_dir = os.path.join(base, 'debugcache', 'code')
    cache_dir = os.path.abspath(cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    count = 0
    for t in view.get('tiles', []):
        col, row = t['loc']
        tpath = os.path.join(cache_dir, 'tile_c%d_r%d.cc' % (col, row))
        with open(tpath, 'w') as f:
            f.write(_tile_cache_content(t))
        t['code_file'] = tpath
        count += 1
        for c in t.get('dma_channels', []) or []:
            cpath = os.path.join(
                cache_dir,
                'tile_c%d_r%d_%s%s.cc' % (col, row, c['direction'].lower(),
                                          c['channel']))
            with open(cpath, 'w') as f:
                f.write(_channel_cache_content(t, c))
            c['code_file'] = cpath
            count += 1
    return cache_dir, count


def _aiegdb_spec_json():
    """The aiegdb command grammar, baked into the page as the autocomplete's
    offline fallback. The daemon serves a live copy at /aiegdb/spec; the
    standalone host_schedule.html has no daemon, so it needs this. Importing
    aiegdb must never be fatal — the viewer is useful without a console."""
    try:
        from aiedbg.debugui import aiegdb
        return json.dumps(aiegdb.command_spec(), indent=None)
    except Exception:
        return 'null'


def render_html(view):
    """Return the full UI page with `view` injected. Used both to write the
    standalone file and to serve a selected app live from
    schedule_debug_server."""
    data_json = json.dumps(view, indent=None)
    html = HTML_TEMPLATE.replace('/*__DATA__*/ null', data_json)
    html = html.replace('/*__GDBSPEC__*/ null', _aiegdb_spec_json())
    opts = "".join('          <option value="%s">%s</option>\n' % (d, d)
                   for d in _aiedbg_devices())
    # `simulator` is baked in beside the boards rather than appended by
    # /devices, so it is present in the static page and before the daemon
    # answers. Whether it can RUN is a separate question /devices answers by
    # relabelling this option; an option that only appears when it happens to
    # be buildable reads as a UI that cannot simulate at all.
    opts += '          <option value="simulator">simulator</option>\n'
    return html.replace('<!--__DEVICE_OPTIONS__-->', opts)


def write_html(view, out_path):
    with open(out_path, 'w') as f:
        f.write(render_html(view))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='aiedbg-view',
        description='Render a provenance bundle into schedule_view.json, '
                    'host_schedule.html and debugcache/code/.')
    ap.add_argument('workdir', nargs='?', default='aout/worklocal',
                    help='bundle dir holding dfscheduleprovenancemap.json '
                         '(default: aout/worklocal)')
    ap.add_argument('--json-only', action='store_true',
                    help='write schedule_view.json only, not host_schedule.html')
    a = ap.parse_args(argv)
    workdir, json_only = a.workdir, a.json_only
    view = build_view(workdir)
    # Materialize per-tile/channel code pieces (annotates view with code_file
    # paths) BEFORE serializing so both the JSON and the embedded HTML DATA carry
    # the paths for the file-frame header + LLM auto-notify.
    cache_dir, ncode = write_code_cache(view, workdir=workdir)
    json_out = os.path.join(workdir, 'schedule_view.json')
    with open(json_out, 'w') as f:
        json.dump(view, f, indent=2)
    ntiles = len(view['tiles'])
    covered = sum(len(t['low_level']['ranges']) for t in view['tiles'])
    print('wrote %s (%d tiles, %d line-ranges attributed)' % (json_out, ntiles, covered))
    if not json_only:
        html_out = os.path.join(workdir, 'host_schedule.html')
        write_html(view, html_out)
        print('wrote %s' % html_out)
    print('wrote %d code pieces to %s' % (ncode, cache_dir))


if __name__ == '__main__':
    main()
