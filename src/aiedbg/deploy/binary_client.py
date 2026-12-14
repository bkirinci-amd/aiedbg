#!/usr/bin/env python3
"""Standalone TCP probe for the baremetal debug server (:5555) — same protocol as ``aiedbg``.

Purpose: Low-level read/write and quick checks (``--info``, ``--tile-list``, ``--scan-cores``) when you want a
single script on ``~/`` after deploy. Used by ``aiedbg.deploy.attach`` for farm-side verification.
Same protocol as ``python3 -m aiedbg`` — run **locally** whenever your machine has TCP to ``BOARD_IP:5555``
(no SSH required per command). If you only have L3 from the farm, use one ``ssh -L`` tunnel or
farm TCP proxy when needed (see farm-proxy-setup.md) (default **10.10.70.10:5555**, or **127.0.0.1** and your forward port after **``ssh -L``**) — see **README.md** *Local TCP / tiles*.

Usage: Prefer ``python3 -m aiedbg`` for JSON/agent workflows. From the farm:
  ``ssh USER@FARM "python3 ~/resnet_binary_client.py BOARD_IP --info"``
  Writes need ``--confirm-write`` (can disturb a live graph).

Contract: Framing/opcodes match ``firmware/aiedbg_server/src/binary_protocol.h``; tile/core
summaries align with ``aiedbg/device/tiles.py`` and ``aiedbg/decode/core_status.py``.
"""

from __future__ import annotations


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import socket
import struct
import sys
from typing import List, Tuple, Union

CMD_GET_DEVICE_INFO = 0x01
CMD_READ_REG = 0x02
CMD_WRITE_REG = 0x03
CMD_READ_MEMORY = 0x04

RESP_SUCCESS = 0x00
RESP_ERROR = 0xFF

AIE_BASE = 0x20000000000
COL_SHIFT = 25
ROW_SHIFT = 20

# VEK280 AIEML row layout (xaie_hw_config.h): shim row 0, MemTile 1–2, AIE ≥3
_SHIM_ROW = 0
_MEM_ROWS = frozenset((1, 2))
_AIE_ROW_MIN = 3

CORE_STATUS_OFFSET = 0x00032004

# Core status bits (xaiengine/xaie_util_status.h)
_EN, _RST = 0, 1
_DONE, _ERR_HALT, _DBG_HALT = 20, 19, 16
_STALL_BITS = frozenset(
    {2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 15, 17, 18, 21}
)


def tile_kind_for_row(row: int) -> str:
    if row == _SHIM_ROW:
        return "shim"
    if row in _MEM_ROWS:
        return "memtile"
    if row >= _AIE_ROW_MIN:
        return "aie"
    return "unknown"


def _kind_label(kind: str) -> str:
    return {"shim": "Shim", "memtile": "MemTile", "aie": "AIE", "unknown": "Unknown"}.get(
        kind, kind
    )


def summarize_core_status(reg: int) -> str:
    if (reg & (1 << _EN)) == 0:
        return "disabled"
    if reg & (1 << _DONE):
        return "done"
    if reg & (1 << _ERR_HALT):
        return "error_halt"
    if reg & (1 << _DBG_HALT):
        return "debug_halt"
    if reg & (1 << _RST):
        return "reset"
    if any(reg & (1 << b) for b in _STALL_BITS):
        return "stalled"
    return "enabled"


def decompose_mmio_addr(full_addr: int) -> Tuple[int, int, int]:
    """Decompose a full MMIO address into (col, row, offset)."""
    relative = full_addr - AIE_BASE
    col = (relative >> COL_SHIFT) & 0x1F
    row = (relative >> ROW_SHIFT) & 0x1F
    offset = relative & 0xFFFFF
    return col, row, offset


def _pack_header(total_len: int, cmd: int) -> bytes:
    return struct.pack("<IB", total_len, cmd)


def cmd_get_device_info() -> bytes:
    return _pack_header(5, CMD_GET_DEVICE_INFO)


def cmd_read_reg(col: int, row: int, addr: int) -> bytes:
    return struct.pack("<IBIII", 17, CMD_READ_REG, col, row, addr)


def cmd_write_reg(col: int, row: int, addr: int, value: int) -> bytes:
    return struct.pack("<IBIIII", 21, CMD_WRITE_REG, col, row, addr, value)


def cmd_read_mem(col: int, row: int, addr: int, size_words: int) -> bytes:
    return struct.pack("<IBIIII", 21, CMD_READ_MEMORY, col, row, addr, size_words)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed")
        buf += chunk
    return bytes(buf)


def recv_frame(sock: socket.socket) -> bytes:
    hdr = recv_exact(sock, 5)
    msg_len = struct.unpack_from("<I", hdr, 0)[0]
    if msg_len < 5:
        raise ValueError(f"invalid length {msg_len}")
    rest = recv_exact(sock, msg_len - 5) if msg_len > 5 else b""
    return hdr + rest


def parse_device_info(payload: bytes) -> Tuple[int, int, int, str]:
    if len(payload) < 48:
        raise ValueError(f"short device_info {len(payload)}")
    _length, status, num_rows, num_cols, backend = struct.unpack_from(
        "<IBxxxII32s", payload, 0
    )
    name = backend.split(b"\0", 1)[0].decode("ascii", errors="replace")
    return status, num_rows, num_cols, name


def parse_rw_response(frame: bytes) -> Tuple[str, int, Union[int, str]]:
    """Parse resp_read_reg_t or resp_error_t. Returns (\"ok\"|\"error\", status, value|message)."""
    if len(frame) < 9:
        raise ValueError("short response frame")
    status = frame[4]
    if status == RESP_ERROR:
        if len(frame) < 5 + 64:
            raise ValueError("short error frame")
        msg = frame[5 : 5 + 64].split(b"\0", 1)[0].decode("ascii", errors="replace")
        return "error", status, msg
    value = struct.unpack_from("<I", frame, 5)[0]
    return "ok", status, value


def parse_read_mem(payload: bytes) -> Tuple[int, List[int]]:
    if len(payload) < 12:
        raise ValueError("short read_mem resp")
    _length, status, num_words = struct.unpack_from("<IB3xI", payload, 0)
    off = 12
    words = []
    for _ in range(num_words):
        if off + 4 > len(payload):
            break
        words.append(struct.unpack_from("<I", payload, off)[0])
        off += 4
    return status, words


def exchange_read_reg(s: socket.socket, col: int, row: int, addr: int) -> Tuple[int, int]:
    s.sendall(cmd_read_reg(col, row, addr))
    frame = recv_frame(s)
    kind, st, val = parse_rw_response(frame)
    if kind == "error":
        raise RuntimeError(str(val))
    assert isinstance(val, int)
    return st, val


def run_tile_list(host: str, port: int) -> int:
    with socket.create_connection((host, port), timeout=15.0) as s:
        s.sendall(cmd_get_device_info())
        frame = recv_frame(s)
        st, rows, cols, backend = parse_device_info(frame)
        if st != RESP_SUCCESS:
            print(f"status=0x{st:02x} get_device_info failed", file=sys.stderr)
            return 1
        print(f"device: rows={rows} cols={cols} backend={backend}")
        for row in range(rows):
            kind = tile_kind_for_row(row)
            label = _kind_label(kind)
            for col in range(cols):
                print(f"tile({col},{row})  {label}")
    return 0


def run_scan_cores(host: str, port: int) -> int:
    with socket.create_connection((host, port), timeout=120.0) as s:
        s.sendall(cmd_get_device_info())
        frame = recv_frame(s)
        st, rows, cols, backend = parse_device_info(frame)
        if st != RESP_SUCCESS:
            print(f"status=0x{st:02x} get_device_info failed", file=sys.stderr)
            return 1
        aie_tiles: List[Tuple[int, int]] = []
        for row in range(rows):
            if tile_kind_for_row(row) != "aie":
                continue
            for col in range(cols):
                aie_tiles.append((col, row))
        print(
            f"device: rows={rows} cols={cols} backend={backend} "
            f"aie_tiles={len(aie_tiles)} (core status @ 0x{CORE_STATUS_OFFSET:X})"
        )
        for col, row in aie_tiles:
            try:
                _st, reg = exchange_read_reg(s, col, row, CORE_STATUS_OFFSET)
            except RuntimeError as e:
                print(f"  tile({col},{row})  ERROR {e}", file=sys.stderr)
                return 1
            summary = summarize_core_status(reg)
            print(f"  tile({col},{row})  state={summary}  reg=0x{reg:08x}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        description="ResNet binary AIE debug client",
        epilog=(
            "Writes: use --read-reg / --read first to verify offset and intent. "
            "Repeating a write with --confirm-write is required."
        ),
    )
    p.add_argument("host")
    p.add_argument("--port", type=int, default=5555)
    p.add_argument("--info", action="store_true")
    p.add_argument("--tile-list", action="store_true", help="List tiles (kind from row rules + device size)")
    p.add_argument("--scan-cores", action="store_true", help="Read core status 0x32004 on every AIE tile")
    p.add_argument("--read-reg", nargs=3, metavar=("COL", "ROW", "ADDR"), type=lambda x: int(x, 0))
    p.add_argument("--write-reg", nargs=4, metavar=("COL", "ROW", "ADDR", "VALUE"), type=lambda x: int(x, 0))
    p.add_argument("--read-mem", nargs=4, metavar=("COL", "ROW", "ADDR", "SIZE_WORDS"), type=lambda x: int(x, 0))
    p.add_argument("--read", metavar="MMIO_ADDR", type=lambda x: int(x, 0),
                   help="Read register by full MMIO address (e.g. 0x20000332004)")
    p.add_argument("--write", nargs=2, metavar=("MMIO_ADDR", "VALUE"), type=lambda x: int(x, 0),
                   help="Write register by full MMIO address (requires --confirm-write)")
    p.add_argument(
        "--confirm-write",
        action="store_true",
        help="Acknowledge risk: required for --write-reg and --write (can corrupt live AIE state)",
    )
    args = p.parse_args()

    if args.tile_list:
        return run_tile_list(args.host, args.port)
    if args.scan_cores:
        return run_scan_cores(args.host, args.port)

    if args.write_reg and not args.confirm_write:
        print(
            "Refusing --write-reg without --confirm-write.\n"
            "  Writes use XAie_Write32 and can hang or corrupt the graph (locks, DMA, PCs).\n"
            "  1) Read the register with --read-reg COL ROW ADDR (or --read MMIO).\n"
            "  2) Double-check tile coordinates and offset against your map / docs.\n"
            "  3) Repeat this command with --confirm-write.",
            file=sys.stderr,
        )
        return 2
    if args.write and not args.confirm_write:
        print(
            "Refusing --write without --confirm-write.\n"
            "  Same risks as --write-reg; prefer tile-relative --read-reg first.\n"
            "  Repeat with --confirm-write after you are sure.",
            file=sys.stderr,
        )
        return 2

    with socket.create_connection((args.host, args.port), timeout=10.0) as s:
        if args.info:
            s.sendall(cmd_get_device_info())
            frame = recv_frame(s)
            st, rows, cols, backend = parse_device_info(frame)
            print(f"status=0x{st:02x} rows={rows} cols={cols} backend={backend}")
            return 0 if st == RESP_SUCCESS else 1
        if args.read is not None:
            col, row, offset = decompose_mmio_addr(args.read)
            s.sendall(cmd_read_reg(col, row, offset))
            frame = recv_frame(s)
            kind, st, val = parse_rw_response(frame)
            if kind == "error":
                print(f"error: {val}", file=sys.stderr)
                return 1
            assert isinstance(val, int)
            print(f"0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.write:
            full_addr, value = args.write
            col, row, offset = decompose_mmio_addr(full_addr)
            s.sendall(cmd_write_reg(col, row, offset, value))
            frame = recv_frame(s)
            kind, st, val = parse_rw_response(frame)
            if kind == "error":
                print(f"write failed: {val}", file=sys.stderr)
                return 1
            assert isinstance(val, int)
            print(f"readback=0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.read_reg:
            col, row, addr = args.read_reg
            s.sendall(cmd_read_reg(col, row, addr))
            frame = recv_frame(s)
            kind, st, val = parse_rw_response(frame)
            if kind == "error":
                print(f"error: {val}", file=sys.stderr)
                return 1
            assert isinstance(val, int)
            print(f"status=0x{st:02x} value=0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.write_reg:
            col, row, addr, value = args.write_reg
            s.sendall(cmd_write_reg(col, row, addr, value))
            frame = recv_frame(s)
            kind, st, val = parse_rw_response(frame)
            if kind == "error":
                print(f"write failed: {val}", file=sys.stderr)
                return 1
            assert isinstance(val, int)
            print(f"status=0x{st:02x} readback=0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.read_mem:
            col, row, addr, size_words = args.read_mem
            s.sendall(cmd_read_mem(col, row, addr, size_words))
            frame = recv_frame(s)
            st = frame[4] if len(frame) > 4 else 0xFF
            if st == RESP_ERROR:
                msg = frame[5 : 5 + 64].split(b"\0", 1)[0].decode("ascii", errors="replace")
                print(f"error: {msg}", file=sys.stderr)
                return 1
            st2, words = parse_read_mem(frame)
            print(f"status=0x{st2:02x} words={len(words)}")
            for i, w in enumerate(words):
                print(f"  [{i:3d}] 0x{w:08x}")
            return 0 if st2 == RESP_SUCCESS else 1
        p.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
