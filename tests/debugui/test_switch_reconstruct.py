"""Rebuilding routing from stream-switch registers, with no provenance map.

Three round trips carry this module, all run against a register image encoded
from the fixture's own routing.cc:

  registers -> flows            must reproduce the static comm_paths' edges
  flows -> map -> scan_tile     the production diff must come back clean
  flows -> map -> _load_comm_paths   the artifact must survive being reloaded

The third is the fragile one: `routing_edges_for_flow` splits a group at the
shim_aie_to_ext marker and stitches the packet-to-circuit junction off the
first circuit_connect after it, so a correct set of connections emitted in the
wrong order silently loses edges.
"""

import json
import os
import shutil
import sys
import tempfile

import pytest

from aiedbg.debugui import aiediag
from aiedbg.debugui import schedule_view as sv
from aiedbg.debugui import streamswitch_crossref as sx
from aiedbg.debugui import switch_reconstruct as sr
from aiedbg.debugui import switch_scan as ss

from test_switch_scan import _encode_source, _tile_type

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "streamswitch")


def _image(name):
    d = os.path.join(FIXTURES, name)
    if not os.path.isdir(d):
        pytest.skip("fixture missing: %s" % name)
    cfg = sx.parse_source(d)
    regs = _encode_source(cfg)
    switches = {}
    for cr in regs:
        t = _tile_type(cr[1])
        switches[cr] = (t, aiediag.read_switch(
            t, lambda off, k=cr: regs[k].get(off, 0)))
    return d, regs, switches


@pytest.fixture(scope="module")
def tiling():
    return _image("tiling")


@pytest.fixture(scope="module")
def rawxaie():
    return _image("rawxaie")


def _edge_sets(flows):
    return sorted(tuple(sorted(f["edges"])) for f in flows)


def _static_edge_sets(paths):
    return sorted(tuple(sorted((tuple(a), tuple(b)) for a, b in p["edges"]))
                  for p in paths)


# ── flow recovery ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,n_flows", [("tiling", 12), ("rawxaie", 2)])
def test_reconstructs_the_static_flow_set(name, n_flows, request):
    """The load-bearing test: registers alone reproduce the compiler's map."""
    workdir, _, switches = request.getfixturevalue(name)
    flows = sr.discover_flows(switches)
    static = sv._load_comm_paths(workdir)
    assert len(flows) == n_flows
    assert _edge_sets(flows) == _static_edge_sets(static)


def test_multicast_is_one_flow_not_one_per_leaf(tiling):
    """A shim broadcasting to four cores is one push flow with four DMA taps."""
    _, _, switches = tiling
    flows = sr.discover_flows(switches)
    bcast = [f for f in flows
             if f["direction"] == "push" and f["shim"] == (0, 0)]
    assert len(bcast) == 2                      # SOUTH3 and SOUTH7
    taps = [f for f in bcast if len(f["dma_tiles"]) == 4]
    assert taps, "multicast collapsed into per-leaf flows"


def test_gather_fan_in_is_one_flow(tiling):
    """Four DMA sources arbitrating onto one shim egress are one pull flow."""
    _, _, switches = tiling
    pulls = [f for f in sr.discover_flows(switches) if f["direction"] == "pull"]
    assert len(pulls) == 4
    assert all(len(f["sources"]) == 4 for f in pulls)


def test_direction_from_the_shim_end(tiling):
    _, _, switches = tiling
    flows = sr.discover_flows(switches)
    assert sum(f["direction"] == "push" for f in flows) == 8
    assert sum(f["direction"] == "pull" for f in flows) == 4
    # prod_* is the shim tile in both directions.
    for p in sr.to_comm_paths(flows):
        assert p["prod_row"] == 0


def test_ids_are_stable_across_rescans(tiling):
    """Same registers, same ids -- including under a different dict order."""
    _, _, switches = tiling
    a = sr.discover_flows(switches)
    b = sr.discover_flows(dict(reversed(list(switches.items()))))
    assert [f["id"] for f in a] == [f["id"] for f in b]
    assert [f["flow_index"] for f in a] == [f["flow_index"] for f in b]


# ── round trips ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["tiling", "rawxaie"])
def test_production_diff_verifies_against_reconstructed_map(name, request):
    """scan_tile against the map we just built must find nothing wrong: the
    emission is a true inverse of expected_records, not merely plausible."""
    _, regs, switches = request.getfixturevalue(name)
    paths = sr.to_comm_paths(sr.discover_flows(switches))

    def read(phys_col, row, off):
        return regs.get((phys_col, row), {}).get(off, 0)

    bad = {}
    for (col, row), (ttype, _) in switches.items():
        res = ss.scan_tile(ttype, col, row, col, paths, reg_read_fn=read)
        if res["state"] != ss.OK:
            bad[(col, row)] = res
    assert not bad, "tiles that did not verify: %s" % bad


@pytest.mark.parametrize("name", ["tiling", "rawxaie"])
def test_routing_map_survives_being_reloaded(name, request):
    """The downloaded artifact has to rebuild the same edges when read back,
    which pins the connection ordering rules in _connections()."""
    workdir, _, switches = request.getfixturevalue(name)
    static = sv._load_comm_paths(workdir)
    flows = sr.reconcile(sr.discover_flows(switches), static)

    tmp = tempfile.mkdtemp()
    try:
        for extra in ("dmaphopprovenacemap.json", "dfscheduleprovenancemap.json"):
            src = os.path.join(workdir, extra)
            if os.path.exists(src):
                shutil.copy(src, tmp)
        with open(os.path.join(tmp, "routingprovenancemap.json"), "w") as f:
            json.dump(sr.to_routing_groups(flows), f)
        reloaded = sv._load_comm_paths(tmp)
    finally:
        shutil.rmtree(tmp)
    assert _static_edge_sets(reloaded) == _edge_sets(flows)


def test_reconcile_adopts_static_indices_on_an_exact_match(tiling):
    """The browser keys DMA/lock tables off flow_index against the static
    tiles, so a flow that IS the static flow must carry its index."""
    workdir, _, switches = tiling
    static = sv._load_comm_paths(workdir)
    flows = sr.reconcile(sr.discover_flows(switches), static)
    assert all(f.get("reconciled") for f in flows)
    assert sorted(f["id"] for f in flows) == sorted(p["id"] for p in static)


def test_reconcile_leaves_an_unmatched_flow_alone(tiling):
    """A flow the static map does not describe is exactly the case the whole
    feature exists for -- it must keep its own identity, not borrow one."""
    _, _, switches = tiling
    flows = sr.discover_flows(switches)
    before = [(f["id"], f["flow_index"]) for f in flows]
    sr.reconcile(flows, [])
    assert [(f["id"], f["flow_index"]) for f in flows] == before
    assert not any(f.get("reconciled") for f in flows)


# ── partial scans and degenerate switches ────────────────────────────────────

def test_unscanned_tile_splits_a_flow_without_inventing_the_hop(tiling):
    _, _, switches = tiling
    partial = {k: v for k, v in switches.items() if k != (0, 2)}
    flows = sr.discover_flows(partial)
    assert any(f["partial"] for f in flows), "no fragment was marked partial"
    for f in flows:
        assert (0, 2) not in f["tiles"]
        assert all((0, 2) not in e for e in f["edges"])


def test_orphan_packet_master_still_round_trips():
    """A packet master no slot feeds -- the tile handing a packet segment off
    to circuit switching. It drives no edge but its Mst must survive."""
    ttype = "core"
    mi = aiediag.STRM_SW_MASTER_PORTS[ttype].index(("SOUTH", 0))
    si = aiediag.STRM_SW_SLAVE_PORTS[ttype].index(("DMA", 0))
    regs = {aiediag.strm_master_off(ttype, mi): 0x80000000 | 0x40000000,
            aiediag.strm_slave_off(ttype, si): 0x80000000}
    decoded = aiediag.read_switch(ttype, lambda off: regs.get(off, 0))
    _, orphans = sr.intra_edges(ttype, decoded)
    assert ("SOUTH", 0) in orphans


def test_a_cycle_terminates(tiling):
    """Two masters feeding each other must not recurse forever."""
    ttype = "core"
    a, b = (0, 3), (0, 4)
    switches = {}
    for cr, (sdir, mdir) in ((a, ("SOUTH", "NORTH")), (b, ("NORTH", "SOUTH"))):
        mi = aiediag.STRM_SW_MASTER_PORTS[ttype].index((mdir, 0))
        si = aiediag.STRM_SW_SLAVE_PORTS[ttype].index((sdir, 0))
        regs = {aiediag.strm_master_off(ttype, mi): 0x80000000 | si,
                aiediag.strm_slave_off(ttype, si): 0x80000000}
        switches[cr] = (ttype, aiediag.read_switch(
            ttype, lambda off, r=regs: r.get(off, 0)))
    sr.discover_flows(switches)   # must return rather than hang


def test_an_all_zero_grid_discovers_nothing():
    ttype = "core"
    switches = {(0, 3): (ttype, aiediag.read_switch(ttype, lambda off: 0))}
    assert sr.discover_flows(switches) == []


# ── emitted shape ────────────────────────────────────────────────────────────

def test_shim_records_carry_both_spellings(tiling):
    """The GMIO table reads stream_id; the tiling-style consumers read port."""
    _, _, switches = tiling
    shim = [c for p in sr.to_comm_paths(sr.discover_flows(switches))
            for c in p["routing_connections"]
            if c["kind"] in ("shim_ext_to_aie", "shim_aie_to_ext")]
    assert shim
    for c in shim:
        assert c["stream_id"] == c["port"]["idx"]


class _FakeState(object):
    """Everything grid_switch reaches for, including the discovery path."""

    def __init__(self, workdir, comm_paths, regs, tmp):
        self._comm_paths, self._regs = comm_paths, regs
        self.startcol, self.target = 0, None
        self.aie_version, self.workdir = "5", tmp

    def tiles(self):
        return [{"loc": [c, r], "type": _tile_type(r)} for c, r in self._regs]

    def comm_paths(self):
        return self._comm_paths

    def grid_info(self):
        return {"device_core_min_row": 3, "cols": 4, "rows": 7,
                "col_list": [0, 1, 2, 3]}


def test_grid_switch_returns_and_writes_the_dynamic_map(tiling):
    from aiedbg.debugui import schedule_debug_server as sds

    workdir, regs, _ = tiling
    tmp = tempfile.mkdtemp()
    try:
        st = _FakeState(workdir, sv._load_comm_paths(workdir), regs, tmp)
        res = sds.grid_switch(
            st, reg_read_fn=lambda c, r, off: regs.get((c, r), {}).get(off, 0))
        # The existing diff is untouched by the addition.
        assert res["mismatch_tiles"] == 0
        d = res["dynamic"]
        assert "error" not in d, d.get("error")
        assert d["n_flows"] == 12
        assert len(d["comm_paths"]) == 12
        written = os.path.join(tmp, "routingprovenancemap.dynamic.json")
        assert d["path"] == written
        with open(written) as f:
            assert len(json.load(f)["routing_groups"]) == 12
    finally:
        shutil.rmtree(tmp)


def test_switch_tiles_covers_the_memtile_rows_row_list_omits(tiling):
    """grid.row_list skips rows 1-2, which routing crosses. Discovery cannot be
    seeded from the provenance map either, or it only finds what that claims."""
    from aiedbg.debugui import schedule_debug_server as sds

    workdir, regs, _ = tiling
    st = _FakeState(workdir, [], regs, workdir)     # no comm_paths at all
    rows = {row for _, row, _ in sds._switch_tiles(st)}
    assert {1, 2} <= rows
    assert len(sds._switch_tiles(st)) == 28


def test_comm_paths_carry_the_keys_the_renderer_reads(tiling):
    _, _, switches = tiling
    for p in sr.to_comm_paths(sr.discover_flows(switches)):
        for key in ("id", "flow_index", "direction", "prod_col", "prod_row",
                    "tiles", "edges", "dma_tiles", "packet_tiles", "hops",
                    "routing_connections", "stages"):
            assert key in p
        assert p["dynamic"] is True
        assert all(h["type"] == "stream" for h in p["hops"])
        assert len(p["hops"]) == len(p["edges"])
