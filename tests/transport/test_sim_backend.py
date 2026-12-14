"""Unit tests for the sim:// SimBackend transport.

The simulator debug socket answers READ32 for any absolute address, so the
backend is just address arithmetic + one socket read per register. These tests
pin the target parsing, the address-parameter resolution order, and that the
backend exposes the same read surface the CLI's generic dispatch expects."""

import json
import os

import pytest

from aiedbg.transport import sim as simmod
from aiedbg.transport.sim import SimBackend, SimError, parse_sim_target



def test_parse_sim_target_absolute_path():
    assert parse_sim_target("sim:///tmp/a/b.sock.dbg") == "/tmp/a/b.sock.dbg"


def test_parse_sim_target_strips_query():
    assert parse_sim_target("sim:///s.sock?base=0") == "/s.sock"


def test_parse_sim_target_rejects_wrong_scheme():
    with pytest.raises(ValueError):
        parse_sim_target("xsdb://host:3121")


def test_parse_sim_target_rejects_empty_path():
    with pytest.raises(ValueError):
        parse_sim_target("sim://")



def test_addr_params_explicit_win(tmp_path):
    sock = str(tmp_path / "x.sock.dbg")
    assert simmod.resolve_sim_addr_params(sock, 0x1000, 20, 15) == (0x1000, 20, 15)


def test_addr_params_from_dbg_info(tmp_path):
    (tmp_path / "dbg_info.json").write_text(json.dumps(
        {"base_address": 0x2000, "column_shift": 25, "row_shift": 20}))
    sock = str(tmp_path / "x.sock.dbg")
    assert simmod.resolve_sim_addr_params(sock) == (0x2000, 25, 20)


def test_addr_params_from_aie_control_config(tmp_path):
    example = tmp_path / "example"
    crts = example / "Work" / "ps" / "c_rts"
    crts.mkdir(parents=True)
    (crts / "aie_control_config.json").write_text(json.dumps(
        {"aie_metadata": {"driver_config": {
            "base_address": 0x30000, "column_shift": 25, "row_shift": 20}}}))
    ipc = example / "ipc"
    ipc.mkdir()
    sock = str(ipc / "x.sock.dbg")
    assert simmod.resolve_sim_addr_params(sock) == (0x30000, 25, 20)


def test_addr_params_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AEG_SIM_BASE_ADDR", "0x40000")
    monkeypatch.setenv("AEG_SIM_COL_SHIFT", "23")
    monkeypatch.setenv("AEG_SIM_ROW_SHIFT", "18")
    sock = str(tmp_path / "x.sock.dbg")
    assert simmod.resolve_sim_addr_params(sock) == (0x40000, 23, 18)


def test_addr_params_defaults(tmp_path, monkeypatch):
    for k in ("AEG_SIM_BASE_ADDR", "AEG_SIM_COL_SHIFT", "AEG_SIM_ROW_SHIFT"):
        monkeypatch.delenv(k, raising=False)
    sock = str(tmp_path / "nope.sock.dbg")
    assert simmod.resolve_sim_addr_params(sock) == (0, 25, 20)



def _backend(monkeypatch, tmp_path, reads):
    """A SimBackend whose socket reads come from `reads(addr)`; base 0, gen2."""
    monkeypatch.setattr(simmod.SimIpcConn, "read32",
                        lambda self, addr: reads(addr))
    return SimBackend(str(tmp_path / "x.sock.dbg"), device_type="pal",
                      base=0, col_shift=25, row_shift=20)


def test_read_reg_computes_address_and_masks(monkeypatch, tmp_path):
    seen = {}

    def reads(addr):
        seen["addr"] = addr
        return 0x1_DEADBEEF

    be = _backend(monkeypatch, tmp_path, reads)
    val = be.read_reg(3, 1, 0x38004)
    assert seen["addr"] == (3 << 25) + (1 << 20) + 0x38004
    assert val == 0xDEADBEEF


def test_read_reg_raises_on_socket_failure(monkeypatch, tmp_path):
    be = _backend(monkeypatch, tmp_path, lambda addr: None)
    with pytest.raises(SimError):
        be.read_reg(0, 3, 0x38004)


def test_read_mem_loops_word_addresses(monkeypatch, tmp_path):
    be = _backend(monkeypatch, tmp_path, lambda addr: addr & 0xFFFF)
    words = be.read_mem(0, 0, 0x100, 4)
    assert words == [0x100, 0x104, 0x108, 0x10C]


def test_read_regs_sequence(monkeypatch, tmp_path):
    be = _backend(monkeypatch, tmp_path, lambda addr: 0x7)
    assert be.read_regs_sequence([(0, 3, 0x0), (1, 3, 0x4)]) == [0x7, 0x7]


def test_write_reg_is_refused(monkeypatch, tmp_path):
    be = _backend(monkeypatch, tmp_path, lambda addr: 0)
    with pytest.raises(SimError):
        be.write_reg(0, 3, 0x1000, 5)


def test_get_device_info_geometry(monkeypatch, tmp_path):
    be = _backend(monkeypatch, tmp_path, lambda addr: 0)
    info = be.get_device_info()
    assert (info.num_cols, info.num_rows) == (12, 7)
    assert info.backend_id == "sim-pal"


def test_unknown_device_rejected(tmp_path):
    with pytest.raises(SimError):
        SimBackend(str(tmp_path / "x.sock.dbg"), device_type="nope")
