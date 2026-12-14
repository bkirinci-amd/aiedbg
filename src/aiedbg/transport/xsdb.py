"""XSDB/hw_server backend for AIE register access via JTAG.

Uses a long-lived Vitis Python xsdb session (:mod:`aiedbg.transport.xsdb_py`)
instead of spawning ``xsdb -eval`` per read.  One ``vitis -s`` worker connects
once and serves every ``mrd``/``mwr`` for the lifetime of the backend.

Usage::

    aiedbg -t xsdb://HOST[:PORT] scan cores
"""

from __future__ import annotations

from typing import List, Tuple

from aiedbg.transport.baremetal import DeviceInfo
from aiedbg.device.config import DEVICE_CONFIGS
from aiedbg.transport import xsdb_py


class XsdbError(Exception):
    """Error communicating with XSDB or hw_server."""


class XsdbBackend:
    """XSDB backend backed by one persistent :class:`xsdb_py.XsdbPyClient`."""

    def __init__(
        self,
        host: str,
        port: int = 3121,
        *,
        device_type: str = "vek280",
        auto_detect_target: bool = False,
    ) -> None:
        self._host = host
        self._port = port
        self._device_type = device_type.lower()
        self._auto_detect_target = auto_detect_target
        self._client: xsdb_py.XsdbPyClient | None = None

        if self._device_type not in DEVICE_CONFIGS:
            supported = ", ".join(sorted(DEVICE_CONFIGS))
            raise ValueError(
                f"unknown device type {device_type!r}; supported: {supported}"
            )

        target = f"xsdb://{host}:{port}"
        try:
            self._client = xsdb_py.get_client(target)
        except xsdb_py.XsdbPyError as exc:
            raise XsdbError(str(exc)) from exc

    def _wrap(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except xsdb_py.XsdbPyError as exc:
            raise XsdbError(str(exc)) from exc

    def read_reg(self, col: int, row: int, addr: int) -> int:
        return self._wrap(self._client.read_reg, col, row, addr)

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        return self._wrap(self._client.write_reg, col, row, addr, value)

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        return self._wrap(self._client.read_mem, col, row, addr, nwords)

    def get_device_info(self) -> DeviceInfo:
        cfg = DEVICE_CONFIGS[self._device_type]
        return DeviceInfo(
            num_rows=cfg["rows"],
            num_cols=cfg["cols"],
            backend_id=f"xsdb-{self._device_type}",
        )

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]]
    ) -> List[int]:
        if not reqs:
            return []
        return self._wrap(self._client.read_regs_sequence, reqs)

    def close(self) -> None:
        """Drop this backend's reference; pooled clients stay open for reuse."""

    def __enter__(self) -> "XsdbBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
