"""Simulator debug-socket backend for AIE register access.

Both AIE simulators the debug UI drives — the AEG IPC simulator and the AIEHLC
``aiesim`` (``aie2pssimmsm``) model — bind a small Unix-domain *debug socket*
while they run and answer a ``READ32`` request for any absolute AIE address.
That is the same read primitive the board backends expose over TCP / JTAG, so a
simulator is just a third transport: this module wraps the socket in a
``SimBackend`` with the same surface as :class:`aiedbg.transport.xsdb.XsdbBackend`
(``read_reg`` / ``read_mem`` / ``read_regs_sequence`` / ``get_device_info``), and
the CLI reaches it through a ``sim://<socket-path>`` target.

Geometry comes from ``-d DEVICE`` like every other command (the socket serves
registers, not device info), and the base/column-shift/row-shift address params
are resolved from the artifacts the simulator drops next to its socket:

* ``dbg_info.json`` beside the socket — written by AIEHLC's ``runsim.sh``
  (``aiesim`` has no ``aie_control_config.json``);
* ``<example>/Work/ps/c_rts/aie_control_config.json`` — the AEG IPC flow;
* the ``AEG_SIM_*`` environment variables the daemon exports;
* the Gen2 defaults, as a last resort.

Writes are refused: the socket binds read-only unless the simulator was launched
with ``AIEHLC_DBG_ALLOW_WRITE=1``, and even then a write opcode is out of scope
for this read-only backend.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import threading
from typing import List, Optional, Tuple

from aiedbg.device.config import DEVICE_CONFIGS
from aiedbg.transport.baremetal import DeviceInfo


class SimError(Exception):
    """Error talking to a simulator debug socket."""


_IPC_READ32 = 0x11
_IPC_STATUS_OK = 0x00
_IPC_REQ_FMT = "<BxxxQI"
_IPC_RESP_FMT = "<BxxxxxxxQ"
_IPC_RESP_SIZE = struct.calcsize(_IPC_RESP_FMT)


def _recvall(sock: socket.socket, n: int) -> Optional[bytes]:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def sim_ipc_read32(socket_path: str, addr: int, *, timeout: float = 5.0) -> Optional[int]:
    """Send one READ32 over the debug socket; return the 32-bit value or None."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(socket_path)
        s.sendall(struct.pack(_IPC_REQ_FMT, _IPC_READ32, addr, 0))
        raw = _recvall(s, _IPC_RESP_SIZE)
        s.close()
        if raw is None or len(raw) < _IPC_RESP_SIZE:
            return None
        status, value = struct.unpack(_IPC_RESP_FMT, raw)
        return int(value) if status == _IPC_STATUS_OK else None
    except OSError:
        return None


def sim_ipc_ping(socket_path: str, *, timeout: float = 2.0) -> bool:
    """True if the debug socket is reachable (quick connect + close)."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(socket_path)
        s.close()
        return True
    except OSError:
        return False


def sim_tile_addr(phys_col: int, row: int, offset: int,
                  base_addr: int, col_shift: int, row_shift: int) -> int:
    """Absolute AIE address of a tile-relative register (matches the runtime)."""
    return base_addr + (phys_col << col_shift) + (row << row_shift) + offset


class SimIpcConn:
    """One reused connection to a simulator debug socket.

    The server's client handler loops on recv, so a single connection carries
    any number of requests -- but :func:`sim_ipc_read32` above opens and closes
    a socket per 32-bit register, and the simulator spawns a detached thread per
    accepted connection.  A switch scan is ~228 registers per tile over the whole
    grid, so one press of Scan cost the simulator several thousand
    connect/accept/thread-spawn/close cycles: enough to exhaust its threads or
    file descriptors and take the model down mid-scan.  Holding one connection
    makes a scan one accept instead of thousands.

    Reads are serialized by an internal lock: responses are unlabelled, so two
    threads sharing a connection would race for each other's values.

    This is the canonical implementation.  Every simulator read path should hold
    one of these for the life of a socket rather than reaching for the one-shot
    helper -- see :class:`SimBackend` (the ``sim://`` CLI target),
    ``patch_gdb_for_simulator`` (the aiegdb console and MCP server) and the debug
    UI daemon's ``sim_ipc_reg_read`` (every grid scan).
    """

    def __init__(self, path: str, timeout: float = 5.0) -> None:
        self.path = path
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        self._lock = threading.Lock()

    def _connect(self) -> socket.socket:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.path)
        self._sock = s
        return s

    def _drop(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def read32(self, addr: int) -> Optional[int]:
        """Value, or None if the socket is gone.  Reconnects once: the sim can
        be restarted under a long-lived daemon, and one stale fd must not poison
        every later read."""
        req = struct.pack(_IPC_REQ_FMT, _IPC_READ32, addr, 0)
        with self._lock:
            for attempt in (0, 1):
                try:
                    s = self._sock or self._connect()
                    s.sendall(req)
                    raw = _recvall(s, _IPC_RESP_SIZE)
                    if raw is None or len(raw) < _IPC_RESP_SIZE:
                        raise OSError("short response")
                    status, value = struct.unpack(_IPC_RESP_FMT, raw)
                    return int(value) if status == _IPC_STATUS_OK else None
                except OSError:
                    self._drop()
                    if attempt:
                        return None
        return None

    def close(self) -> None:
        with self._lock:
            self._drop()



def parse_sim_target(target: str) -> str:
    """``sim://<socket-path>`` -> the socket path.

    Absolute paths ride through as ``sim:///abs/path`` (empty authority). A
    trailing ``?...`` query is reserved for future address overrides and is
    ignored here.
    """
    prefix = "sim://"
    if not target.lower().startswith(prefix):
        raise ValueError(f"expected target starting with {prefix!r}, got {target!r}")
    rest = target[len(prefix):]
    path = rest.split("?", 1)[0]
    if not path:
        raise ValueError("empty socket path in sim:// target")
    return path



def _read_dbg_info(socket_path: str) -> Optional[dict]:
    """Parse a ``dbg_info.json`` sitting beside the socket (AIEHLC aiesim)."""
    d = os.path.dirname(socket_path) or "."
    cand = os.path.join(d, "dbg_info.json")
    try:
        with open(cand) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_aie_control_config(socket_path: str) -> Optional[Tuple[int, int, int]]:
    """Address params from ``<example>/Work/ps/c_rts/aie_control_config.json``.

    The socket lives at ``<example>/ipc/`` (IPC) or ``<example>/dbg/`` (aiesim),
    so the example dir is the socket's grandparent.
    """
    sock_dir = os.path.dirname(socket_path)
    example = os.path.dirname(sock_dir)
    cfg_path = os.path.join(example, "Work", "ps", "c_rts",
                            "aie_control_config.json")
    try:
        with open(cfg_path) as f:
            d = json.load(f)
        dc = d["aie_metadata"]["driver_config"]
        return (int(dc["base_address"]),
                int(dc["column_shift"]),
                int(dc["row_shift"]))
    except (OSError, KeyError, TypeError, ValueError):
        return None


def resolve_sim_addr_params(
    socket_path: str,
    base: Optional[int] = None,
    col_shift: Optional[int] = None,
    row_shift: Optional[int] = None,
) -> Tuple[int, int, int]:
    """Resolve ``(base, col_shift, row_shift)`` for a simulator socket.

    Explicit arguments win; then the socket's own ``dbg_info.json``; then the
    IPC ``aie_control_config.json``; then the ``AEG_SIM_*`` env; then Gen2
    defaults (0, 25, 20). Address params published by the simulator itself
    cannot drift from the ``.so`` that answers the reads.
    """
    if base is not None and col_shift is not None and row_shift is not None:
        return base, col_shift, row_shift

    info = _read_dbg_info(socket_path)
    if info:
        try:
            return (int(info["base_address"]),
                    int(info["column_shift"]),
                    int(info["row_shift"]))
        except (KeyError, TypeError, ValueError):
            pass

    ctrl = _read_aie_control_config(socket_path)
    if ctrl:
        return ctrl

    b = os.environ.get("AEG_SIM_BASE_ADDR", "").strip()
    c = os.environ.get("AEG_SIM_COL_SHIFT", "").strip()
    r = os.environ.get("AEG_SIM_ROW_SHIFT", "").strip()
    if b or c or r:
        try:
            return (int(b, 0) if b else 0,
                    int(c) if c else 25,
                    int(r) if r else 20)
        except ValueError:
            pass

    return 0, 25, 20


def dbg_info_writes_enabled(socket_path: str) -> bool:
    """Whether the simulator bound its socket to also accept writes."""
    info = _read_dbg_info(socket_path)
    return bool(info.get("writes_enabled")) if info else False



class SimBackend:
    """Register backend over a simulator debug socket.

    Mirrors :class:`aiedbg.transport.xsdb.XsdbBackend` so every command that
    already runs on the generic ``backend`` object (tile list, scan cores/dma/
    switch, reg read, mem read) runs on a simulator unchanged.
    """

    def __init__(
        self,
        socket_path: str,
        *,
        device_type: str,
        base: Optional[int] = None,
        col_shift: Optional[int] = None,
        row_shift: Optional[int] = None,
        timeout: float = 5.0,
    ) -> None:
        self.socket_path = socket_path
        self._device_type = (device_type or "").lower()
        if self._device_type not in DEVICE_CONFIGS:
            supported = ", ".join(sorted(DEVICE_CONFIGS))
            raise SimError(
                f"unknown device type {device_type!r}; supported: {supported}"
            )
        self._timeout = timeout
        self._base, self._col_shift, self._row_shift = resolve_sim_addr_params(
            socket_path, base, col_shift, row_shift)
        # One connection for the life of the backend: read_mem and
        # read_regs_sequence fan out into hundreds of reads, and a connection
        # each is what destabilises the simulator (see SimIpcConn).
        self._conn = SimIpcConn(socket_path, timeout=timeout)

    def read_reg(self, col: int, row: int, addr: int) -> int:
        a = sim_tile_addr(col, row, addr, self._base,
                          self._col_shift, self._row_shift)
        val = self._conn.read32(a)
        if val is None:
            raise SimError(
                f"READ32 failed at 0x{a:016x} (col={col} row={row} "
                f"off=0x{addr:x}); the simulator is not running or the socket "
                f"is stale"
            )
        return val & 0xFFFFFFFF

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        return [self.read_reg(col, row, addr + 4 * i) for i in range(nwords)]

    def reg_read_fn(self):
        """(col, row, off) -> int|None callback for readers that can address
        single registers.

        There is no bulk opcode on the debug socket, so :meth:`read_mem` is a
        per-word READ32 loop and every one of those words is a separate
        enqueue/SystemC-wake/drain cycle.  A caller that only needs a scattered
        subset of a block (the stream-switch scan needs 35-48 of a 228-word
        span) should take this and skip the rest rather than pay for the span.
        """
        def _read(col: int, row: int, off: int) -> Optional[int]:
            a = sim_tile_addr(col, row, off, self._base,
                              self._col_shift, self._row_shift)
            return self._conn.read32(a)
        return _read

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]]
    ) -> List[int]:
        return [self.read_reg(c, r, a) for (c, r, a) in reqs]

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        raise SimError(
            "register writes over the simulator debug socket are not supported "
            "(the socket binds read-only; relaunch the sim with "
            "AIEHLC_DBG_ALLOW_WRITE=1 to permit writes)"
        )

    def get_device_info(self) -> DeviceInfo:
        cfg = DEVICE_CONFIGS[self._device_type]
        return DeviceInfo(
            num_rows=cfg["rows"],
            num_cols=cfg["cols"],
            backend_id=f"sim-{self._device_type}",
        )

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SimBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
