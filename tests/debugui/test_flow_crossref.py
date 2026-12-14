"""Does every tile and every flow in the debug UI carry the right information?

streamswitch_crossref asks "is this connection real".  This asks "does the UI
say it belongs to the right flow and the right tile".

The oracle is routing.cc's per-group block structure joined to
dmaphopprovenacemap.json's per-flow DMA endpoints — two emitters, neither of
which the UI reads for attribution.

Checks that pass today are regression guards.  Checks that fail are pinned in
KNOWN_DEFECTS with their root cause and asserted in both directions, so fixing
one makes this file fail and ask to be updated.
"""

import os
import shutil
import sys

import pytest

from aiedbg.debugui import flow_crossref as fc

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "streamswitch")

# Attribution that is correct today.  Any of these going non-empty is a
# regression a user would see as one flow's data shown under another.
CLEAN = (
    "group_mismatch",     # provenance group != its routing.cc block
    "flow_conn",          # a flow's circuit connections
    "flow_tiles",         # a flow's tile set
    "tile_flows",         # Flows table vs panel rows vs source, per tile
    "dma_badges",         # which flow owns each DMA channel
    "hop_gaps",           # a stream hop with no tile in the flow
    "unattributed",       # a source connection no flow claims
    "focus_badges",       # a focused row wearing another flow's DMA badge
    "net_badges",         # net panel disagreeing with the tile panel
    "search_rep",         # a search hit anchored off the flow's path
    "shim_unclaimed",     # a shim port enable owned by no flow
    "shmem_orphans",      # a shmem hop on a tile that disowns the flow
    "cross_direction",    # gather config shown under the paired push flow
)

# (fixture, attribute) -> (count, root cause).  Empty: every defect this tool
# found has been fixed.  Add an entry here rather than loosening an assertion
# when a defect is understood but not yet fixable.
KNOWN_DEFECTS = {}



def _fixture(name):
    path = os.path.join(FIXTURES, name)
    if not os.path.isdir(path):
        pytest.skip("fixture %s missing" % name)
    return path


@pytest.fixture(scope="module")
def reports():
    if not (shutil.which("node") or shutil.which("nodejs")):
        pytest.skip("node is required to run the debug UI JS")
    return {name: fc.Report(_fixture(name)) for name in ("tiling", "rawxaie")}


def _count(rep, attr):
    value = getattr(rep, attr)
    return sum(len(v) for v in value.values()) if isinstance(value, dict) \
        else len(value)


# ── the source oracle itself ─────────────────────────────────────────────────

def test_routing_cc_blocks_match_provenance_groups(reports):
    rep = reports["tiling"]
    assert len(rep.groups) == 8
    assert [g.memo for g in rep.groups] == ["col"] * 4 + ["row"] * 4
    assert not rep.group_mismatch


def test_every_flow_joins_to_exactly_one_source_block(reports):
    rep = reports["tiling"]
    assert len(rep.flows) == 12
    assert len(rep.join) == 12
    assert not rep.join_problems
    pairs = sorted((fi, g.index, sec) for fi, (g, sec) in rep.join.items())
    assert pairs == [
        (0, 0, "push"), (1, 1, "push"), (2, 2, "push"), (3, 3, "push"),
        (4, 4, "push"), (5, 4, "pull"), (6, 5, "push"), (7, 5, "pull"),
        (8, 6, "push"), (9, 6, "pull"), (10, 7, "push"), (11, 7, "pull"),
    ]


def test_no_two_groups_share_the_dma_tile_key(reports):
    """routing_edges_for_flow keys on this set and keeps the last writer."""
    assert not reports["tiling"].key_collisions


def test_raw_xaie_degrades_instead_of_erroring(reports):
    rep = reports["rawxaie"]
    assert not rep.grouped
    assert rep.flat_source.cct
    assert rep.hop_gaps == {}


# ── attribution that must stay correct ───────────────────────────────────────

@pytest.mark.parametrize("attr", CLEAN)
@pytest.mark.parametrize("fixture", ["tiling", "rawxaie"])
def test_attribution_stays_correct(reports, fixture, attr):
    value = getattr(reports[fixture], attr)
    assert not value, "%s/%s regressed: %s" % (fixture, attr, value)


def test_every_tile_agrees_with_itself_about_its_flows(reports):
    """Flows table, Stream switch rows under focus, and source must match."""
    rep = reports["tiling"]
    assert not rep.tile_flows
    tiles = {t for fi in rep.join for t in rep.ui.tile_set(fi)}
    assert len(tiles) == 28


def test_dma_badges_name_the_right_flow(reports):
    """dfschedule's channel flow_index vs dmaphop's endpoints."""
    rep = reports["tiling"]
    assert rep.badges_checkable
    assert not rep.dma_badges
    assert sum(len(f.producers | f.consumers) for f in rep.flows) == 60


# ── defects, pinned in both directions ───────────────────────────────────────

def test_known_defect_counts_are_unchanged(reports):
    for (fixture, attr), (expected, why) in KNOWN_DEFECTS.items():
        actual = _count(reports[fixture], attr)
        assert actual == expected, (
            "%s/%s changed from %d to %d.\nIf this was fixed, drop it from "
            "KNOWN_DEFECTS.\nRecorded cause: %s"
            % (fixture, attr, expected, actual, why))


def test_raw_xaie_provenance_has_no_fabricated_connections(reports):
    """work2provenance used to emit a reversed circuit_connect as a
    DMA-endpoint marker; the tile is keyed through dma_tiles instead."""
    rep = reports["rawxaie"]
    assert not rep.flow_unbacked
    assert not rep.unattributed


def test_every_flow_shows_where_its_data_enters_or_leaves(reports):
    """Pull flows used to have no GMIO section: _load_comm_paths consumed the
    shim_aie_to_ext marker as a split index and dropped it."""
    for name, rep in reports.items():
        assert not rep.flows_without_gmio, (
            "%s: flows whose panel never names their shim port: %s"
            % (name, rep.flows_without_gmio))


def test_search_anchors_land_on_the_flow(reports):
    """Every flow's search hit must point at a tile it actually touches."""
    rep = reports["tiling"]
    for fi in rep.ui.paths:
        tile, _ = rep.ui.search_rep_tile(fi)
        assert tile in rep.ui.tile_set(fi), "f%d anchored at %s" % (fi, tile)


def test_packet_config_belongs_to_one_direction(reports):
    """The emitter places the gather segment's packet_connects before the
    shim_aie_to_ext marker, so a naive push slice inherits the pull flow's
    config.  Excluding them from push must not lose them overall — the pull
    flow still carries every packet master the source programs."""
    rep = reports["tiling"]
    assert not rep.cross_direction
    pull_masters = set()
    for fi, (_, section) in rep.join.items():
        if section == "pull":
            pull_masters |= rep.ui.connections(fi)[2]
    assert len(pull_masters) == len(rep.flat_source.mst) == 16


# ── opportunistic ────────────────────────────────────────────────────────────

def test_live_workdir_from_env():
    workdir = os.environ.get("AIE_XREF_WORKDIR")
    if not workdir:
        pytest.skip("set AIE_XREF_WORKDIR to check a real workdir")
    if not (shutil.which("node") or shutil.which("nodejs")):
        pytest.skip("node is required to run the debug UI JS")
    rep = fc.Report(workdir)
    for attr in CLEAN:
        assert not getattr(rep, attr), "%s: %s" % (attr, getattr(rep, attr))
