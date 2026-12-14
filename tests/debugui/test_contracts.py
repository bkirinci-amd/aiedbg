"""Contract checks: kernel window counts, flow coverage, BD and shim-mux conformance."""

from aiedbg.debugui import contracts as C
from aiedbg.debugui.kernel_fires import count_window_acquires

KERNEL = """
void k(input_window_int8 *a, output_window_int8 *c) {
    const int rounds = 4;
    const int inner = 2;
#ifndef SKIP
    for (int r = 0; r < rounds; r++) {
        for (int i = 0; i < inner; i++) {
            int8_t *p = acquire_input_window(a);
            release_input_window(a);
        }
        if (rounds > 2) {
            int8_t *q = acquire_output_window(c);
            release_output_window(c);
        }
    }
#endif
}
"""


def test_window_counts_multiply_constant_trips():
    assert count_window_acquires(KERNEL, ['a', 'c']) == {'a': 8, 'c': 4}


def test_window_counts_honor_conditional_compilation():
    assert count_window_acquires(KERNEL, ['a', 'c'], {'SKIP': '1'}) == {'a': 0, 'c': 0}


def test_unbounded_loop_leaves_count_unknown():
    src = 'void k(input_window_int8 *a) { while (go()) { acquire_input_window(a); } }'
    assert count_window_acquires(src, ['a']) == {'a': None}


def _chan(loc, d, ch, flow, blk, fires, src, ttype=None, chain=None):
    return {'loc': list(loc), 'type': ttype or ('shim' if loc[1] == 0 else 'core'), 'dir': d,
            'ch': ch, 'flow': flow, 'chain': chain or [], 'starts': [], 'ooo': False,
            'bytes_per_fire': blk, 'fires': fires, 'fires_from': src, 'window': None}


def _bundle(chs, comm_paths=(), rprov=None):
    b = {'dir': 'x', 'dfs': {}, 'view': {'comm_paths': list(comm_paths)}, 'kernel': None,
         'startcol': 0, 'aie': '2ps', 'rprov': rprov or {}}
    b['_channels'] = {(c['loc'][0], c['loc'][1], c['dir'], c['ch']): c for c in chs}
    return b


def test_multicast_with_smaller_windows_is_consistent():
    chs = [_chan((0, 0), 'MM2S', 0, 1, 4096, 16, 'host start')] + \
          [_chan((0, r), 'S2MM', 1, 1, 1024, 64, 'kernel window b') for r in (3, 4, 5, 6)]
    assert C.check_a(_bundle(chs)) == []


def test_gather_receiver_covering_half_is_reported_with_both_sides():
    chs = [_chan((c, 3), 'MM2S', 0, 5, 256, 16, 'kernel window c') for c in range(4)] + \
          [_chan((3, 0), 'S2MM', 0, 5, 256, 32, 'host start')]
    fs = [f for f in C.check_a(_bundle(chs)) if f['kind'] == 'fires']
    assert len(fs) == 1
    assert 'takes 32 x 256 B (host start)' in fs[0]['msg']
    assert 'send 16 x 256 B (kernel window c)' in fs[0]['msg']


def test_bd_conformance_reports_changed_fields():
    bd = {'bd_id': 0, 'len': 1024, 'next_bd': 1, 'enable_packet': False,
          'acquire_lock': [{'id': 2, 'val': -1}], 'release_lock': [{'id': 3, 'val': 1}]}
    c = _chan((0, 3), 'S2MM', 1, 0, 1024, 64, 'kernel', chain=[bd])
    words = [0] * 128
    words[0] = 512 // 4                                      # length in words
    words[5] = (1 << 27) | (1 << 26) | (1 << 25) | (3 << 13) | (1 << 18) | 2 | (0x7F << 5) | (1 << 12)
    fs = C._check_bds(c, {'bd': words})
    assert len(fs) == 1 and fs[0]['fields'] == ['len']


def test_shim_mux_missing_and_unexpected():
    rprov = {'routing_groups': [{'connections': [
        {'kind': 'shim_ext_to_aie', 'tile': {'col': 0, 'row': 0}, 'port': {'dir': 'SOUTH', 'idx': 3}}]}]}
    b = _bundle([], rprov=rprov)
    ok = {'tiles': {'0,0': {'type': 'shim', 'muxdemux': [1 << 10, 0]}}}
    assert C._check_shim_muxes(b, ok) == []
    wrong = {'tiles': {'0,0': {'type': 'shim', 'muxdemux': [1 << 14, 0]}}}
    kinds = sorted(f['kind'] for f in C._check_shim_muxes(b, wrong))
    assert kinds == ['route-missing', 'route-unexpected']
