"""replay:// targets: a captured board state served read-only.

The synthetic tests pin target parsing, the partition-relative -> absolute
column shift, and the read-only/uncaptured semantics. The BUG-12 tests read a
real capture through aiedbg.api and the aiedbg CLI and check the decoded
values against snapshot.json; they skip when the capture is absent."""

import json
import os
import subprocess
import sys

import pytest

from aiedbg import api
from aiedbg.transport import replay
from aiedbg.transport.replay import (
    ReplayBackend, ReplayReadOnlyError, ReplayUncapturedError,
    format_replay_target, is_replay_target, parse_replay_target,
)

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "src")
BUG12_RUN = "/scratch/staff/bkirinci/aiehlc_aiesim/paper/eval/results/runs/BUG-12"
BUG12_APP = "/tmp/tdbg/art/BUG-12"
needs_bug12 = pytest.mark.skipif(
    not (os.path.isfile(os.path.join(BUG12_RUN, "regdump.json"))
         and os.path.isfile(os.path.join(BUG12_RUN, "snapshot.json"))),
    reason="BUG-12 capture not present")


# ── target parsing ──────────────────────────────────────────────────────────

def test_parse_absolute_with_query():
    p = parse_replay_target("replay:///runs/B?app=/art/B&device=PAL&startcol=2")
    assert p == {"run_dir": "/runs/B", "app_dir": "/art/B", "device": "pal",
                 "startcol": 2}


def test_parse_relative_bare():
    p = parse_replay_target("replay://runs/B")
    assert p == {"run_dir": "runs/B", "app_dir": None, "device": None,
                 "startcol": None}


def test_parse_rejects_empty_and_wrong_scheme():
    with pytest.raises(ValueError):
        parse_replay_target("replay://")
    with pytest.raises(ValueError):
        parse_replay_target("xsdb://h:3121")


def test_is_replay_target():
    assert is_replay_target("REPLAY:///x")
    assert not is_replay_target("sim:///x")
    assert not is_replay_target(None)


def test_format_round_trip():
    t = format_replay_target("/r", "/a", device="vek385", startcol=3)
    assert parse_replay_target(t) == {"run_dir": "/r", "app_dir": "/a",
                                      "device": "vek385", "startcol": 3}


def test_api_resolve_endpoint_selects_replay():
    assert api.resolve_endpoint(target="replay:///r?app=/a") == ("replay", "/r", 0)


# ── synthetic capture ───────────────────────────────────────────────────────

@pytest.fixture
def run_dir(tmp_path):
    dump = {"0,3": {"type": "core", "regs": {"0x38004": 0x201,
                                             "0x1DF10": 0x05080012}},
            "0,0": {"type": "shim", "regs": {"0x09320": 0x02000000}}}
    snap = {"startcol": 2, "tiles": {"0,3": {"type": "core", "core_pc": 0x1234,
                                             "switch": [0x80000005]}}}
    (tmp_path / "regdump.json").write_text(json.dumps(dump))
    (tmp_path / "snapshot.json").write_text(json.dumps(snap))
    return str(tmp_path)


def test_columns_are_absolute(run_dir):
    be = ReplayBackend(run_dir)
    assert be.startcol == 2 and be.device_type == "vek385"
    assert be.read_reg(2, 3, 0x38004) == 0x201
    assert be.peek(0, 3, 0x38004) is None          # partition col 0 is phys 2
    assert be.read_reg(2, 3, 0x30F00) == 0x1234    # merged from snapshot


def test_uncaptured_and_writes(run_dir):
    be = ReplayBackend(run_dir)
    with pytest.raises(ReplayUncapturedError):
        be.read_reg(2, 3, 0x0)
    with pytest.raises(ReplayUncapturedError):
        be.read_mem(2, 3, 0x1DF10, 2)
    assert be.read_mem(2, 3, 0x1DF10, 1) == [0x05080012]
    assert be.read_regs_sequence([(2, 3, 0x1DF10), (9, 3, 0x1DF10)]) == \
        [0x05080012, None]
    with pytest.raises(ReplayReadOnlyError):
        be.write_reg(2, 3, 0x1DF10, 0)


def test_captured_tiles_and_geometry(run_dir):
    be = ReplayBackend(run_dir, startcol=5)
    assert be.captured_tiles() == [{"col": 5, "row": 0, "kind": "shim"},
                                   {"col": 5, "row": 3, "kind": "aie"}]
    info = be.get_device_info()
    assert (info.num_cols, info.num_rows) == (38, 7)
    assert info.backend_id == "replay-vek385"


def test_api_on_synthetic(run_dir, monkeypatch):
    monkeypatch.delenv("AIEDBG_TARGET", raising=False)
    t = "replay://" + run_dir
    cores = api.scan_cores(target=t).cores
    assert [(c.col, c.row, c.core_status_reg) for c in cores] == [(2, 3, 0x201)]
    with pytest.raises(api.ReadOnlyTargetError):
        api.reg_write(col=2, row=3, addr="0x1DF10", value=0, target=t)
    with pytest.raises(api.ProtocolError, match="not captured"):
        api.reg_read(col=2, row=3, addr="0x0", target=t)


def test_missing_run_dir_is_a_connection_failure(tmp_path):
    with pytest.raises(api.ConnectionFailedError):
        api.reg_read(col=0, row=3, addr="0x0",
                     target="replay://" + str(tmp_path / "nope"))
    assert not api.device_status(target="replay://" + str(tmp_path)).alive


def test_board_management_refused(monkeypatch, run_dir):
    monkeypatch.setenv("AIEDBG_TARGET", "replay://" + run_dir)
    for fn, kw in ((api.reserve_board, {"board": "vek385-1"}),
                   (api.deploy_board, {"board": "vek385-1"}),
                   (api.setup_debug, {"board": "vek385-1"}),
                   (api.callstack_show, {"col": 0, "row": 3, "work_dir": "/"})):
        with pytest.raises(api.ReadOnlyTargetError, match="replay target"):
            fn(**kw)


# ── BUG-12 capture ──────────────────────────────────────────────────────────

@pytest.fixture
def bug12(monkeypatch):
    monkeypatch.delenv("AIEDBG_TARGET", raising=False)
    with open(os.path.join(BUG12_RUN, "snapshot.json")) as f:
        snap = json.load(f)
    return replay.format_replay_target(BUG12_RUN, BUG12_APP), snap


@needs_bug12
def test_bug12_mm2s0_stream_stall_on_bd5(bug12):
    from aiedbg.debugui import aiediag
    t, snap = bug12
    r = api.reg_read(col=0, row=3, addr="0x1DF10", target=t)
    assert r.value == snap["tiles"]["0,3"]["dma_status"][4]
    dec = aiediag.decode_dma_status(r.value)
    assert dec["channel_running"] and dec["stall_stream"]
    assert dec["cur_bd"] == 5


@needs_bug12
def test_bug12_shim_s2mm0_idle(bug12):
    from aiedbg.debugui import aiediag
    t, snap = bug12
    r = api.reg_read(col=3, row=0, addr="0x9320", target=t)
    assert r.value == snap["tiles"]["3,0"]["dma_status"][0]
    dec = aiediag.decode_dma_status(r.value)
    assert dec["status_str"] == "Idle" and not dec["channel_running"]


@needs_bug12
def test_bug12_scan_cores_and_named_reg(bug12):
    t, snap = bug12
    res = api.scan_cores(target=t)          # device defaults to the capture's
    assert res.core_status_offset == 0x38004
    by = {(c.col, c.row): c for c in res.cores}
    assert len(by) == 16
    assert by[(0, 3)].core_status_reg == snap["tiles"]["0,3"]["core_status"]
    named = api.reg_read(col=0, row=3, addr="Core_Status", target=t)
    assert named.value == snap["tiles"]["0,3"]["core_status"]


@needs_bug12
def test_bug12_scan_dma_events(bug12):
    t, _ = bug12
    res = api.scan_dma(target=t)
    tiles = {(x["col"], x["row"]): x for x in res.tiles}
    assert len(tiles) == 16
    mm2s0 = tiles[(0, 3)]["channels"]["mm2s_0"]["active_events"]
    assert "DMA_MM2S_0_START_TASK" in mm2s0
    assert "DMA_MM2S_0_STREAM_BACKPRESSURE" in mm2s0
    assert api.tile_list(target=t).backend == "replay"
    assert api.device_status(target=t).alive


@needs_bug12
def test_bug12_cli_json_scan_dma(bug12):
    t, snap = bug12
    env = dict(os.environ, PYTHONPATH=SRC, AIEDBG_NO_ENV_FILE="1")
    env.pop("AIEDBG_TARGET", None)
    p = subprocess.run([sys.executable, "-m", "aiedbg.cli.main", "--json",
                        "-t", t, "scan", "dma"], capture_output=True, text=True,
                       timeout=120, env=env, cwd=SRC)
    assert p.returncode == 0, p.stderr
    tiles = {(x["col"], x["row"]): x for x in json.loads(p.stdout)["tiles"]}
    s2mm0 = tiles[(3, 0)]["channels"]["s2mm_0"]["dma_status"]
    assert s2mm0["value"] == snap["tiles"]["3,0"]["dma_status"][0]
    p = subprocess.run([sys.executable, "-m", "aiedbg.cli.main", "-t", t,
                        "reg", "write", "0", "3", "0x1DF10", "0"],
                       capture_output=True, text=True, timeout=120, env=env,
                       cwd=SRC)
    assert p.returncode == 2 and "replay target" in p.stderr
