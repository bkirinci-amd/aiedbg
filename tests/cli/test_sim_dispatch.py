"""The aiedbg CLI reaches a simulator directly through a sim:// target.

These pin the endpoint resolution and the read-only command policy: geometry
comes from -d (so `tile list` needs no socket), and the three things a
read-only socket cannot do (writes, live `show` grids, callstack unwinds) are
refused with simulator-specific guidance rather than dialled at a board."""

import argparse

from aiedbg import api as _api
from aiedbg.cli import main as cli


def test_resolve_endpoint_recognizes_sim_target():
    scheme, host, port = _api.resolve_endpoint(target="sim:///tmp/x.sock.dbg")
    assert scheme == "sim"
    assert host == "/tmp/x.sock.dbg"


def _args(**kw):
    ns = argparse.Namespace(json=False)
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def test_sim_requires_device():
    assert cli._run_sim(_args(command="tile", tile_action="list"),
                        "/tmp/x.sock.dbg", "") == 2


def test_sim_tile_list_needs_no_socket(capsys):
    rc = cli._run_sim(_args(command="tile", tile_action="list"),
                      "/tmp/x.sock.dbg", "pal")
    assert rc == 0
    out = capsys.readouterr().out
    assert "backend=sim-pal" in out
    assert "tile(0,0)" in out


def test_sim_refuses_register_write(capsys):
    rc = cli._run_sim(_args(command="reg", reg_action="write"),
                      "/tmp/x.sock.dbg", "pal")
    assert rc == 2
    assert "read-only" in capsys.readouterr().err


def test_sim_refuses_live_show(capsys):
    rc = cli._run_sim(_args(command="show", show_action="cores"),
                      "/tmp/x.sock.dbg", "pal")
    assert rc == 2
    assert "scan cores" in capsys.readouterr().err


def test_sim_refuses_callstack(capsys):
    rc = cli._run_sim(_args(command="callstack", callstack_action="show"),
                      "/tmp/x.sock.dbg", "pal")
    assert rc == 2
    assert "callstack" in capsys.readouterr().err
