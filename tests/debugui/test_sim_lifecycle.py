"""Simulator lifecycle labels are the sim counterpart of run_state()'s status.

`sim_lifecycle()` is derived every poll from process liveness, the debug-socket
flag, and a small log tail — so the UI status line tracks the real run instead
of freezing on the first "IPC ready". These pin each transition."""

import threading

from aiedbg.debugui.schedule_debug_server import DebugState


def _state(*, sim_script, running, ready, run_id=0,
           orphan=False, done="", quiet=None, reason=""):
    st = DebugState.__new__(DebugState)
    st.sim_script = sim_script
    st.sim_reason = reason
    st._sim_lock = threading.Lock()
    st._sim_ipc_ready = ready
    st._sim_run_id = run_id

    class _Proc:
        def poll(self):
            return None if running else 0

    st._sim_proc = _Proc() if running else None
    st._orphan_sim_pids = lambda: [999] if orphan else []
    st._sim_log_tail_text = lambda nbytes=4096: done
    st._sim_log_quiet_seconds = lambda: quiet
    return st


def test_unavailable_when_no_sim_script():
    st = _state(sim_script=None, running=False, ready=False,
                reason="not built for sim")
    lc = st.sim_lifecycle()
    assert lc["state"] == "unavailable"
    assert "not built for sim" in lc["detail"]


def test_ready_before_first_run():
    st = _state(sim_script="/s/runsim.sh", running=False, ready=False, run_id=0)
    assert st.sim_lifecycle()["state"] == "ready"


def test_stopped_after_a_run():
    st = _state(sim_script="/s/runsim.sh", running=False, ready=False, run_id=3)
    assert st.sim_lifecycle()["state"] == "stopped"


def test_orphan_reads_as_running():
    st = _state(sim_script="/s/runsim.sh", running=False, ready=False,
                run_id=3, orphan=True)
    lc = st.sim_lifecycle()
    assert lc["state"] == "running"
    assert "Stop" in lc["detail"]


def test_booting_while_socket_not_up():
    st = _state(sim_script="/s/runsim.sh", running=True, ready=False, quiet=5)
    assert st.sim_lifecycle()["state"] == "booting"


def test_hang_when_boot_goes_quiet():
    st = _state(sim_script="/s/runsim.sh", running=True, ready=False, quiet=999)
    lc = st.sim_lifecycle()
    assert lc["state"] == "hang"
    assert "999s" in lc["detail"]


def test_running_when_socket_live_and_app_going():
    st = _state(sim_script="/s/runsim.sh", running=True, ready=True, done="")
    lc = st.sim_lifecycle()
    assert lc["state"] == "running"
    assert "live reads" in lc["detail"]


def test_waiting_when_socket_live_and_app_done():
    st = _state(sim_script="/s/runsim.sh", running=True, ready=True,
                done="... test passed ...")
    assert st.sim_lifecycle()["state"] == "waiting"


def _watcher_state(tmp_path):
    """A DebugState wired just enough to run _sim_watch_dbg_socket."""
    import aiedbg.debugui.schedule_debug_server as sds

    dbg = tmp_path / "dbg"
    dbg.mkdir()
    (dbg / "aiehlc_ps_1.sock.dbg").write_text("")

    st = DebugState.__new__(DebugState)
    st.sim_kind = "aiesim"
    st.sim_example_dir = str(tmp_path)
    st._sim_lock = threading.Lock()
    st._sim_ipc_ready = False
    st._sim_dbg_socket = None
    st._sim_addr_params = None
    st._sim_run_id = 1
    st.mark_hw_session = lambda *a, **k: None
    st.clear_sim_session = lambda: None
    st._backend_changed = lambda: None
    return st, sds


def test_watcher_tears_down_when_latched_socket_goes_stale(tmp_path,
                                                           monkeypatch):
    """A socket that dies underneath a still-alive process must clear ready,
    so scans stop being advertised against a dead socket."""
    st, sds = _watcher_state(tmp_path)

    class _Proc:
        def poll(self):
            return None

    st._sim_proc = _Proc()
    pings = iter([True, True, False, False, False, False, False, False])
    monkeypatch.setattr(sds, "sim_ipc_ping", lambda p, **k: next(pings, False))
    monkeypatch.setattr(sds, "_load_dbg_info_addr_params", lambda d: None)
    monkeypatch.setattr(sds.time, "sleep", lambda s: None)

    st._sim_watch_dbg_socket(1)

    assert st._sim_ipc_ready is False
    assert st._sim_dbg_socket is None


def test_watcher_tears_down_when_process_exits(tmp_path, monkeypatch):
    """The run ending still clears ready (the original teardown path)."""
    st, sds = _watcher_state(tmp_path)

    polls = iter([None, 0, 0, 0])

    class _Proc:
        def poll(self):
            return next(polls, 0)

    st._sim_proc = _Proc()
    monkeypatch.setattr(sds, "sim_ipc_ping", lambda p, **k: True)
    monkeypatch.setattr(sds, "_load_dbg_info_addr_params", lambda d: None)
    monkeypatch.setattr(sds.time, "sleep", lambda s: None)

    st._sim_watch_dbg_socket(1)

    assert st._sim_ipc_ready is False
    assert st._sim_dbg_socket is None
