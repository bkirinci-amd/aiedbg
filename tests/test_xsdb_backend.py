"""Unit tests for aiedbg.xsdb_backend (mock pexpect, no hardware needed)."""

from unittest.mock import MagicMock, patch

import pytest

from aiedbg.baremetal import AIE_MMIO_BASE
from aiedbg.xsdb_backend import XsdbBackend, XsdbError, _DEVICE_GEOMETRIES


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_mock_child():
    """Return a mock pexpect child that simulates XSDB prompts."""
    child = MagicMock()
    child.isalive.return_value = True
    child.expect.return_value = 0
    child.before = ""
    return child


def _patch_spawn(child):
    """Context manager that patches pexpect.spawn and shutil.which."""
    spawn_patch = patch("aiedbg.xsdb_backend.pexpect.spawn", return_value=child)
    which_patch = patch("aiedbg.xsdb_backend.shutil.which", return_value="/usr/bin/xsdb")
    return spawn_patch, which_patch


def _create_backend(child, device_type="vek280"):
    """Create an XsdbBackend with mocked pexpect."""
    spawn_p, which_p = _patch_spawn(child)
    with spawn_p, which_p:
        return XsdbBackend("10.23.224.213", 3121, device_type=device_type)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestInit:
    def test_creates_session_and_connects(self):
        child = _make_mock_child()
        be = _create_backend(child)
        # Should have called expect (initial prompt), then sendline connect
        assert child.sendline.call_count >= 1
        connect_call = child.sendline.call_args_list[0][0][0]
        assert "connect" in connect_call
        assert "10.23.224.213" in connect_call
        assert "3121" in connect_call
        be.close()

    def test_unknown_device_type_raises(self):
        child = _make_mock_child()
        with pytest.raises(ValueError, match="unknown device type"):
            _create_backend(child, device_type="nonexistent")

    def test_xsdb_not_in_path_raises(self):
        child = _make_mock_child()
        with patch("aiedbg.xsdb_backend.shutil.which", return_value=None):
            with pytest.raises(XsdbError, match="xsdb not found"):
                XsdbBackend("host", 3121)


class TestTileToMmio:
    def test_col0_row3(self):
        addr = XsdbBackend._tile_to_mmio(0, 3, 0x32004)
        expected = AIE_MMIO_BASE + (0 << 25) + (3 << 20) + 0x32004
        assert addr == expected

    def test_col25_row5(self):
        addr = XsdbBackend._tile_to_mmio(25, 5, 0x0)
        expected = AIE_MMIO_BASE + (25 << 25) + (5 << 20)
        assert addr == expected


class TestReadReg:
    def test_parses_mrd_output(self):
        child = _make_mock_child()
        be = _create_backend(child)
        # Simulate mrd output
        child.before = "0x20000C32004:   00000002\r\n"
        result = be.read_reg(0, 3, 0x32004)
        assert result == 2
        # Check that mrd command was sent
        mrd_call = child.sendline.call_args[0][0]
        assert "mrd -force" in mrd_call
        be.close()

    def test_bad_output_raises(self):
        child = _make_mock_child()
        be = _create_backend(child)
        child.before = "garbage output"
        with pytest.raises(XsdbError, match="mrd parse failed"):
            be.read_reg(0, 3, 0x32004)
        be.close()


class TestWriteReg:
    def test_writes_then_reads_back(self):
        child = _make_mock_child()
        be = _create_backend(child)
        # mwr returns nothing useful, then mrd readback
        call_count = [0]
        original_before = child.before

        def side_effect(*args, **kwargs):
            call_count[0] += 1
            # After the mwr, the next cmd will be mrd for readback
            if call_count[0] >= 2:
                child.before = "0x20000C32004:   DEADBEEF\r\n"
            return 0

        child.expect.side_effect = side_effect
        child.before = ""
        result = be.write_reg(0, 3, 0x32004, 0xDEADBEEF)
        assert result == 0xDEADBEEF
        be.close()


class TestReadMem:
    def test_multi_word_read(self):
        child = _make_mock_child()
        be = _create_backend(child)
        child.before = (
            "0x20000C32000:   00000001\r\n"
            "0x20000C32004:   00000002\r\n"
            "0x20000C32008:   00000003\r\n"
            "0x20000C3200C:   00000004\r\n"
        )
        result = be.read_mem(0, 3, 0x32000, 4)
        assert result == [1, 2, 3, 4]
        # Check nwords was passed to mrd
        mrd_call = child.sendline.call_args[0][0]
        assert "4" in mrd_call
        be.close()


class TestGetDeviceInfo:
    def test_vek280(self):
        child = _make_mock_child()
        be = _create_backend(child, device_type="vek280")
        info = be.get_device_info()
        assert info.num_cols == 38
        assert info.num_rows == 11
        assert "xsdb" in info.backend_id
        be.close()

    def test_vck190(self):
        child = _make_mock_child()
        be = _create_backend(child, device_type="vck190")
        info = be.get_device_info()
        assert info.num_cols == 50
        assert info.num_rows == 9
        be.close()


class TestReadRegsSequence:
    def test_batches_reads(self):
        child = _make_mock_child()
        be = _create_backend(child)
        # Each read_reg call will see this output
        child.before = "0x20000000000:   AABBCCDD\r\n"
        reqs = [(0, 3, 0x32004), (1, 3, 0x32004), (2, 3, 0x32004)]
        results = be.read_regs_sequence(reqs)
        assert len(results) == 3
        assert all(v == 0xAABBCCDD for v in results)
        be.close()


class TestContextManager:
    def test_closes_on_exit(self):
        child = _make_mock_child()
        be = _create_backend(child)
        be.close()
        # Should have sent disconnect and exit
        calls = [c[0][0] for c in child.sendline.call_args_list]
        assert "disconnect" in calls
        assert "exit" in calls


class TestDeviceGeometries:
    def test_all_known_devices(self):
        for device in ("vek280", "vck190", "vek385"):
            cols, rows = _DEVICE_GEOMETRIES[device]
            assert cols > 0
            assert rows > 0
