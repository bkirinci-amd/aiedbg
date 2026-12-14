import os
import sys

from aiedbg.debugui import schedule_debug_server as server


def test_aiegdb_local_commands_do_not_require_live_transport():
    for command in ("", "help", "where", "target tile 4 4", "channels"):
        assert not server._aiegdb_needs_live_transport(command)


def test_aiegdb_register_commands_require_live_transport():
    for command in ("dma status", "pc", "reg read 0x1df10", "tile list"):
        assert server._aiegdb_needs_live_transport(command)


def test_aiesim_error_points_at_run_not_at_a_missing_capability():
    message = server._AIESIM_LIVE_ERROR
    assert "debug socket" in message
    assert "Run" in message


def test_sim_only_error_points_at_starting_the_simulator():
    message = server._SIM_ONLY_LIVE_ERROR
    assert message == "Press Run and wait until the debug socket is up"
