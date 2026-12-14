"""Unit tests for Vitis xsdb Python transport helpers."""

import pytest

from aiedbg.debugui import switch_scan as ss
from aiedbg.transport import xsdb_py
from aiedbg.transport import xsdb as xsdb_be


def test_parse_xsdb_target():
    assert xsdb_py.parse_xsdb_target("xsdb://farm:3121") == ("farm", 3121)
    assert xsdb_py.parse_xsdb_target("10.0.0.1:3122") == ("10.0.0.1", 3122)
    assert xsdb_py.parse_xsdb_target("host") == ("host", 3121)


def test_parse_xsdb_target_rejects_empty_host():
    with pytest.raises(xsdb_py.XsdbPyError):
        xsdb_py.parse_xsdb_target("xsdb://")


def test_is_xsdb_target():
    assert xsdb_py.is_xsdb_target("xsdb://h:1")
    assert not xsdb_py.is_xsdb_target("baremetal://h")
    assert not xsdb_py.is_xsdb_target(None)


def test_tile_to_mmio():
    assert xsdb_py.tile_to_mmio(0, 3, 0x3F000) == 0x2000033F000


def test_read_tile_switch_uses_mem_read_fn():
    base, nwords = ss.block_span("core")
    words = [0] * nwords
    words[(0x3F004 - base) // 4] = 0x80000000 | 7

    calls = []

    def mem_read_fn(phys_col, row, addr, n):
        calls.append((phys_col, row, addr, n))
        return words

    decoded = ss.read_tile_switch("core", 4, 3, mem_read_fn=mem_read_fn)
    assert calls == [(4, 3, base, nwords)]
    assert decoded is not None
    en = [m for m in decoded["masters"] if m["enable"]]
    assert len(en) == 1
    assert en[0]["port"] == "DMA0"


class _FakeClient:
    def __init__(self):
        self.reads = []

    def read_reg(self, col, row, addr):
        self.reads.append(("reg", col, row, addr))
        return 0xDEADBEEF

    def read_mem(self, col, row, addr, nwords):
        self.reads.append(("mem", col, row, addr, nwords))
        return list(range(nwords))

    def read_regs_sequence(self, reqs):
        return [self.read_reg(c, r, a) for c, r, a in reqs]

    def mem_read_fn(self):
        return lambda c, r, a, n: self.read_mem(c, r, a, n)

    def reg_read_fn(self):
        return lambda c, r, a: self.read_reg(c, r, a)

    def close(self):
        pass


def test_xsdb_backend_uses_pooled_client(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(xsdb_py, "get_client", lambda _t: fake)
    be = xsdb_be.XsdbBackend("farm", 3121, device_type="vek280")
    assert be.read_reg(1, 2, 0x32004) == 0xDEADBEEF
    assert be.read_mem(1, 2, 0, 4) == [0, 1, 2, 3]
    assert be.read_regs_sequence([(1, 2, 0x10), (1, 2, 0x14)]) == [
        0xDEADBEEF, 0xDEADBEEF]


def test_aiediag_reg_read_uses_xsdb_client(monkeypatch):
    from aiedbg.debugui import aiediag

    fake = _FakeClient()
    monkeypatch.setattr(xsdb_py, "get_client", lambda _t: fake)
    val = aiediag.run_aiedbg_reg_read(0, 3, 0x32004, target="xsdb://h:3121")
    assert val == 0xDEADBEEF
    assert fake.reads[0] == ("reg", 0, 3, 0x32004)


def test_aiediag_mem_read_uses_xsdb_client(monkeypatch):
    from aiedbg.debugui import aiediag

    fake = _FakeClient()
    monkeypatch.setattr(xsdb_py, "get_client", lambda _t: fake)
    words = aiediag.run_aiedbg_mem_read(0, 3, 0x3F000, 8,
                                        target="xsdb://h:3121")
    assert words == list(range(8))
    assert fake.reads[0] == ("mem", 0, 3, 0x3F000, 8)


def test_xsdb_py_client_mem_read_fn(monkeypatch):
    class FakeProc:
        stdin_lines = []
        stdout_lines = [
            '{"ok": true, "ready": true}\n',
            '{"ok": true, "words": [1, 2, 3]}\n',
        ]

        def __init__(self, *a, **k):
            self.stdin = self
            self.stdout = self
            self.stderr = None

        def write(self, s):
            self.stdin_lines.append(s)

        def flush(self):
            pass

        def readline(self):
            return self.stdout_lines.pop(0)

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(xsdb_py.shutil, "which", lambda _: "/fake/vitis")
    monkeypatch.setattr(xsdb_py.os.path, "isfile", lambda _: True)
    monkeypatch.setattr(xsdb_py.subprocess, "Popen", FakeProc)

    client = xsdb_py.XsdbPyClient("host", 3121, vitis="/fake/vitis")
    fn = client.mem_read_fn()
    assert fn(0, 3, 0x3F000, 4) == [1, 2, 3]
    client.close()
