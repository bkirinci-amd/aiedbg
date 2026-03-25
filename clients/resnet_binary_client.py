#!/usr/bin/env python3
"""
Minimal client for example/resnet_debug_adapter binary protocol (TCP :5555).
Layout must match example/resnet_debug_adapter/src/binary_protocol.h (packed LE).
"""

from __future__ import annotations

import argparse
import socket
import struct
import sys
from typing import List, Tuple

CMD_GET_DEVICE_INFO = 0x01
CMD_READ_REG = 0x02
CMD_WRITE_REG = 0x03
CMD_READ_MEMORY = 0x04

RESP_SUCCESS = 0x00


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


def parse_read_reg(payload: bytes) -> Tuple[int, int]:
    if len(payload) < 9:
        raise ValueError("short read_reg resp")
    _length, status, value = struct.unpack_from("<IBI", payload, 0)
    return status, value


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


def main() -> int:
    p = argparse.ArgumentParser(description="ResNet binary AIE debug client")
    p.add_argument("host")
    p.add_argument("--port", type=int, default=5555)
    p.add_argument("--info", action="store_true")
    p.add_argument("--read-reg", nargs=3, metavar=("COL", "ROW", "ADDR"), type=lambda x: int(x, 0))
    p.add_argument("--write-reg", nargs=4, metavar=("COL", "ROW", "ADDR", "VALUE"), type=lambda x: int(x, 0))
    p.add_argument("--read-mem", nargs=4, metavar=("COL", "ROW", "ADDR", "SIZE_WORDS"), type=lambda x: int(x, 0))
    args = p.parse_args()

    with socket.create_connection((args.host, args.port), timeout=10.0) as s:
        if args.info:
            s.sendall(cmd_get_device_info())
            frame = recv_frame(s)
            st, rows, cols, backend = parse_device_info(frame)
            print(f"status=0x{st:02x} rows={rows} cols={cols} backend={backend}")
            return 0 if st == RESP_SUCCESS else 1
        if args.read_reg:
            col, row, addr = args.read_reg
            s.sendall(cmd_read_reg(col, row, addr))
            frame = recv_frame(s)
            st, val = parse_read_reg(frame)
            print(f"status=0x{st:02x} value=0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.write_reg:
            col, row, addr, value = args.write_reg
            s.sendall(cmd_write_reg(col, row, addr, value))
            frame = recv_frame(s)
            st, val = parse_read_reg(frame)
            print(f"status=0x{st:02x} value=0x{val:08x}")
            return 0 if st == RESP_SUCCESS else 1
        if args.read_mem:
            col, row, addr, size_words = args.read_mem
            s.sendall(cmd_read_mem(col, row, addr, size_words))
            frame = recv_frame(s)
            st, words = parse_read_mem(frame)
            print(f"status=0x{st:02x} words={len(words)}")
            for i, w in enumerate(words):
                print(f"  [{i:3d}] 0x{w:08x}")
            return 0 if st == RESP_SUCCESS else 1
        p.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
