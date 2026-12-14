"""Live stream-switch scan: decode, and diff against the routing map.

The round-trip test is the load-bearing one: it encodes the fixture's real
routing.cc into a register image, decodes it back through the same aiediag
helpers the board path uses, and asserts the result matches the provenance map
tile for tile.  If the register layout, the packet-master field split or the
arbiter/msel pairing were wrong, that test fails.
"""

import os
import sys

import pytest

from aiedbg.debugui import aiediag
from aiedbg.debugui import schedule_view as sv
from aiedbg.debugui import streamswitch_crossref as sx
from aiedbg.debugui import switch_scan as ss

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "streamswitch",
                       "tiling")

# aiedbg mem read caps a request at 256 words.
AIEDBG_MAX_WORDS = 256


# ── register block geometry ──────────────────────────────────────────────────

@pytest.mark.parametrize("tile_type", ["core", "shim", "memtile"])
def test_block_fits_one_aiedbg_request(tile_type):
    base, nwords = ss.block_span(tile_type)
    assert base == aiediag.STRM_SW_BASE[tile_type]["master"]
    assert 0 < nwords <= AIEDBG_MAX_WORDS


@pytest.mark.parametrize("tile_type", ["core", "shim", "memtile"])
def test_block_covers_every_register(tile_type):
    base, nwords = ss.block_span(tile_type)
    end = base + nwords * 4
    n_m = len(aiediag.STRM_SW_MASTER_PORTS[tile_type])
    n_s = len(aiediag.STRM_SW_SLAVE_PORTS[tile_type])
    assert aiediag.strm_master_off(tile_type, n_m - 1) < end
    assert aiediag.strm_slave_off(tile_type, n_s - 1) < end
    assert aiediag.strm_slot_off(tile_type, n_s - 1, 3) < end


def test_reader_from_words_maps_offsets():
    base, nwords = ss.block_span("core")
    words = list(range(nwords))
    read = ss.reader_from_words("core", words)
    assert read(base) == 0
    assert read(base + 4) == 1
    assert read(aiediag.strm_slave_off("core", 0)) == \
        (aiediag.strm_slave_off("core", 0) - base) // 4
    assert read(base - 4) is None
    assert read(base + nwords * 4) is None


# ── decode ───────────────────────────────────────────────────────────────────

def test_packet_master_config_is_arbiter_and_mselen():
    """xaie_ss.c:45-48 — arbiter[2:0], msel_en[6:3]. Not a slave index."""
    raw = 0x80000000 | 0x40000000 | (0xA << 3) | 0x5
    dec = aiediag.decode_strm_master(raw)
    assert dec["packet"] and dec["enable"]
    assert dec["arbiter"] == 0x5
    assert dec["msel_en"] == 0xA
    assert dec["slave_idx"] is None


def test_circuit_master_config_is_a_slave_index():
    dec = aiediag.decode_strm_master(0x80000000 | 7)
    assert not dec["packet"]
    assert dec["slave_idx"] == 7
    assert dec["arbiter"] is None and dec["msel_en"] is None


def _core_regs(masters=(), slaves=(), slots=()):
    """masters: (mdir,midx,slave_phys) | slaves: (sdir,sidx,packet) |
    slots: (sdir,sidx,slot,pktid,mask,msel,arbiter)"""
    regs = {}
    for mdir, midx, src in masters:
        i = aiediag.STRM_SW_MASTER_PORTS["core"].index((mdir, midx))
        regs[aiediag.strm_master_off("core", i)] = 0x80000000 | src
    for sdir, sidx, pkt in slaves:
        i = aiediag.STRM_SW_SLAVE_PORTS["core"].index((sdir, sidx))
        regs[aiediag.strm_slave_off("core", i)] = \
            0x80000000 | (0x40000000 if pkt else 0)
    for sdir, sidx, slot, pktid, mask, msel, arb in slots:
        i = aiediag.STRM_SW_SLAVE_PORTS["core"].index((sdir, sidx))
        regs[aiediag.strm_slot_off("core", i, slot)] = \
            (pktid << 24) | (mask << 16) | (1 << 8) | (msel << 4) | arb
    return regs


def test_live_records_circuit_connection():
    src = aiediag.STRM_SW_SLAVE_PORTS["core"].index(("SOUTH", 0))
    decoded = aiediag.read_switch(
        "core", lambda off: _core_regs(masters=[("NORTH", 0, src)],
                                       slaves=[("SOUTH", 0, False)]).get(off, 0))
    cct, pkt, mst = ss.live_records("core", 0, 3, decoded)
    assert cct == {sx.Cct(0, 3, "SOUTH", 0, "NORTH", 0)}
    assert not pkt and not mst


def test_live_records_packet_route_pairs_on_arbiter_and_msel():
    regs = _core_regs(slaves=[("DMA", 0, True)],
                      slots=[("DMA", 0, 0, 3, 0x1F, 1, 0)])
    # master with arbiter 0 and msel_en bit1 set -> takes the slot on msel 1
    i = aiediag.STRM_SW_MASTER_PORTS["core"].index(("EAST", 1))
    regs[aiediag.strm_master_off("core", i)] = 0x80000000 | 0x40000000 | (2 << 3)
    # right arbiter, wrong msel line -> must not pair
    j = aiediag.STRM_SW_MASTER_PORTS["core"].index(("WEST", 1))
    regs[aiediag.strm_master_off("core", j)] = 0x80000000 | 0x40000000 | (1 << 3)

    decoded = aiediag.read_switch("core", lambda off: regs.get(off, 0))
    _, pkt, mst = ss.live_records("core", 0, 3, decoded)
    assert pkt == {sx.Pkt(0, 3, "DMA", 0, "EAST", 1, 3, 0x1F)}
    assert {(m.mdir, m.midx) for m in mst} == {("EAST", 1), ("WEST", 1)}


# ── round-trip against the real fixture ──────────────────────────────────────

def _tile_type(row, core_min=3):
    return "shim" if row == 0 else ("core" if row >= core_min else "memtile")


def _encode_source(cfg):
    """The fixture's routing.cc as a per-tile register image."""
    regs = {}

    def put(col, row, off, val):
        regs.setdefault((col, row), {})[off] = val

    for c in cfg.cct:
        t = _tile_type(c.row)
        mi = aiediag.STRM_SW_MASTER_PORTS[t].index((c.mdir, c.midx))
        si = aiediag.STRM_SW_SLAVE_PORTS[t].index((c.sdir, c.sidx))
        put(c.col, c.row, aiediag.strm_master_off(t, mi), 0x80000000 | si)
        put(c.col, c.row, aiediag.strm_slave_off(t, si), 0x80000000)
    for m in cfg.mst:
        t = _tile_type(m.row)
        mi = aiediag.STRM_SW_MASTER_PORTS[t].index((m.mdir, m.midx))
        drop = 0x80 if (m.col, m.row, m.mdir, m.midx) in cfg.drop_header else 0
        put(m.col, m.row, aiediag.strm_master_off(t, mi),
            0x80000000 | 0x40000000 | drop
            | ((m.msel_en & 0xF) << 3) | (m.arbiter & 0x7))
    for s in cfg.slots:
        t = _tile_type(s.row)
        si = aiediag.STRM_SW_SLAVE_PORTS[t].index((s.sdir, s.sidx))
        put(s.col, s.row, aiediag.strm_slave_off(t, si), 0x80000000 | 0x40000000)
        put(s.col, s.row, aiediag.strm_slot_off(t, si, s.slot),
            (s.pktid << 24) | (s.mask << 16) | (1 << 8) | (s.msel << 4) | s.arbiter)
    return regs


@pytest.fixture(scope="module")
def image():
    if not os.path.isdir(FIXTURE):
        pytest.skip("fixture missing")
    cfg = sx.parse_source(FIXTURE)
    return cfg, _encode_source(cfg), sv._load_comm_paths(FIXTURE)


def _scan_all(regs, comm_paths):
    def reg_read(phys_col, row, off):
        return regs.get((phys_col, row), {}).get(off, 0)
    return {(col, row): ss.scan_tile(_tile_type(row), col, row, col,
                                     comm_paths, reg_read_fn=reg_read)
            for col, row in sorted(regs)}


def test_hardware_image_matches_the_routing_map(image):
    """Every tile the source programs must verify against the provenance map."""
    _, regs, comm_paths = image
    results = _scan_all(regs, comm_paths)
    assert len(results) == 28
    bad = {k: v for k, v in results.items() if v["state"] != ss.OK}
    assert not bad, "tiles that did not verify: %s" % bad


def test_disabled_master_is_reported_missing(image):
    """A connection the routing map claims but the registers do not have."""
    cfg, regs, comm_paths = image
    tile = (0, 3)
    victim = next(c for c in sorted(cfg.cct)
                  if (c.col, c.row) == tile and c.mdir == "NORTH")
    mi = aiediag.STRM_SW_MASTER_PORTS["core"].index((victim.mdir, victim.midx))
    hacked = {k: dict(v) for k, v in regs.items()}
    hacked[tile][aiediag.strm_master_off("core", mi)] = 0

    res = _scan_all(hacked, comm_paths)[tile]
    assert res["state"] == ss.MISMATCH
    assert {"kind": "CCT",
            "slave": "%s:%s" % (victim.sdir, victim.sidx),
            "master": "%s:%s" % (victim.mdir, victim.midx)} in res["missing"]
    assert not res["unexpected"]


def test_stray_hardware_connection_is_reported_unexpected(image):
    """Programmed in hardware, accounted for by no flow — e.g. left over from
    a previous design still resident on the board."""
    _, regs, comm_paths = image
    tile = (0, 3)
    hacked = {k: dict(v) for k, v in regs.items()}
    mi = aiediag.STRM_SW_MASTER_PORTS["core"].index(("WEST", 3))
    si = aiediag.STRM_SW_SLAVE_PORTS["core"].index(("SOUTH", 0))
    hacked[tile][aiediag.strm_master_off("core", mi)] = 0x80000000 | si

    res = _scan_all(hacked, comm_paths)[tile]
    assert res["state"] == ss.MISMATCH
    assert {"kind": "CCT", "slave": "SOUTH:0", "master": "WEST:3"} \
        in res["unexpected"]
    assert not res["missing"]


def test_unreadable_tile_is_unreachable(image):
    _, _, comm_paths = image
    res = ss.scan_tile("core", 0, 3, 0, comm_paths,
                       reg_read_fn=lambda *a: None)
    # Every port read failing is a read failure, not an idle switch.
    assert res["state"] == ss.UNREACHABLE
    assert not res["missing"] and not res["unexpected"]


def test_block_read_path_matches_per_register_path(image):
    """The board path reads one block; both must decode identically."""
    _, regs, _ = image
    tile = (0, 3)
    base, nwords = ss.block_span("core")
    words = [regs[tile].get(base + 4 * i, 0) for i in range(nwords)]

    by_block = aiediag.read_switch("core", ss.reader_from_words("core", words))
    by_reg = aiediag.read_switch("core", lambda off: regs[tile].get(off, 0))
    assert ss.live_records("core", 0, 3, by_block) == \
        ss.live_records("core", 0, 3, by_reg)


# ── the daemon endpoint ──────────────────────────────────────────────────────

class _FakeState(object):
    """Only what grid_switch touches."""

    def __init__(self, comm_paths, regs):
        self._comm_paths = comm_paths
        self._regs = regs
        self.startcol = 0
        self.target = None

    def tiles(self):
        return [{"loc": [c, r], "type": _tile_type(r)} for c, r in self._regs]

    def comm_paths(self):
        return self._comm_paths

    def grid_info(self):
        return {"device_core_min_row": 3}


def test_grid_switch_reports_every_tile(image):
    from aiedbg.debugui import schedule_debug_server as sds

    _, regs, comm_paths = image
    st = _FakeState(comm_paths, regs)

    def reg_read(phys_col, row, off):
        return regs.get((phys_col, row), {}).get(off, 0)

    res = sds.grid_switch(st, reg_read_fn=reg_read)
    assert res["what"] == "switch"
    assert res["mismatch_tiles"] == 0
    assert len(res["cells"]) == 28
    assert all(c["state"] == ss.OK for c in res["cells"].values())
    assert all("type" in c and "phys_col" in c for c in res["cells"].values())


def test_grid_switch_counts_mismatched_tiles(image):
    from aiedbg.debugui import schedule_debug_server as sds

    _, regs, comm_paths = image
    hacked = {k: dict(v) for k, v in regs.items()}
    mi = aiediag.STRM_SW_MASTER_PORTS["core"].index(("NORTH", 0))
    hacked[(0, 3)][aiediag.strm_master_off("core", mi)] = 0
    st = _FakeState(comm_paths, hacked)

    res = sds.grid_switch(
        st, reg_read_fn=lambda c, r, off: hacked.get((c, r), {}).get(off, 0))
    assert res["mismatch_tiles"] == 1


def test_scan_grid_summarizes_programmed_tiles(image):
    _, regs, _ = image

    def mem_read_fn(phys_col, row, addr, nwords):
        base, _ = ss.block_span(_tile_type(row))
        words = []
        for i in range(nwords):
            words.append(regs.get((phys_col, row), {}).get(base + 4 * i, 0))
        return words

    payload = ss.scan_grid(mem_read_fn, 4, 7, device_type="pal")
    assert payload["command"] == "scan switch"
    assert payload["tiles_total"] == 28
    assert payload["programmed"] > 0
    assert payload["unreachable"] == 0
    prog = [t for t in payload["tiles"] if t["state"] == "programmed"]
    assert prog and prog[0]["connections"]
