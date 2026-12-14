"""Does the debug UI's Stream switch panel match what the source programs?

The generated source is the oracle: routing.cc / host.cc hold the XAie_Strm*
calls that actually configure the switch.  The UI reaches the same facts by a
completely different route (routingprovenancemap.json -> _load_comm_paths ->
browser JS), so any disagreement is a UI accuracy defect.

Known deviations are listed in KNOWN_DEVIATIONS with their root cause.  Both
directions are asserted, so fixing one makes this file fail and ask to be
updated.
"""

import os
import shutil
import sys

import pytest

from aiedbg.debugui import streamswitch_crossref as sx

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "streamswitch")

# (fixture, category) -> {record: why it deviates}.  Empty: every deviation
# this tool found has been fixed.  Add an entry here rather than loosening an
# assertion when a deviation is understood but not yet fixable.
KNOWN_DEVIATIONS = {}



# ── source parser: every emitted call form ───────────────────────────────────

def test_parse_tilinglinalg_form():
    cfg = sx.parse_source_text(
        "void routing(XAie_DevInst* v1) {\n"
        "  bool v2 = true;\n"
        "  if (v2) {\n"
        "    int32_t v4 = XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n"
        "  }\n"
        "}\n")
    assert cfg.cct == {sx.Cct(0, 0, "SOUTH", 3, "NORTH", 0)}
    assert cfg.warnings == []


def test_parse_adf_form_with_accumulator_and_amp_devinst():
    cfg = sx.parse_source_text(
        "\tdriverStatus |= XAie_StrmConnCctEnable(&DevInst, XAie_TileLoc(4, 1), "
        "NORTH, 3, SOUTH, 3);\n")
    assert cfg.cct == {sx.Cct(4, 1, "NORTH", 3, "SOUTH", 3)}


def test_parse_device_instance_call_as_first_arg():
    cfg = sx.parse_source_text(
        "int32_t v3 = XAie_StrmConnCctEnable(getOrCreateDeviceInstance(), "
        "XAie_TileLoc(2, 0), SOUTH, 3, NORTH, 0);\n")
    assert cfg.cct == {sx.Cct(2, 0, "SOUTH", 3, "NORTH", 0)}


def test_parse_tileloc_tolerates_inner_whitespace():
    cfg = sx.parse_source_text(
        "XAie_StrmConnCctEnable(v1, XAie_TileLoc( 4 , 4 ), EAST, 0, WEST, 1);\n")
    assert cfg.cct == {sx.Cct(4, 4, "EAST", 0, "WEST", 1)}


def test_parse_multiline_slot_call():
    cfg = sx.parse_source_text(
        "int32_t v134 = XAie_StrmPktSwSlaveSlotEnable(getOrCreateDeviceInstance(), "
        "XAie_TileLoc(0, 3), DMA, 0, 0,\n"
        "                                             XAie_PacketInit(1, 0), 31, 0, 0);\n")
    assert cfg.slots == [sx.Slot(0, 3, "DMA", 0, 0, 1, 0, 31, 0, 0)]


def test_parse_designated_initializer_packet_and_hex_fields():
    cfg = sx.parse_source_text(
        "driverStatus |= XAie_StrmPktSwSlaveSlotEnable(&DevInst, XAie_TileLoc(1, 5), "
        "EAST, 3, 0, {.PktId=2, .PktType=0}, 0x1f, 0, 0x1);\n")
    assert cfg.slots == [sx.Slot(1, 5, "EAST", 3, 0, 2, 0, 0x1f, 0, 1)]


def test_parse_master_port_and_drop_header():
    cfg = sx.parse_source_text(
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(3,3), SOUTH, 0, "
        "XAIE_SS_PKT_DROP_HEADER, 0, 1);\n"
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(3,4), SOUTH, 0, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 1);\n")
    assert cfg.mst == {sx.Mst(3, 3, "SOUTH", 0, 0, 1), sx.Mst(3, 4, "SOUTH", 0, 0, 1)}
    assert cfg.drop_header == {(3, 3, "SOUTH", 0)}


def test_parse_shim_stream_port_enables():
    cfg = sx.parse_source_text(
        "XAie_EnableShimDmaToAieStrmPort(v1, XAie_TileLoc(0,0), 3);\n"
        "XAie_EnableAieToShimDmaStrmPort(v1, XAie_TileLoc(3,0), 1);\n")
    assert cfg.shim == {sx.Shim(0, 0, "ext_to_aie", 3),
                        sx.Shim(3, 0, "aie_to_ext", 1)}


def test_parse_skips_constant_false_guard():
    cfg = sx.parse_source_text(
        "bool v2 = false;\n"
        "if (v2) {\n"
        "  XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n"
        "}\n")
    assert cfg.cct == set()
    assert any("constant-false" in w for w in cfg.warnings)


def test_parse_warns_on_non_constant_guard():
    cfg = sx.parse_source_text(
        "if (runtime_flag) {\n"
        "  XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n"
        "}\n")
    assert cfg.cct == {sx.Cct(0, 0, "SOUTH", 3, "NORTH", 0)}
    assert any("non-constant guard" in w for w in cfg.warnings)


def test_parse_ignores_commented_out_calls():
    cfg = sx.parse_source_text(
        "// XAie_StrmConnCctEnable(v1, XAie_TileLoc(9,9), SOUTH, 3, NORTH, 0);\n"
        "/* XAie_StrmConnCctEnable(v1, XAie_TileLoc(8,8), SOUTH, 3, NORTH, 0); */\n"
        "XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n")
    assert cfg.cct == {sx.Cct(0, 0, "SOUTH", 3, "NORTH", 0)}


def test_parse_disable_removes_connection():
    cfg = sx.parse_source_text(
        "XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n"
        "XAie_StrmConnCctDisable(v1, XAie_TileLoc(0,0), SOUTH, 3, NORTH, 0);\n")
    assert cfg.cct == set()


def test_parse_warns_on_emitter_bug_marker_direction():
    cfg = sx.parse_source_text(
        "XAie_StrmConnCctEnable(v1, XAie_TileLoc(0,0), fixme, 3, NORTH, 0);\n")
    assert any("emitter bug marker" in w for w in cfg.warnings)


# ── arbiter / msel pairing ───────────────────────────────────────────────────

def _paired(text):
    cfg = sx.parse_source_text(text)
    sx.pair_packet_routes(cfg)
    return cfg


def test_pairing_matches_arbiter_and_msel_line():
    cfg = _paired(
        "XAie_StrmPktSwSlaveSlotEnable(v1, XAie_TileLoc(0,3), DMA, 0, 0, "
        "XAie_PacketInit(1, 0), 31, 1, 0);\n"
        "XAie_StrmPktSwSlavePortEnable(v1, XAie_TileLoc(0,3), DMA, 0);\n"
        # msel_en bit 1 set -> takes the slot on msel line 1
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), EAST, 1, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 2);\n"
        # right arbiter, wrong msel line
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), WEST, 1, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 1);\n"
        # right msel line, wrong arbiter
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), NORTH, 1, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 1, 2);\n")
    assert cfg.pkt == {sx.Pkt(0, 3, "DMA", 0, "EAST", 1, 1, 31)}


def test_pairing_fans_out_to_every_matching_master():
    cfg = _paired(
        "XAie_StrmPktSwSlaveSlotEnable(v1, XAie_TileLoc(0,3), DMA, 0, 0, "
        "XAie_PacketInit(1, 0), 31, 0, 0);\n"
        "XAie_StrmPktSwSlavePortEnable(v1, XAie_TileLoc(0,3), DMA, 0);\n"
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), EAST, 1, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 1);\n"
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), SOUTH, 0, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 1);\n")
    assert cfg.pkt == {sx.Pkt(0, 3, "DMA", 0, "EAST", 1, 1, 31),
                       sx.Pkt(0, 3, "DMA", 0, "SOUTH", 0, 1, 31)}


def test_pairing_warns_on_slot_without_port_enable():
    cfg = _paired(
        "XAie_StrmPktSwSlaveSlotEnable(v1, XAie_TileLoc(0,3), DMA, 0, 0, "
        "XAie_PacketInit(1, 0), 31, 0, 0);\n"
        "XAie_StrmPktSwMstrPortEnable(v1, XAie_TileLoc(0,3), EAST, 1, "
        "XAIE_SS_PKT_DONOT_DROP_HEADER, 0, 1);\n")
    assert any("no StrmPktSwSlavePortEnable" in w for w in cfg.warnings)


def test_pairing_warns_when_slot_drives_nothing():
    cfg = _paired(
        "XAie_StrmPktSwSlaveSlotEnable(v1, XAie_TileLoc(0,3), DMA, 0, 0, "
        "XAie_PacketInit(1, 0), 31, 0, 0);\n"
        "XAie_StrmPktSwSlavePortEnable(v1, XAie_TileLoc(0,3), DMA, 0);\n")
    assert cfg.pkt == set()
    assert any("drives no master" in w for w in cfg.warnings)


# ── rendered-HTML decoding ───────────────────────────────────────────────────

def test_html_decode_row_kinds():
    html = {
        "1,2": '<div class="sec"><div class="sec-hdr">Stream switch</div>'
               '<div class="rt-row cct"><span class="rt-kind">CCT</span>'
               '<span class="rt-ports">SOUTH:0&nbsp;&rarr;&nbsp;NORTH:1</span></div>'
               '<div class="rt-row pkt"><span class="rt-kind">PKT</span>'
               '<span class="rt-ports">DMA:0&nbsp;&rarr;&nbsp;EAST:1</span>'
               '<span class="rt-pktid">pkt7</span>'
               '<span class="rt-pktmask">0x1F</span></div>'
               '<div class="rt-row pkt"><span class="rt-kind">PKT</span>'
               '<span class="rt-ports">fwd&nbsp;&rarr;&nbsp;SOUTH:0</span></div>'
               '<div class="rt-mst-hdr">PKT master ports</div>'
               '<div class="rt-row mst"><span class="rt-kind">MST</span>'
               '<span class="rt-ports">SOUTH:0</span>'
               '<span class="rt-pktid">arb:0</span>'
               '<span class="rt-pktid">msel_en:0x1</span></div></div>',
    }
    ui = sx.parse_ui_html({"none": html})
    assert ui.cct == {sx.Cct(1, 2, "SOUTH", 0, "NORTH", 1)}
    assert ui.pkt == {sx.Pkt(1, 2, "DMA", 0, "EAST", 1, 7, 0x1F)}
    assert ui.fwd == {sx.Pkt(1, 2, None, None, "SOUTH", 0, None, None)}
    assert ui.mst == {sx.Mst(1, 2, "SOUTH", 0, 0, 1)}


def test_html_decode_skips_empty_panels():
    assert sx.parse_ui_html({"none": {"0,0": ""}}).cct == set()


# ── the UI functions this test drives must still exist ───────────────────────

def test_every_ui_function_is_extractable():
    from aiedbg.debugui import schedule_view as sv
    for name in sx.UI_FUNCS:
        body = sx.extract_js_function(sv.HTML_TEMPLATE, name)
        assert body.startswith("function %s(" % name)
        assert body.endswith("}")


# ── full cross-reference against the committed fixtures ──────────────────────

def _fixture_dir(name):
    path = os.path.join(FIXTURES, name)
    if not os.path.isdir(path):
        pytest.skip("fixture %s missing" % name)
    return path


@pytest.fixture(scope="module")
def reports():
    if not (shutil.which("node") or shutil.which("nodejs")):
        pytest.skip("node is required to run the debug UI JS")
    return {name: sx.crossref(_fixture_dir(name)) for name in ("tiling", "rawxaie")}


CATEGORIES = ("cct_missing", "cct_extra", "pkt_missing", "pkt_extra",
              "mst_missing", "mst_extra", "fwd_unbacked", "focus_lost")


@pytest.mark.parametrize("fixture", ["tiling", "rawxaie"])
@pytest.mark.parametrize("category", CATEGORIES)
def test_no_unexpected_deviation(reports, fixture, category):
    actual = set(getattr(reports[fixture], category))
    known = set(KNOWN_DEVIATIONS.get((fixture, category), {}))
    unexpected = actual - known
    assert not unexpected, "\n".join(
        ["%s/%s: the UI disagrees with the source" % (fixture, category)] +
        ["  " + sx._fmt(r) for r in sorted(unexpected, key=repr)])


def test_known_deviations_still_reproduce(reports):
    for (fixture, category), records in KNOWN_DEVIATIONS.items():
        actual = set(getattr(reports[fixture], category))
        for record, why in records.items():
            assert record in actual, (
                "%s no longer deviates - if it was fixed, drop it from "
                "KNOWN_DEVIATIONS.\nRecorded cause: %s" % (sx._fmt(record), why))


def test_tiling_fixture_covers_both_switch_modes(reports):
    src = reports["tiling"].source
    assert len(src.cct) == 112
    assert len(src.pkt) == 28
    assert len(src.mst) == 16
    assert {s.mask for s in src.slots} == {0, 31}


def test_every_source_tile_gets_a_panel(reports):
    for name, rep in reports.items():
        assert not rep.tiles_missing, (
            "%s: tiles programmed in source with no UI panel: %s"
            % (name, rep.tiles_missing))


def test_forward_only_rows_stay_bounded(reports):
    """The synthetic 'fwd -> master' row duplicates the MST block below it.
    It is tolerated, but it must never outnumber the tile's real masters."""
    for name, rep in reports.items():
        per_tile = {}
        for r in rep.ui.fwd:
            per_tile[(r.col, r.row)] = per_tile.get((r.col, r.row), 0) + 1
        for tile, count in per_tile.items():
            masters = sum(1 for m in rep.source.mst if (m.col, m.row) == tile)
            assert count <= masters, "%s: tile %s has %d fwd rows, %d masters" % (
                name, tile, count, masters)


@pytest.mark.parametrize("fixture", ["tiling", "rawxaie"])
def test_every_shim_port_enable_reaches_the_ui(reports, fixture):
    """_load_comm_paths used to consume shim_aie_to_ext as a push/pull split
    marker and drop it, so the egress enables reached no UI surface at all."""
    rep = reports[fixture]
    assert not rep.shim_unreachable, (
        "%s: shim port enables no UI surface shows: %s"
        % (fixture, [sx._fmt(r) for r in rep.shim_unreachable]))


def test_flow_focus_never_hides_a_row_permanently(reports):
    """Selecting a flow filters the panel; the union over every flow must still
    equal the unfiltered panel or some configuration is unreachable."""
    for name, rep in reports.items():
        assert not rep.focus_lost, (
            "%s: rows no flow selection can reach: %s"
            % (name, [sx._fmt(r) for r in rep.focus_lost]))


# ── opportunistic: point it at a freshly built workdir ───────────────────────

def test_live_workdir_from_env():
    workdir = os.environ.get("AIE_XREF_WORKDIR")
    if not workdir:
        pytest.skip("set AIE_XREF_WORKDIR to cross-reference a real workdir")
    if not (shutil.which("node") or shutil.which("nodejs")):
        pytest.skip("node is required to run the debug UI JS")
    rep = sx.crossref(workdir)
    assert not rep.provenance_missing, (
        "%s lacks %s - the UI can show no stream-switch config at all"
        % (workdir, ", ".join(rep.provenance_missing)))
    assert rep.ok(), "\n".join(["%s deviates" % workdir] +
                               ["  " + sx._fmt(r) for r in rep.deviations])
