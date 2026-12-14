import socket
import threading
from http.server import BaseHTTPRequestHandler

import pytest

from aiedbg.debugui import schedule_debug_server as server


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture
def hold():
    """Occupy a port for the duration of a test, and report which one."""
    held = []

    def _hold():
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        held.append(s)
        return s.getsockname()[1]

    yield _hold
    for s in held:
        s.close()


def _serve(host, port, **kw):
    srv, actual = server.make_server(host, port, _Handler, **kw)
    try:
        return actual
    finally:
        srv.server_close()


def test_a_free_port_is_used_as_is():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    assert _serve("127.0.0.1", free) == free


def test_a_default_port_held_by_this_user_moves_up(hold):
    """The collision the tutorial relies on: a second daemon with no --port."""
    port = hold()
    assert _serve("127.0.0.1", port, explicit=False) > port


def test_an_explicit_port_held_by_this_user_is_fatal(hold):
    port = hold()
    with pytest.raises(SystemExit) as e:
        _serve("127.0.0.1", port, explicit=True)
    assert e.value.code == 1


def test_the_explicit_error_names_the_port_and_a_remedy(hold, capsys):
    port = hold()
    with pytest.raises(SystemExit):
        _serve("127.0.0.1", port, explicit=True)
    err = capsys.readouterr().err
    assert str(port) in err
    assert "--port" in err


def test_the_scan_steps_over_a_run_of_held_ports(hold):
    """Ports are skipped on being busy, not on who owns them."""
    first = hold()
    blocked = {first}
    extra = []
    for _ in range(6):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", first + len(extra) + 1))
        except OSError:
            s.close()
            break
        s.listen(1)
        extra.append(s)
        blocked.add(s.getsockname()[1])
    try:
        got = _serve("127.0.0.1", first, explicit=False)
    finally:
        for s in extra:
            s.close()
    assert got > first
    assert got not in blocked


def test_giving_up_after_max_scan_exits_rather_than_hanging(hold):
    port = hold()
    with pytest.raises(SystemExit) as e:
        _serve("127.0.0.1", port, max_scan=0, explicit=False)
    assert e.value.code == 1


def test_the_default_port_is_the_documented_one():
    assert server._DEFAULT_HTTP_PORT == 8091
