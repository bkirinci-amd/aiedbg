"""Persistent XSDB access via AMD's Vitis Python ``xsdb`` package.

Plain ``python3`` cannot ``import xsdb`` — :class:`XsdbPyClient` spawns one
long-lived ``vitis -s`` worker and reuses it for every ``mrd``/``mwr``.
:class:`XsdbPySession` is the in-process form (``vitis -i`` / ``vitis -s``).

Use :func:`get_client` to obtain a cached client for a target URL; all XSDB
register and memory reads in aiedbg should go through it instead of spawning
``xsdb -eval`` or ``aiedbg`` subprocesses per access.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import threading
from typing import Callable, Dict, List, Optional, Tuple

from aiedbg.transport.baremetal import AIE_MMIO_BASE

_COL_SHIFT = 25
_ROW_SHIFT = 20

MemReadFn = Callable[[int, int, int, int], Optional[List[int]]]
RegReadFn = Callable[[int, int, int], Optional[int]]

_pool_lock = threading.Lock()
_pool: Dict[Tuple[str, int], "XsdbPyClient"] = {}


class XsdbPyError(Exception):
    """Vitis xsdb Python API unavailable or hw_server request failed."""


def tile_to_mmio(col: int, row: int, offset: int) -> int:
    """Tile coordinates + byte offset -> 64-bit AIE MMIO address."""
    return AIE_MMIO_BASE + (col << _COL_SHIFT) + (row << _ROW_SHIFT) + offset


def parse_xsdb_target(target: str) -> Tuple[str, int]:
    """``xsdb://host:port`` or ``host:port`` -> ``(host, port)``."""
    t = (target or "").strip()
    if t.startswith("xsdb://"):
        t = t[len("xsdb://"):]
    host, _, port = t.partition(":")
    if not host:
        raise XsdbPyError(f"no host in xsdb target: {target!r}")
    return host, int(port or "3121")


def is_xsdb_target(target: Optional[str]) -> bool:
    return bool(target and str(target).strip().lower().startswith("xsdb://"))


def _import_xsdb():
    import sys
    cached = sys.modules.get("xsdb")
    if cached is not None and hasattr(cached, "start_debug_session"):
        return cached

    # vitis -s puts the worker script directory (…/transport/) on sys.path,
    # where our aiedbg/transport/xsdb.py shadows AMD's xsdb package.
    transport_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path = [p for p in sys.path
                if os.path.abspath(p or ".") != transport_dir]
    if cached is not None:
        del sys.modules["xsdb"]

    vitis_cli = os.path.join(os.environ.get("XILINX_VITIS", ""), "cli")
    if not vitis_cli or not os.path.isdir(vitis_cli):
        raise XsdbPyError("XILINX_VITIS not set — source Vitis settings64.sh")
    if vitis_cli not in sys.path:
        sys.path.insert(0, vitis_cli)

    try:
        import xsdb  # noqa: WPS433
    except ImportError as exc:
        raise XsdbPyError(
            "xsdb Python package not available — source Vitis settings"
        ) from exc
    if not hasattr(xsdb, "start_debug_session"):
        raise XsdbPyError(
            f"wrong xsdb module loaded from {getattr(xsdb, '__file__', xsdb)}"
        )
    return xsdb


def _select_apu(session) -> None:
    for filt in ("name=~*Cortex-A72*", "name=~*Cortex-A78*",
                 "name=~*Cortex-A9*", "name=~*Cortex-A*"):
        try:
            session.targets(filter=filt, set=True)
            return
        except Exception:
            continue
    session.targets(id=1)


def _worker_script() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "xsdb_py_worker.py")


class XsdbPySession:
    """One persistent hw_server connection using the Vitis xsdb Python API."""

    def __init__(self, host: str = "127.0.0.1", port: int = 3121) -> None:
        self._host = host
        self._port = int(port)
        self._xsdb = None
        self._session = None

    @classmethod
    def from_target(cls, target: str) -> "XsdbPySession":
        host, port = parse_xsdb_target(target)
        return cls(host, port)

    def connect(self) -> None:
        xsdb = _import_xsdb()
        self._xsdb = xsdb
        self._session = xsdb.start_debug_session()
        self._session.connect(url=f"TCP:{self._host}:{self._port}")
        _select_apu(self._session)

    def disconnect(self) -> None:
        if self._xsdb is not None:
            try:
                self._xsdb.dispose()
            except Exception:
                pass
        self._xsdb = None
        self._session = None

    def __enter__(self) -> "XsdbPySession":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.disconnect()

    def read_reg(self, col: int, row: int, addr: int) -> int:
        if self._session is None:
            raise XsdbPyError("not connected")
        mmio = tile_to_mmio(col, row, addr)
        result = self._session.mrd(mmio, "-f", "-v", word_size=4, size=1)
        if isinstance(result, int):
            return result & 0xFFFFFFFF
        return int(result[0]) & 0xFFFFFFFF

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        if self._session is None:
            raise XsdbPyError("not connected")
        mmio = tile_to_mmio(col, row, addr)
        self._session.mwr(mmio, words=int(value) & 0xFFFFFFFF, word_size=4, size=1)
        result = self._session.mrd(mmio, "-f", "-v", word_size=4, size=1)
        if isinstance(result, int):
            return result & 0xFFFFFFFF
        return int(result[0]) & 0xFFFFFFFF

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        if self._session is None:
            raise XsdbPyError("not connected")
        mmio = tile_to_mmio(col, row, addr)
        nwords = min(int(nwords), 256)
        result = self._session.mrd(mmio, "-f", "-v", word_size=4, size=nwords)
        if isinstance(result, int):
            return [result & 0xFFFFFFFF]
        return [int(w) & 0xFFFFFFFF for w in result]

    def read_phys_bin(self, addr: int, nbytes: int, path: str) -> int:
        """One ``mrd -b`` of ``nbytes`` at a physical address into ``path``."""
        if self._session is None:
            raise XsdbPyError("not connected")
        self._session.mrd(int(addr), "-f", "-b", word_size=4,
                          size=int(nbytes) // 4, file=path)
        return os.path.getsize(path)

    def read_mem_bin(self, col: int, row: int, addr: int, nbytes: int,
                     path: str) -> int:
        """Bulk tile-memory read: no 256-word cap, bytes straight to a file."""
        return self.read_phys_bin(tile_to_mmio(col, row, addr), nbytes, path)

    def targets_text(self) -> str:
        """The xsdb ``targets`` listing (it prints rather than returns)."""
        if self._session is None:
            raise XsdbPyError("not connected")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ret = self._session.targets()
        return buf.getvalue() if ret is None else str(ret)

    def stop_app(self, core_filter: Optional[str] = None) -> dict:
        """Halt the application core so the host can no longer touch the array.

        Returns its state, PC and backtrace as text, then reselects the target
        reads normally use.
        """
        sess = self._session
        if sess is None:
            raise XsdbPyError("not connected")
        # "--set" is a positional flag in the Python API: targets(set=True)
        # raises TypeError, which is why _select_apu always ends on id=1.
        filters = ([core_filter] if core_filter else
                   ["name=~*A72*#0", "name=~*A78*#0"])
        info: Dict[str, Optional[str]] = {"filter": None}
        for filt in filters:
            try:
                sess.targets("--set", filter=filt)
                info["filter"] = filt
                break
            except Exception:
                continue
        if info["filter"] is None:
            raise XsdbPyError("no application core matched %r" % filters)
        try:
            sess.stop()
        except Exception as exc:  # already stopped
            info["stop_error"] = str(exc)
        # rrd/backtrace print rather than return; capture what they print.
        for key, call in (("state", lambda: sess.state()),
                          ("pc", lambda: sess.rrd("pc")),
                          ("backtrace", lambda: sess.backtrace())):
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    ret = call()
                text = (buf.getvalue() if ret is None else str(ret)).strip()
                info[key] = text
            except Exception as exc:
                info[key + "_error"] = str(exc)
        _select_apu(sess)  # back to the target every other read goes through
        return info

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]],
    ) -> List[int]:
        return [self.read_reg(c, r, a) for c, r, a in reqs]

    def mem_read_fn(self) -> MemReadFn:
        def fn(phys_col: int, row: int, addr: int, nwords: int):
            try:
                return self.read_mem(phys_col, row, addr, nwords)
            except Exception:
                return None

        return fn

    def reg_read_fn(self) -> RegReadFn:
        def fn(phys_col: int, row: int, off: int):
            try:
                return self.read_reg(phys_col, row, off)
            except Exception:
                return None

        return fn


def _read_json_line(stream) -> dict:
    """Skip Vitis banner noise; return the next JSON object line."""
    while True:
        line = stream.readline()
        if not line:
            raise XsdbPyError("xsdb worker closed stdout")
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)


class XsdbPyClient:
    """Bridge for normal Python: one ``vitis -s`` worker, JSON line protocol."""

    def __init__(self, host: str, port: int = 3121, *, vitis: Optional[str] = None):
        self._host = host
        self._port = int(port)
        self._vitis = vitis or shutil.which("vitis")
        if not self._vitis:
            raise XsdbPyError("vitis not found in PATH — source Vitis settings64.sh")
        worker = _worker_script()
        if not os.path.isfile(worker):
            raise XsdbPyError(f"xsdb worker script not found: {worker}")
        src = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        env = os.environ.copy()
        env["AIEDBG_XSDB_HOST"] = self._host
        env["AIEDBG_XSDB_PORT"] = str(self._port)
        env["PYTHONPATH"] = os.pathsep.join(
            [p for p in (src, env.get("PYTHONPATH", "")) if p])
        self._proc = subprocess.Popen(
            [self._vitis, "-s", worker],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        line = self._proc.stdout.readline()
        if not line:
            err = (self._proc.stderr.read() if self._proc.stderr else "") or "no output"
            raise XsdbPyError(f"xsdb worker failed to start: {err}")
        # First line may be vitis banner; scan until JSON appears.
        msg = json.loads(line.strip()) if line.strip().startswith("{") else None
        if msg is None:
            msg = _read_json_line(self._proc.stdout)
        if not msg.get("ok"):
            raise XsdbPyError(msg.get("error") or "xsdb worker failed to connect")

    @classmethod
    def from_target(cls, target: str, **kwargs) -> "XsdbPyClient":
        host, port = parse_xsdb_target(target)
        return cls(host, port, **kwargs)

    def _request(self, req: dict) -> dict:
        if self._proc.stdin is None or self._proc.stdout is None:
            raise XsdbPyError("xsdb worker is not running")
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        return _read_json_line(self._proc.stdout)

    def read_reg(self, col: int, row: int, addr: int) -> int:
        resp = self._request({
            "cmd": "read_reg", "col": col, "row": row, "addr": addr,
        })
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "read_reg failed")
        return int(resp["value"]) & 0xFFFFFFFF

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        resp = self._request({
            "cmd": "write_reg",
            "col": col, "row": row, "addr": addr,
            "value": int(value) & 0xFFFFFFFF,
        })
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "write_reg failed")
        return int(resp["value"]) & 0xFFFFFFFF

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        resp = self._request({
            "cmd": "read_mem",
            "col": col, "row": row, "addr": addr, "nwords": nwords,
        })
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "read_mem failed")
        return [int(w) & 0xFFFFFFFF for w in resp["words"]]

    def read_mem_bin(self, col: int, row: int, addr: int, nbytes: int,
                     path: str) -> int:
        resp = self._request({
            "cmd": "read_mem_bin", "col": col, "row": row, "addr": addr,
            "nbytes": int(nbytes), "path": os.path.abspath(path),
        })
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "read_mem_bin failed")
        return int(resp["nbytes"])

    def read_phys_bin(self, addr: int, nbytes: int, path: str) -> int:
        resp = self._request({
            "cmd": "read_phys_bin", "addr": int(addr), "nbytes": int(nbytes),
            "path": os.path.abspath(path),
        })
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "read_phys_bin failed")
        return int(resp["nbytes"])

    def targets_text(self) -> str:
        resp = self._request({"cmd": "targets_text"})
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "targets_text failed")
        return resp["text"]

    def stop_app(self, core_filter: Optional[str] = None) -> dict:
        resp = self._request({"cmd": "stop_app", "filter": core_filter})
        if not resp.get("ok"):
            raise XsdbPyError(resp.get("error") or "stop_app failed")
        return resp["info"]

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]],
    ) -> List[int]:
        return [self.read_reg(c, r, a) for c, r, a in reqs]

    def mem_read_fn(self) -> MemReadFn:
        def fn(phys_col: int, row: int, addr: int, nwords: int):
            try:
                return self.read_mem(phys_col, row, addr, nwords)
            except Exception:
                return None

        return fn

    def reg_read_fn(self) -> RegReadFn:
        def fn(phys_col: int, row: int, off: int):
            try:
                return self.read_reg(phys_col, row, off)
            except Exception:
                return None

        return fn

    def close(self) -> None:
        if self._proc.stdin:
            try:
                self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                self._proc.stdin.flush()
            except Exception:
                pass
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()

    def __enter__(self) -> "XsdbPyClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def get_client(target: str) -> XsdbPyClient:
    """Return a cached long-lived client for ``xsdb://host:port``."""
    host, port = parse_xsdb_target(target)
    key = (host, port)
    with _pool_lock:
        client = _pool.get(key)
        if client is None:
            client = XsdbPyClient(host, port)
            _pool[key] = client
        return client


def close_client(target: str) -> None:
    host, port = parse_xsdb_target(target)
    key = (host, port)
    with _pool_lock:
        client = _pool.pop(key, None)
    if client is not None:
        client.close()


def close_all() -> None:
    with _pool_lock:
        clients = list(_pool.values())
        _pool.clear()
    for client in clients:
        client.close()
