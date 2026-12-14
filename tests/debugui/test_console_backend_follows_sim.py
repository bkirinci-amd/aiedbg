"""The aiegdb console subprocess must follow the backend the daemon is on.

The console REPL resolves its transport once, at spawn. Before this was wired
up it was always spawned with `--target <jtag>` and no simulator socket, so
while a simulator held the array every typed `dma status` dialled the board and
came back "Connection refused" — a board fault message for a sim-only daemon
that has no board at all. These tests pin the two halves of the fix: the spawn
picks the live backend, and every backend flip drops the process that cached it.
"""

import types
import unittest
from unittest.mock import Mock, patch

from aiedbg.debugui import aiegdb
from aiedbg.debugui import schedule_debug_server as server


def _state(**kw):
    """A DebugState stand-in carrying only what _gdb_spawn/_gdb_drop read."""
    import threading
    st = types.SimpleNamespace(
        aiegdb="/path/to/aiegdb.py",
        startcol=0, device="pal", aie_version="2ps",
        workdir="/tmp/bundle", target="xsdb://board:3121",
        _sim_lock=threading.Lock(), _gdb_lock=threading.Lock(),
        _sim_ipc_ready=False, _sim_dbg_socket=None, _sim_addr_params=None,
        _gdb_proc=None, _gdb_scope="partition",
    )
    st.__dict__.update(kw)
    st._gdb_spawn = types.MethodType(server.DebugState._gdb_spawn, st)
    st._gdb_drop = types.MethodType(server.DebugState._gdb_drop, st)
    st._gdb_kill = server.DebugState._gdb_kill
    return st


class ConsoleSpawnBackendTest(unittest.TestCase):
    def _spawn(self, st):
        with patch.object(server.subprocess, "Popen") as popen, \
             patch.object(server, "_resolve_work_dir", return_value=None), \
             patch.object(server.threading, "Thread"), \
             patch.object(server.DebugState, "_gdb_read_until_marker",
                          return_value=""):
            st._gdb_read_until_marker = lambda *a, **k: ""
            st._gdb_spawn()
            return popen.call_args

    def test_hardware_spawn_carries_the_target_and_no_sim_socket(self):
        call = self._spawn(_state())
        cmd, kwargs = call.args[0], call.kwargs
        self.assertIn("--target", cmd)
        self.assertIn("xsdb://board:3121", cmd)
        self.assertNotIn("AEG_PS_IPC_DBG_SOCKET", kwargs["env"])

    def test_live_sim_spawn_uses_the_socket_and_withholds_the_target(self):
        st = _state(_sim_ipc_ready=True,
                    _sim_dbg_socket="/app/dbg/aiehlc_ps_1.sock.dbg",
                    _sim_addr_params=(2199023255552, 25, 20))
        call = self._spawn(st)
        cmd, env = call.args[0], call.kwargs["env"]
        self.assertNotIn("--target", cmd)
        self.assertEqual(env["AEG_PS_IPC_DBG_SOCKET"],
                         "/app/dbg/aiehlc_ps_1.sock.dbg")
        self.assertEqual(env["AEG_SIM_BASE_ADDR"], "2199023255552")
        self.assertEqual(env["AEG_SIM_COL_SHIFT"], "25")
        self.assertEqual(env["AEG_SIM_ROW_SHIFT"], "20")

    def test_stale_socket_env_is_cleared_when_the_sim_is_gone(self):
        with patch.dict(server.os.environ,
                        {"AEG_PS_IPC_DBG_SOCKET": "/stale.sock"}):
            _, kwargs = self._spawn(_state())
            self.assertNotIn("AEG_PS_IPC_DBG_SOCKET", kwargs["env"])


class ConsoleDropTest(unittest.TestCase):
    def test_backend_change_kills_the_console_so_it_respawns(self):
        proc = types.SimpleNamespace(
            poll=lambda: None, terminate=Mock(),
            wait=Mock(), kill=Mock())
        st = _state(_gdb_proc=proc)
        st._gdb_drop()
        proc.terminate.assert_called_once()
        self.assertIsNone(st._gdb_proc)

    def test_dropping_an_already_dead_console_is_a_no_op(self):
        proc = types.SimpleNamespace(
            poll=lambda: 0, terminate=Mock(),
            wait=Mock(), kill=Mock())
        st = _state(_gdb_proc=proc)
        st._gdb_drop()
        proc.terminate.assert_not_called()
        self.assertIsNone(st._gdb_proc)


class SimTransportTest(unittest.TestCase):
    def test_patch_installs_socket_reads(self):
        gdb = types.SimpleNamespace(_reg_read="jtag", _passthrough="jtag")
        with patch.object(aiegdb.SimIpcConn, "read32", return_value=0xABCD) as rd:
            ok = aiegdb.patch_gdb_for_simulator(
                gdb, dbg_socket="/app/dbg/s.sock",
                addr_params=(0x2000_0000, 25, 20))
            self.assertTrue(ok)
            self.assertEqual(gdb.sim_dbg_socket, "/app/dbg/s.sock")
            self.assertEqual(gdb._reg_read(3, 1, 0x1DF10), 0xABCD)
        addr = aiegdb.sim_tile_addr(3, 1, 0x1DF10, 0x2000_0000, 25, 20)
        rd.assert_called_once_with(addr)

    def test_patch_without_a_socket_leaves_the_jtag_transport_alone(self):
        gdb = types.SimpleNamespace(_reg_read="jtag", _passthrough="jtag")
        with patch.dict(aiegdb.os.environ, {}, clear=False):
            aiegdb.os.environ.pop("AEG_PS_IPC_DBG_SOCKET", None)
            self.assertFalse(aiegdb.patch_gdb_for_simulator(gdb))
        self.assertEqual(gdb._reg_read, "jtag")


class SimPassthroughTest(unittest.TestCase):
    """The read-only aiedbg passthroughs are served over the socket.

    They used to be refused wholesale, which was a capability claim the
    transport does not justify: `scan cores` is one PC read per core tile and
    `reg read` is a single word, both of which a READ32 socket can answer.
    Forwarding to aiedbg is still never allowed — it speaks only JTAG, so it
    would report the board named by --target while a simulator holds the array.
    """

    def _gdb(self, tiles):
        gdb = aiegdb.AieGdb(json_dir="/tmp/none", aie_version="2ps", startcol=0)
        gdb.no_tui = True
        gdb._tiles = tiles
        aiegdb.patch_gdb_for_simulator(
            gdb, dbg_socket="/app/dbg/s.sock", addr_params=(0, 25, 20))
        return gdb

    def _run(self, gdb, line):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            gdb.run_line(line)
        return buf.getvalue()

    def test_scan_cores_reads_each_core_tile_over_the_socket(self):
        with patch.object(aiegdb.SimIpcConn, "read32", return_value=0x00100000):
            gdb = self._gdb([{"loc": [4, 4], "type": "core",
                              "dma_channels": []}])
            out = self._run(gdb, "scan cores")
        self.assertIn("(4,4)", out)
        self.assertIn("done", out)

    def test_scan_dma_sweeps_unmapped_channels_and_stars_mapped_ones(self):
        gdb = self._gdb([{"loc": [4, 4], "type": "core",
                          "dma_channels": [{"direction": "mm2s",
                                            "channel": 1}]}])
        with patch.object(aiegdb, "sim_ipc_read32", return_value=0):
            out = self._run(gdb, "scan dma")
        self.assertIn("mm2s1*", out)
        self.assertIn("s2mm0", out)

    def test_reg_read_is_one_socket_read_not_an_aiedbg_subprocess(self):
        with patch.object(aiegdb.subprocess, "run") as sub, \
             patch.object(aiegdb.SimIpcConn, "read32", return_value=0x1234) as rd:
            gdb = self._gdb([])
            out = self._run(gdb, "reg read 3 1 0x1DF10")
        sub.assert_not_called()
        rd.assert_called_once()
        self.assertIn("0x00001234", out)

    def test_mem_read_loops_the_socket_read(self):
        with patch.object(aiegdb.SimIpcConn, "read32", return_value=0xAA) as rd:
            gdb = self._gdb([])
            out = self._run(gdb, "mem read 3 1 0x0 4")
        self.assertEqual(rd.call_count, 4)
        self.assertIn("0x000000AA", out)

    def test_a_write_is_refused_and_names_the_reason(self):
        gdb = self._gdb([])
        with patch.object(aiegdb.subprocess, "run") as sub:
            out = self._run(gdb, "reg write 3 1 0x1000 5")
        sub.assert_not_called()
        self.assertIn("read-only", out)
        self.assertIn("AIEHLC_DBG_ALLOW_WRITE=1", out)

    def test_callstack_show_is_refused_rather_than_dialling_the_board(self):
        gdb = self._gdb([])
        with patch.object(aiegdb.subprocess, "run") as sub:
            out = self._run(gdb, "callstack show 4 1")
        sub.assert_not_called()
        self.assertIn("not this sim", out)
        self.assertIn("callstack tiles", out)

    def test_callstack_tiles_is_served_offline(self):
        gdb = self._gdb([])
        with patch.object(aiegdb.subprocess, "run") as sub:
            self._run(gdb, "callstack tiles")
        forwarded = [c for c in sub.call_args_list
                     if any("callstack" in str(a) for a in c.args[0])]
        self.assertTrue(forwarded, "callstack tiles was not forwarded to aiedbg")
        self.assertIn("tiles", forwarded[-1].args[0])

    def test_partition_scope_status_asks_for_a_tile(self):
        gdb = self._gdb([])
        out = self._run(gdb, "status")
        self.assertIn("select a tile first", out)
        self.assertNotIn("no simulator equivalent", out)

    def test_reg_read_mmio_is_one_socket_read(self):
        with patch.object(aiegdb.subprocess, "run") as sub, \
             patch.object(aiegdb.SimIpcConn, "read32", return_value=0xABCD) as rd:
            gdb = self._gdb([])
            out = self._run(gdb, "reg read-mmio 0x20000338004")
        sub.assert_not_called()
        rd.assert_called_once()
        self.assertIn("0x0000ABCD", out)

    def test_named_register_read_resolves_over_the_socket(self):
        with patch.object(aiegdb.subprocess, "run") as sub, \
             patch.object(aiegdb.SimIpcConn, "read32", return_value=0x2) as rd:
            gdb = self._gdb([])
            out = self._run(gdb, "reg read 0 3 corestatus")
        sub.assert_not_called()
        rd.assert_called_once()
        self.assertIn("0x00000002", out)

    def test_array_wide_scan_switch_reads_the_design_not_the_whole_device(self):
        """It used to shell out to `aiedbg -t sim:// scan switch`, which walks
        the DEVICE grid from DEVICE_CONFIGS through SimBackend.read_mem — and
        that has no bulk opcode, so it read all 228 words of every tile's switch
        block one round trip at a time: ~18k reads, well past the console's
        deadline. Decoding needs 35-48 of those words on the tiles this design
        actually uses."""
        gdb = self._gdb([{"loc": [4, 4], "type": "core", "dma_channels": []}])
        reads = []

        def _rd(pcol, row, off):
            reads.append((pcol, row, off))
            return 0

        gdb._reg_read = _rd
        with patch.object(aiegdb.subprocess, "run") as sub:
            out = self._run(gdb, "scan switch")
        sub.assert_not_called()
        self.assertIn("stream_switch tiles=1", out)
        self.assertTrue(reads, "scan switch read nothing")
        self.assertEqual({(p, r) for p, r, _ in reads}, {(4, 4)})
        # Sparse register reads, not the 228-word block span.
        self.assertLess(len(reads), 60)

if __name__ == "__main__":
    unittest.main()
