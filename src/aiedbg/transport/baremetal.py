"""TCP client for the baremetal debug-server binary protocol (length-prefixed frames, LE).

Purpose: Encode/decode opcodes 0x01–0x04 (device info, tile reg R/W, tile mem read) against
BOARD_IP:5555. Shared by ``python3 -m aiedbg`` and importable from tests/tools.

Usage: ``get_device_info``, ``read_reg``, ``write_reg``, ``read_mem``, MMIO helpers — see
``aiedbg/cli/main.py`` for CLI wiring.

Contract: Must stay aligned with ``example/resnet_debug_adapter/src/binary_protocol.h`` and
``debug_server.c`` on the board.
"""

from __future__ import annotations

import os
import socket
import struct
from dataclasses import dataclass
from typing import List, Tuple, Optional

CMD_GET_DEVICE_INFO = 0x01
CMD_READ_REG = 0x02
CMD_WRITE_REG = 0x03
CMD_READ_MEMORY = 0x04

RESP_SUCCESS = 0x00
RESP_ERROR = 0xFF

AIE_MMIO_BASE = 0x20000000000
_COL_SHIFT = 25
_ROW_SHIFT = 20


def _get_timeout(default: float) -> Optional[float]:
    """Get timeout value based on AIEDBG_NO_TIMEOUT environment variable.

    If AIEDBG_NO_TIMEOUT=1 is set, returns None (infinite timeout) to prevent
    AI agent debugging workflows from timing out and causing board disconnection.
    Otherwise returns the default timeout value.

    Args:
        default: Default timeout in seconds

    Returns:
        Timeout value in seconds, or None for infinite timeout
    """
    if os.environ.get('AIEDBG_NO_TIMEOUT') == '1':
        return None
    return default


_MMIO_LOW_MASK = 0xFFFFF


class ProtocolError(Exception):
    """Server returned RESP_ERROR or framing was invalid."""


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("connection closed while reading response")
        buf += chunk
    return bytes(buf)


def recv_frame(sock: socket.socket) -> bytes:
    hdr = _recv_exact(sock, 5)
    msg_len = struct.unpack_from("<I", hdr, 0)[0]
    if msg_len < 5:
        raise ProtocolError(f"invalid message length {msg_len}")
    rest = _recv_exact(sock, msg_len - 5) if msg_len > 5 else b""
    return hdr + rest


def _parse_error_message(frame: bytes) -> str:
    if len(frame) < 5:
        return "error response too short"
    raw = frame[5 : 5 + 64] if len(frame) >= 5 + 64 else frame[5:]
    return raw.split(b"\0", 1)[0].decode("ascii", errors="replace") or "unknown error"


@dataclass(frozen=True)
class DeviceInfo:
    num_rows: int
    num_cols: int
    backend_id: str


def build_get_device_info() -> bytes:
    return struct.pack("<IB", 5, CMD_GET_DEVICE_INFO)


def parse_device_info_response(frame: bytes) -> DeviceInfo:
    if len(frame) < 5:
        raise ProtocolError("response too short")
    _length, status = struct.unpack_from("<IB", frame, 0)
    if status == RESP_ERROR:
        raise ProtocolError(_parse_error_message(frame))
    if status != RESP_SUCCESS:
        raise ProtocolError(f"unexpected status 0x{status:02x}")
    if len(frame) < 48:
        raise ProtocolError(f"short device_info payload ({len(frame)} bytes)")
    _, _, num_rows, num_cols, backend = struct.unpack_from("<IBxxxII32s", frame, 0)
    name = backend.split(b"\0", 1)[0].decode("ascii", errors="replace")
    return DeviceInfo(num_rows=num_rows, num_cols=num_cols, backend_id=name)


def get_device_info(host: str, port: int = 5555, *, timeout: float = 10.0) -> DeviceInfo:
    actual_timeout = _get_timeout(timeout)
    with socket.create_connection((host, port), timeout=actual_timeout) as sock:
        sock.sendall(build_get_device_info())
        frame = recv_frame(sock)
    return parse_device_info_response(frame)


def parse_baremetal_target(target: str) -> Tuple[str, int]:
    """Parse ``baremetal://host`` or ``baremetal://host:port``."""
    prefix = "baremetal://"
    if not target.lower().startswith(prefix):
        raise ValueError(f"expected target starting with {prefix!r}, got {target!r}")
    rest = target[len(prefix) :]
    if not rest:
        raise ValueError("empty host in target URL")
    if ":" in rest:
        host, port_s = rest.rsplit(":", 1)
        return host.strip(), int(port_s.strip())
    return rest.strip(), 5555


def decompose_mmio_addr(full_addr: int) -> Tuple[int, int, int]:
    relative = full_addr - AIE_MMIO_BASE
    col = (relative >> _COL_SHIFT) & 0x1F
    row = (relative >> _ROW_SHIFT) & 0x1F
    offset = relative & _MMIO_LOW_MASK
    return col, row, offset


def build_read_reg(col: int, row: int, addr: int) -> bytes:
    return struct.pack("<IBIII", 17, CMD_READ_REG, col, row, addr)


def build_write_reg(col: int, row: int, addr: int, value: int) -> bytes:
    return struct.pack("<IBIIII", 21, CMD_WRITE_REG, col, row, addr, value)


def build_read_mem(col: int, row: int, addr: int, size_words: int) -> bytes:
    return struct.pack("<IBIIII", 21, CMD_READ_MEMORY, col, row, addr, size_words)


def parse_read_reg_response(frame: bytes) -> int:
    if len(frame) < 5:
        raise ProtocolError("response too short")
    status = frame[4]
    if status == RESP_ERROR:
        raise ProtocolError(_parse_error_message(frame))
    if status != RESP_SUCCESS:
        raise ProtocolError(f"unexpected status 0x{status:02x}")
    if len(frame) < 9:
        raise ProtocolError("short read_reg response")
    return struct.unpack_from("<I", frame, 5)[0]


def parse_read_mem_response(frame: bytes) -> List[int]:
    if len(frame) < 12:
        raise ProtocolError("short read_mem response")
    _length, status, num_words = struct.unpack_from("<IB3xI", frame, 0)
    if status == RESP_ERROR:
        raise ProtocolError(_parse_error_message(frame))
    if status != RESP_SUCCESS:
        raise ProtocolError(f"unexpected status 0x{status:02x}")
    off = 12
    words: List[int] = []
    for _ in range(num_words):
        if off + 4 > len(frame):
            break
        words.append(struct.unpack_from("<I", frame, off)[0])
        off += 4
    return words


def read_reg(host: str, port: int, col: int, row: int, addr: int, *, timeout: float = 10.0) -> int:
    actual_timeout = _get_timeout(timeout)
    with socket.create_connection((host, port), timeout=actual_timeout) as sock:
        sock.sendall(build_read_reg(col, row, addr))
        frame = recv_frame(sock)
    return parse_read_reg_response(frame)


def write_reg(
    host: str, port: int, col: int, row: int, addr: int, value: int, *, timeout: float = 10.0
) -> int:
    actual_timeout = _get_timeout(timeout)
    with socket.create_connection((host, port), timeout=actual_timeout) as sock:
        sock.sendall(build_write_reg(col, row, addr, value))
        frame = recv_frame(sock)
    return parse_read_reg_response(frame)


def read_mem(
    host: str, port: int, col: int, row: int, addr: int, nwords: int, *, timeout: float = 30.0
) -> List[int]:
    actual_timeout = _get_timeout(timeout)
    with socket.create_connection((host, port), timeout=actual_timeout) as sock:
        sock.sendall(build_read_mem(col, row, addr, nwords))
        frame = recv_frame(sock)
    return parse_read_mem_response(frame)


def read_reg_mmio(host: str, port: int, mmio_addr: int, *, timeout: float = 10.0) -> int:
    col, row, off = decompose_mmio_addr(mmio_addr)
    return read_reg(host, port, col, row, off, timeout=timeout)


def write_reg_mmio(
    host: str, port: int, mmio_addr: int, value: int, *, timeout: float = 10.0
) -> int:
    col, row, off = decompose_mmio_addr(mmio_addr)
    return write_reg(host, port, col, row, off, value, timeout=timeout)


def read_regs_sequence(
    host: str,
    port: int,
    reqs: List[Tuple[int, int, int]],
    *,
    timeout: float = 120.0,
) -> List[int]:
    """One TCP connection; send READ_REG for each (col, row, addr)."""
    out: List[int] = []
    actual_timeout = _get_timeout(timeout)
    with socket.create_connection((host, port), timeout=actual_timeout) as sock:
        for col, row, addr in reqs:
            sock.sendall(build_read_reg(col, row, addr))
            frame = recv_frame(sock)
            out.append(parse_read_reg_response(frame))
    return out
