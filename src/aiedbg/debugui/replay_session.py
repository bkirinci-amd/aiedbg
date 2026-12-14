"""One captured run, wired into all three debug MCP layers.

A ``replay://`` target (:mod:`aiedbg.transport.replay`) already makes every
register reader in aiedbg serve a capture.  This module adds what the three MCP
front-ends need on top of the reads, so an evaluation harness can expose them
together with no board:

* **aiedbg API / MCP** (:mod:`aiedbg.mcp.server`) — only needs the target, via
  ``AIEDBG_TARGET`` or ``target=`` (``ReplaySession.api_kwargs``).
* **aiegdb console / aiemcp** (:mod:`aiedbg.debugui.aiemcp`) — an ``AieGdb``
  patched for the replay and pointed at the app's provenance
  (``ReplaySession.gdb``, ``install_aiemcp``).
* **debug-UI static tools** (:mod:`aiedbg.debugui.debug_ui_mcp`) — the app's
  ``schedule_view.json`` plus a synthesized backend status and live scan
  (:func:`backend_status`, :func:`live_scan_text`), which that module consults
  whenever ``AIEDBG_TARGET`` is a replay target.

Typical use::

    from aiedbg.debugui.replay_session import open_session
    s = open_session(run_dir, app_dir)
    s.apply_env()                          # AIEDBG_TARGET etc. for this process
    servers = s.servers()                  # {"aiedbg", "aiegdb", "debugui"}
    tools = s.tool_functions()             # {layer: {tool name: callable}}
    print(s.run("target tile 0 3"), s.run("dma mm2s0"))
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading

from aiedbg.transport import replay as _replay

#: Live scan modes of the AIE Debug pane, in the order get_live_scan reports.
SCAN_MODES = ("dma", "cores", "events", "switch")

_LOCK = threading.Lock()
_STATUS_CACHE = {}
_SCAN_CACHE = {}


def _load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def app_dir_for(target):
    """The ``app=`` dir of a replay target, or None."""
    try:
        return _replay.parse_replay_target(target)["app_dir"]
    except ValueError:
        return None


def aie_version_for(app_dir, default="2ps"):
    """Debug offset-map string from the app's provenance, else ``default``."""
    from aiedbg.debugui import aiediag
    if app_dir:
        dfsche = _load_json(os.path.join(app_dir, aiediag.DFSCHE_FILENAME))
        dmaphop = None
        for name in aiediag.DMAPHOP_FILENAMES:
            dmaphop = _load_json(os.path.join(app_dir, name)) or dmaphop
        ver = aiediag.aie_version_from_jsons(dfsche, dmaphop)
        if ver:
            return ver
    return default


def linemap_for(app_dir):
    """The app's ``kernel.linemap.json``, or None."""
    if not app_dir:
        return None
    for rel in ("build/kernel.linemap.json", "kernel.linemap.json"):
        p = os.path.join(app_dir, rel)
        if os.path.isfile(p):
            return p
    return None


# ── live scans (what the AIE Debug pane's Scan button would show) ───────────

class _ScanState(object):
    """The slice of the debug daemon's state its grid_* scans read."""

    def __init__(self, backend, app_dir):
        self.target = backend.target
        self.device = backend.device_type
        self.startcol = backend.startcol
        self.aie_version = aie_version_for(app_dir)
        self.workdir = tempfile.mkdtemp(prefix="aiedbg_replay_")
        view = _load_json(os.path.join(app_dir or "", "schedule_view.json")) or {}
        self._tiles = view.get("tiles") or []
        self._comm_paths = view.get("comm_paths") or []
        self._grid = view.get("grid") or {}

    def tiles(self):
        return self._tiles

    def comm_paths(self):
        return self._comm_paths

    def grid_info(self):
        return self._grid


def live_scan(target, what="dma"):
    """The daemon's ``/grid?what=`` result for a replay target, computed
    through the same grid_* code a live hardware scan runs."""
    from aiedbg.debugui import schedule_debug_server as sds
    be = _replay.get_backend(target)
    st = _ScanState(be, be.app_dir or app_dir_for(target))
    fn = {"dma": sds.grid_dma, "cores": sds.grid_cores,
          "events": sds.grid_events, "switch": sds.grid_switch}[what]
    return fn(st, target=be.target, device=be.device_type)


def live_scan_summaries(target, modes=SCAN_MODES):
    """[summary] per scan mode (see live_scan_summary.summarize_live_scan).

    Cached per target: the capture never changes."""
    from aiedbg.debugui import live_scan_summary
    key = (str(target), tuple(modes))
    with _LOCK:
        if key in _SCAN_CACHE:
            return _SCAN_CACHE[key]
    out = []
    for what in modes:
        try:
            res = live_scan(target, what)
        except Exception as e:  # one mode failing must not hide the others
            res = {"what": what, "cells": {}, "error": str(e)}
        s = live_scan_summary.summarize_live_scan(what, res)
        s["device"] = _replay.get_backend(target).device_type
        s["host"] = "replay"
        out.append(s)
    with _LOCK:
        _SCAN_CACHE[key] = out
    return out


def live_scan_text(target, detail=True, modes=SCAN_MODES):
    """get_live_scan's text for a replay: every scan mode, one block each."""
    from aiedbg.debugui import live_scan_summary
    be = _replay.get_backend(target)
    head = ("Replay of a captured board state (%s): no live board, so every "
            "scan mode is computed from the capture." % be.label)
    blocks = [live_scan_summary.format_for_llm(s, include_detail=detail)
              for s in live_scan_summaries(target, modes)]
    return head + "\n\n" + "\n\n".join(blocks)


# ── backend_status.json equivalent for debug_ui_mcp ─────────────────────────

def _app_sources_text(app_dir):
    if not app_dir or not os.path.isdir(app_dir):
        return ""
    from aiedbg.debugui import schedule_debug_server as sds
    app_dir = os.path.realpath(app_dir)
    try:
        paths = sds._app_walk_sources(app_dir)
    except Exception:
        return ""
    own, gen = [], []
    for p in paths:
        ext = os.path.splitext(p)[1].lower()
        if ext not in sds._APP_SRC_EXT and ext not in sds._APP_HDR_EXT:
            continue
        rel = os.path.relpath(os.path.realpath(p), app_dir)
        (gen if sds._app_is_generated(p) or rel in ("host.cc", "kernel.cc",
                                                    "routing.cc")
         else own).append(rel)
    out = []
    if own:
        out.append("Application sources:")
        out.extend("  " + p for p in own)
    if gen:
        out.append("Generated by the compiler (NOT hand-written):")
        out.extend("  " + p for p in gen)
    return "\n".join(out)


def backend_status(target):
    """The dict the debug daemon would write to backend_status.json, for a
    replay target. debug_ui_mcp reads this instead of the file."""
    key = str(target)
    with _LOCK:
        if key in _STATUS_CACHE:
            return dict(_STATUS_CACHE[key])
    be = _replay.get_backend(target)
    app_dir = be.app_dir or app_dir_for(target)
    log = os.path.join(be.run_dir, "board.log")
    meta = dict(be.meta)
    data = {
        "backend": "replay",
        "ipc_ready": False,
        "dbg_socket": "",
        "target": be.target,
        "device": be.device_type,
        "startcol": be.startcol,
        "aie_version": aie_version_for(app_dir),
        "applog": log if os.path.isfile(log) else "",
        "run_dir": be.run_dir,
        "app_dir": app_dir or "",
        "replay": {"label": be.label, "meta": meta,
                   "snapshot": be.snapshot_meta,
                   "tiles_captured": len(be.captured_tiles())},
        "app_paths": {"app": os.path.basename(app_dir or ""),
                      "app_dir": app_dir or "", "bundle_dir": app_dir or "",
                      "work_dir": "", "elf": ""},
        "app_sources_text": _app_sources_text(app_dir),
        "sim_kind": "",
        "sim_available": False,
        "sim_reason": "replay of a captured board state; no simulator",
    }
    with _LOCK:
        _STATUS_CACHE[key] = data
    return dict(data)


def replay_note(status):
    meta = (status.get("replay") or {}).get("meta") or {}
    outcome = meta.get("outcome")
    return ("Replay backend: a board state captured after the app stopped%s "
            "(%s). Register reads, scans and decoded views (aie_exec, "
            "get_live_scan) answer from the capture exactly as the board would "
            "have in that state. It is read-only and frozen: register writes, "
            "callstack unwinding over JTAG, Run/Connect and board management "
            "are unavailable, and data/program memory was not captured."
            % ((" (outcome: %s)" % outcome) if outcome else "",
               status.get("run_dir", "?")))


# ── the session object ──────────────────────────────────────────────────────

class ReplaySession(object):
    """Ready-to-use configuration for the three MCP layers over one capture."""

    def __init__(self, run_dir, app_dir=None, *, device=None, startcol=None):
        self.backend = _replay.ReplayBackend(run_dir, app_dir=app_dir,
                                             device_type=device,
                                             startcol=startcol)
        # Share the instance with every reader that resolves this target.
        self.target = _replay.register_backend(self.backend)
        self.run_dir = self.backend.run_dir
        self.app_dir = self.backend.app_dir
        self.device = self.backend.device_type
        self.startcol = self.backend.startcol
        self.aie_version = aie_version_for(self.app_dir)
        self.linemap = linemap_for(self.app_dir)
        self._gdb = None
        self._gdb_lock = threading.Lock()

    # ---- configuration ------------------------------------------------------
    @property
    def api_kwargs(self):
        """Keyword args for any aiedbg.api / aiedbg MCP tool function."""
        return {"target": self.target, "device_type": self.device}

    @property
    def env(self):
        """Environment for MCP servers run as subprocesses (or apply_env)."""
        env = {
            "AIEDBG_TARGET": self.target,
            "AIEDBG_NO_ENV_FILE": "1",   # ~/.aiedbg_env must not retarget
            "AIEMCP_BACKEND": "replay",
            "AIEMCP_DEVICE": self.device,
            "AIEMCP_STARTCOL": str(self.startcol),
            "AIEMCP_AIE_VERSION": self.aie_version,
        }
        if self.app_dir:
            env["AIEMCP_JSON_DIR"] = self.app_dir
            env["DEBUGUI_JSON_DIR"] = self.app_dir
        if self.linemap:
            env["AIEDBG_LINEMAP"] = self.linemap
        return env

    #: Variables that would point a front-end at a simulator or a daemon.
    CLEAR_ENV = ("AEG_PS_IPC_DBG_SOCKET", "DEBUGUI_SERVER_URL",
                 "AIEDBG_PROXY_HOST", "AIEMCP_WORK_DIR", "AIEMCP_DRY_RUN")

    def apply_env(self, environ=None):
        """Install :attr:`env` into ``environ`` (default ``os.environ``)."""
        environ = os.environ if environ is None else environ
        for k in self.CLEAR_ENV:
            environ.pop(k, None)
        environ.update(self.env)
        return environ

    # ---- aiegdb ---------------------------------------------------------------
    def make_gdb(self):
        """A fresh AieGdb on this capture, scoped at the partition."""
        from aiedbg.debugui import aiegdb
        gdb = aiegdb.AieGdb(target=self.target, device=self.device,
                            startcol=self.startcol, aie_version=self.aie_version,
                            json_dir=self.app_dir, work_dir=None)
        gdb.no_tui = True
        aiegdb.patch_gdb_for_replay(gdb, self.target)
        return gdb

    @property
    def gdb(self):
        with self._gdb_lock:
            if self._gdb is None:
                self._gdb = self.make_gdb()
            return self._gdb

    def run(self, line):
        """Run one aiegdb command on :attr:`gdb`; return its text output."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.gdb.run_line(line)
        import re
        return re.sub(r"\x1b\[[0-9;]*m", "", buf.getvalue()).rstrip("\n")

    # ---- MCP servers ------------------------------------------------------------
    def install_aiemcp(self):
        """Import aiedbg.debugui.aiemcp and point its console at :attr:`gdb`."""
        self.apply_env()
        from aiedbg.debugui import aiemcp
        aiemcp._gdb = self.gdb
        aiemcp._current_config = (
            "replay", self.target, self.device, str(self.startcol),
            self.aie_version, "")
        return aiemcp

    def install_debug_ui_mcp(self):
        """Import aiedbg.debugui.debug_ui_mcp with its view cache reset."""
        self.apply_env()
        from aiedbg.debugui import debug_ui_mcp
        debug_ui_mcp._VIEW_CACHE["path"] = None
        debug_ui_mcp._VIEW_CACHE["data"] = None
        return debug_ui_mcp

    def servers(self):
        """{"aiedbg", "aiegdb", "debugui"} -> the FastMCP server modules."""
        self.apply_env()
        from aiedbg.mcp import server as aiedbg_server
        return {"aiedbg": aiedbg_server,
                "aiegdb": self.install_aiemcp(),
                "debugui": self.install_debug_ui_mcp()}

    def tool_functions(self):
        """{layer: {tool name: python callable}} across the three servers, for
        re-registering on one combined MCP server."""
        out = {}
        for layer, mod in self.servers().items():
            tools = mod.mcp._tool_manager.list_tools()
            out[layer] = {t.name: t.fn for t in tools}
        return out

    # ---- debug-UI state ---------------------------------------------------------
    def backend_status(self):
        return backend_status(self.target)

    def live_scan_text(self, detail=True, modes=SCAN_MODES):
        return live_scan_text(self.target, detail=detail, modes=modes)

    def describe(self):
        return self.backend.describe()


def open_session(run_dir, app_dir=None, **kw):
    """:class:`ReplaySession` for ``run_dir`` (with ``app_dir`` provenance)."""
    return ReplaySession(run_dir, app_dir, **kw)
