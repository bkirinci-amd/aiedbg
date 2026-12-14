"""The diff checkbox owns every stream-switch verdict.

`dynamic` is the hardware -- rebuilt from the same switch registers the scan
read -- so "hardware vs static" and "dynamic vs static" ask the same question.
With diff off no question is being asked, and the tint has to stop reporting
agreement: a scan used to paint the array red simply because the two maps
differed, which is the ordinary case rather than a finding.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

from aiedbg.debugui import schedule_view as sv
from aiedbg.debugui import streamswitch_crossref as sx


def _run(routing_diff, cells, diff_by_tile=None):
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("node is required to run the debug UI JS")
    src = "\n".join([
        "const ROUTING_DIFF = %s;" % ("true" if routing_diff else "false"),
        "const DIFFS = %s;" % json.dumps(diff_by_tile or {}),
        "function _routingSrcDiffTile(col,row){"
        " return DIFFS[col+','+row] || null; }",
        sx.extract_js_function(sv.HTML_TEMPLATE, "_swDisplayRes"),
        "const out = _swDisplayRes({what:'switch',cells:%s}).cells;"
        % json.dumps(cells),
        # JSON.stringify drops undefined values, and "no state" is exactly what
        # the diff-off path produces -- so report the key's presence explicitly.
        "console.log(JSON.stringify(Object.fromEntries("
        "Object.entries(out).map(([k,c])=>[k,{state:c.state||null,"
        "has_state:('state' in c)}]))));",
    ])
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(src)
        path = fh.name
    try:
        out = subprocess.run([node, path], capture_output=True, text=True,
                             timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)
    finally:
        os.unlink(path)


SCAN = {
    # Disagrees with whichever map the server was given.
    "2,5": {"state": "mismatch", "matched": 3,
            "missing": [{"kind": "cct"}], "unexpected": []},
    # Agrees, and carries config.
    "3,5": {"state": "verified", "matched": 2, "missing": [], "unexpected": []},
    # Read fine, but the switch is not programmed.
    "4,5": {"state": "verified", "matched": 0, "missing": [], "unexpected": []},
    # Hardware has routes the map does not mention.
    "5,5": {"state": "mismatch", "matched": 0, "missing": [],
            "unexpected": [{"kind": "cct"}]},
    "6,5": {"state": "unreachable"},
}


def test_diff_off_drops_the_tint_entirely():
    # "carries switch config" is true of nearly every tile, so tinting by it
    # would be a colour that never varies rather than information.
    cells = _run(False, SCAN)
    for key in ("2,5", "3,5", "4,5", "5,5"):
        assert cells[key]["has_state"] is False, key


def test_diff_off_keeps_an_unreadable_tile_unreachable():
    assert _run(False, SCAN)["6,5"]["state"] == "unreachable"


def test_diff_off_never_emits_a_comparison_verdict():
    states = {c["state"] for c in _run(False, SCAN).values()}
    assert not states & {"mismatch", "verified"}


def test_diff_on_takes_the_verdict_from_the_local_static_dynamic_diff():
    # The scan itself may have been diffed against either map; in diff mode the
    # tint is recomputed so it agrees with the rows drawn in the tile panel.
    cells = _run(True, SCAN, {
        "2,5": {"state": "verified", "missing": [], "unexpected": []},
        "3,5": {"state": "mismatch", "missing": [{"kind": "cct"}],
                "unexpected": []},
    })
    assert cells["2,5"]["state"] == "verified"
    assert cells["3,5"]["state"] == "mismatch"


def test_diff_on_falls_back_to_the_scan_when_there_is_no_dynamic_map():
    assert _run(True, SCAN)["2,5"]["state"] == "mismatch"


# ── diff is relative to the map you selected ────────────────────────────────

def _conn(sdir, sidx, mdir, midx):
    return {"kind": "circuit", "slave": {"dir": sdir, "idx": sidx},
            "master": {"dir": mdir, "idx": midx}}


# Shared by both maps, plus one row unique to each side.
BOTH = _conn("SOUTH", 3, "NORTH", 0)
ONLY_STATIC = _conn("WEST", 1, "EAST", 1)
ONLY_DYNAMIC = _conn("DMA", 0, "NORTH", 2)


def _diff(routing_src):
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("node is required to run the debug UI JS")
    funcs = ["_swKey", "_routingConnDiffRecord", "_routingConnDiffKey",
             "_filterRoutingConns", "_routingDiffSides", "_routingSrcDiffTile",
             "_swOnlyLabel", "_swBadHtml", "_swDiffBadHtml"]
    src = "\n".join([
        "const ROUTING_DIFF = true;",
        "const ROUTING_SRC = %r;" % routing_src,
        "const STATIC_PATHS = 'S';",
        "const DYNAMIC = {comm_paths:'D'};",
        "const MAPS = {S:%s, D:%s};" % (
            json.dumps([BOTH, ONLY_STATIC]), json.dumps([BOTH, ONLY_DYNAMIC])),
        "function esc(s){ return String(s); }",
        "function _tileRoutingConns(col,row,paths){ return MAPS[paths]; }",
    ] + [sx.extract_js_function(sv.HTML_TEMPLATE, n) for n in funcs] + [
        "const d = _routingSrcDiffTile(0,0);",
        "console.log(JSON.stringify({state:d.state,"
        " missing:d.missing.map(r=>r.slave), unexpected:d.unexpected.map(r=>r.slave),"
        " row_badge:_swDiffBadHtml(), only:_swOnlyLabel().text}));",
    ])
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(src)
        path = fh.name
    try:
        out = subprocess.run([node, path], capture_output=True, text=True,
                             timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)
    finally:
        os.unlink(path)


def test_diff_from_static_annotates_static_rows_against_dynamic():
    d = _diff("static")
    assert d["missing"] == ["WEST:1"]
    assert d["unexpected"] == ["DMA:0"]
    assert "static only" in d["row_badge"]
    assert d["only"] == "dynamic only"


def test_diff_from_dynamic_annotates_dynamic_rows_against_static():
    # The complaint this answers: selecting dynamic used to fall back to the
    # static map, so the diff described rows the user had not asked for.
    d = _diff("dynamic")
    assert d["missing"] == ["DMA:0"]
    assert d["unexpected"] == ["WEST:1"]
    assert "dynamic only" in d["row_badge"]
    assert d["only"] == "static only"


def test_both_directions_agree_that_the_tile_differs():
    assert _diff("static")["state"] == _diff("dynamic")["state"] == "mismatch"


def test_the_scan_response_is_not_mutated():
    # applyGrid keeps the raw response to repaint from, so the remap has to copy.
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        pytest.skip("node is required to run the debug UI JS")
    src = "\n".join([
        "const ROUTING_DIFF = false;",
        "function _routingSrcDiffTile(){ return null; }",
        sx.extract_js_function(sv.HTML_TEMPLATE, "_swDisplayRes"),
        "const res = {what:'switch',cells:%s};" % json.dumps(SCAN),
        "_swDisplayRes(res);",
        "console.log(JSON.stringify(res.cells));",
    ])
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(src)
        path = fh.name
    try:
        out = subprocess.run([node, path], capture_output=True, text=True,
                             timeout=60)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout) == SCAN
    finally:
        os.unlink(path)
