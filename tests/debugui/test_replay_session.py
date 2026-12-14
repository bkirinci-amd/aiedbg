"""The aiegdb console, aiemcp and debug_ui_mcp on a replay:// capture (BUG-12).

Skips when the capture or the app's provenance bundle is absent."""

import os

import pytest

RUN = "/scratch/staff/bkirinci/aiehlc_aiesim/paper/eval/results/runs/BUG-12"
APP = "/tmp/tdbg/art/BUG-12"

pytestmark = pytest.mark.skipif(
    not (os.path.isfile(os.path.join(RUN, "regdump.json"))
         and os.path.isfile(os.path.join(APP, "schedule_view.json"))),
    reason="BUG-12 capture or provenance bundle not present")


@pytest.fixture
def session(monkeypatch):
    from aiedbg.debugui.replay_session import ReplaySession, open_session
    s = open_session(RUN, APP)
    for k in ReplaySession.CLEAR_ENV:
        monkeypatch.delenv(k, raising=False)
    for k, v in s.env.items():
        monkeypatch.setenv(k, v)
    # install_* swap module globals; put them back for the other tests.
    from aiedbg.debugui import aiemcp, debug_ui_mcp
    monkeypatch.setattr(aiemcp, "_gdb", aiemcp._gdb)
    monkeypatch.setattr(aiemcp, "_current_config", aiemcp._current_config)
    monkeypatch.setattr(debug_ui_mcp, "_VIEW_CACHE",
                        {"path": None, "data": None})
    return s


def test_session_config(session):
    assert session.startcol == 0 and session.device == "vek385"
    assert session.aie_version == "2ps"
    assert session.api_kwargs["target"].startswith("replay://")
    assert session.env["DEBUGUI_JSON_DIR"] == os.path.abspath(APP)


def test_aiegdb_command_sequence(session):
    gdb = session.make_gdb()
    assert gdb.replay is session.backend
    out = session.run("target tile 0 3")
    assert "tile(0,3)" in out
    out = session.run("dma mm2s0")
    assert "cur_bd=5" in out and "STREAM STALL" in out
    out = session.run("status")
    assert "LOCK_STALL_E" in out
    out = session.run("reg read 0x1DF10")
    assert "0x05080012" in out
    out = session.run("target channel mm2s0")
    out = session.run("bd")
    assert "BD5" in out and "hw=256B" in out
    out = session.run("reg write 0x1DF10 0")
    assert "not available on a replay target" in out
    out = session.run("callstack show")
    assert "not available on a replay target" in out
    session.run("top")
    out = session.run("scan dma")
    line = [l for l in out.splitlines() if l.strip().startswith("(3,0)")
            and "s2mm0" in l][0]
    assert "idle" in line
    out = session.run("scan cores")
    assert out.count("stalled") == 16
    out = session.run("where")
    assert "read-only, offline" in out


def test_aiemcp_tools(session):
    aiemcp = session.install_aiemcp()
    aiemcp.aie_exec("top")
    r = aiemcp.aie_exec("target tile 3 0")
    assert r["scope"].endswith("tile(3,0)>")
    r = aiemcp.aie_exec("dma s2mm0")
    assert "Idle" in r["output"] and "running=0" in r["output"]
    assert "replay" in aiemcp.aie_scope()["output"]


def test_debug_ui_mcp_tools(session):
    ui = session.install_debug_ui_mcp()
    st = ui.get_backend_status()
    assert st["backend"] == "replay" and st["run_dir"] == RUN
    assert "read-only" in st["note"]
    assert "(0,3) core" in ui.tile_list()
    assert "Tile (0,3)" in ui.tile_info(0, 3, "hi")
    scan = ui.get_live_scan(True)
    assert "Cores scan: {stalled=16}" in scan
    assert "Switch scan" in scan
    assert ui.get_pane("live").startswith("Replay of a captured board state")
    assert "board.log" in ui.get_applog(5)


def test_tool_functions_cover_three_layers(session):
    tools = session.tool_functions()
    assert {"device_status", "scan_dma", "reg_read"} <= set(tools["aiedbg"])
    assert {"aie_exec", "aie_scope"} <= set(tools["aiegdb"])
    assert {"get_live_scan", "tile_info"} <= set(tools["debugui"])
    res = tools["aiedbg"]["scan_cores"]()
    assert res["cores"][0]["core_status_reg"] == 0x201
    assert "error" in tools["aiedbg"]["reg_write"](0, 3, "0x1DF10", 0)
