"""Parse helpers for aiedbg.baremetal (no live TCP)."""

import struct

import pytest

from aiedbg.baremetal import (
    AIE_MMIO_BASE,
    RESP_ERROR,
    RESP_SUCCESS,
    ProtocolError,
    build_get_device_info,
    build_read_reg,
    decompose_mmio_addr,
    parse_baremetal_target,
    parse_device_info_response,
    parse_read_mem_response,
    parse_read_reg_response,
)


def test_build_get_device_info():
    assert build_get_device_info() == struct.pack("<IB", 5, 0x01)


def test_parse_baremetal_target():
    h, p = parse_baremetal_target("baremetal://10.0.0.1")
    assert h == "10.0.0.1" and p == 5555
    h, p = parse_baremetal_target("baremetal://10.0.0.1:6000")
    assert h == "10.0.0.1" and p == 6000


def test_parse_device_info_success():
    payload = struct.pack("<IBxxxII32s", 48, RESP_SUCCESS, 11, 38, b"resnet_binary\0")
    info = parse_device_info_response(payload)
    assert info.num_rows == 11 and info.num_cols == 38
    assert info.backend_id == "resnet_binary"


def test_parse_device_info_error():
    msg = b"read_reg failed\0".ljust(64, b"\0")
    payload = struct.pack("<IB", 69, RESP_ERROR) + msg
    with pytest.raises(ProtocolError, match="read_reg"):
        parse_device_info_response(payload)


def test_build_read_reg():
    b = build_read_reg(3, 4, 0x100)
    assert struct.unpack_from("<IBIII", b, 0) == (17, 0x02, 3, 4, 0x100)


def test_parse_read_reg_success():
    payload = struct.pack("<IBI", 9, RESP_SUCCESS, 0xDEADBEEF)
    assert parse_read_reg_response(payload) == 0xDEADBEEF


def test_parse_read_reg_error():
    msg = b"nope\0".ljust(64, b"\0")
    payload = struct.pack("<IB", 69, RESP_ERROR) + msg
    with pytest.raises(ProtocolError, match="nope"):
        parse_read_reg_response(payload)


def test_parse_read_mem_success():
    payload = struct.pack("<IB3xI", 20, RESP_SUCCESS, 2) + struct.pack("<II", 0xAA, 0xBB)
    words = parse_read_mem_response(payload)
    assert words == [0xAA, 0xBB]


def test_decompose_mmio_addr_roundtrip():
    col, row, off = 7, 5, 0x32004
    full = AIE_MMIO_BASE + (col << 25) + (row << 20) + off
    assert decompose_mmio_addr(full) == (col, row, off)
