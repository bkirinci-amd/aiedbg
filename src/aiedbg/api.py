"""Public Python API for aiedbg — typed, exception-safe, MCP-ready.

This module is the **stable programmatic interface** for aiedbg. It owns:

* the exception hierarchy (``AiedbgError`` and subtypes),
* typed dataclass return values with ``to_dict()`` for JSON serialisation,
* ``ConnectionManager`` wrapping both the baremetal TCP and XSDB backends,
* every public operation as a keyword-only Python function.

The MCP server in ``aiedbg.mcp.server`` is a thin shim around this module.
The CLI in ``aiedbg.cli.main`` may gradually adopt these functions.

Design contract:

* **Functions raise on failure** — they never return error strings.
  ``device_status()`` is the sole exception: it returns ``alive=False``
  instead of raising when the device is unreachable.
* **Return values are dataclasses** with ``to_dict()`` for cheap JSON output.
* **Optional deps** (pyte, Pillow) are lazy-imported inside functions that
  need them.  ``import aiedbg.api`` never requires them.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

from aiedbg.transport import baremetal
from aiedbg.decode.core_status import (
    CORE_STATUS_OFFSET,
    flags_from_core_status,
    summarize_core_status,
)
from aiedbg.device.config import DEVICE_CONFIGS, get_core_status_offset
from aiedbg.device.tiles import enumerate_tiles

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class AiedbgError(Exception):
    """Base exception for every aiedbg API failure."""


class ConnectionFailedError(AiedbgError):
    """Could not establish or maintain a connection to the target."""


class DeviceNotFoundError(AiedbgError):
    """No board/device could be resolved via auto-discovery or explicit target."""


class RegisterNotFoundError(AiedbgError):
    """Named register lookup produced no match."""


class ProtocolError(AiedbgError):
    """Backend returned malformed or error data."""


class TimeoutError(AiedbgError):  # noqa: A001 — intentional shadow
    """Operation exceeded its timeout."""


class ReadOnlyTargetError(AiedbgError):
    """The target cannot perform this operation (``replay://`` captures are
    read-only and have no live device behind them)."""


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TileEntry:
    col: int
    row: int
    kind: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TileListResult:
    num_rows: int
    num_cols: int
    backend_id: str
    backend: str
    tiles: List[TileEntry]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "tile list",
            "backend": self.backend,
            "device": {
                "num_rows": self.num_rows,
                "num_cols": self.num_cols,
                "backend_id": self.backend_id,
            },
            "tiles": [t.to_dict() for t in self.tiles],
        }


@dataclass(frozen=True)
class CoreEntry:
    col: int
    row: int
    state: str
    core_status_reg: int
    flags: Optional[List[str]] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "col": self.col,
            "row": self.row,
            "state": self.state,
            "core_status_reg": self.core_status_reg,
        }
        if self.flags is not None:
            d["flags"] = self.flags
        return d


@dataclass(frozen=True)
class ScanCoresResult:
    cores: List[CoreEntry]
    core_status_offset: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "scan cores",
            "core_status_offset": self.core_status_offset,
            "cores": [c.to_dict() for c in self.cores],
        }


@dataclass(frozen=True)
class DmaScanResult:
    device: str
    tiles: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "scan dma",
            "device": self.device,
            "tiles": self.tiles,
        }


@dataclass(frozen=True)
class RegisterReadResult:
    col: int
    row: int
    addr: int
    value: int
    value_hex: str
    register_name: Optional[str] = None
    event_decode: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "command": "reg read",
            "col": self.col,
            "row": self.row,
            "addr": self.addr,
            "value": self.value,
            "value_hex": self.value_hex,
        }
        if self.register_name is not None:
            d["register_name"] = self.register_name
        if self.event_decode is not None:
            d["event_decode"] = self.event_decode
        return d


@dataclass(frozen=True)
class RegisterWriteResult:
    col: int
    row: int
    addr: int
    written: int
    readback: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MemoryReadResult:
    col: int
    row: int
    addr: int
    words: List[int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "mem read",
            "col": self.col,
            "row": self.row,
            "addr": self.addr,
            "num_words": len(self.words),
            "words": self.words,
            "hex": [f"0x{w:08X}" for w in self.words],
        }


@dataclass(frozen=True)
class DeviceStatus:
    alive: bool
    backend: str
    host: str
    port: int
    num_rows: Optional[int] = None
    num_cols: Optional[int] = None
    backend_id: Optional[str] = None
    latency_ms: Optional[float] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d = {k: v for k, v in d.items() if v is not None}
        d["alive"] = self.alive
        return d


@dataclass(frozen=True)
class RegisterLookupMatch:
    module: str
    register: str
    offset: str
    score: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RegisterLookupResult:
    device: str
    scope: str
    query: str
    best: RegisterLookupMatch
    matches: List[RegisterLookupMatch]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "reg lookup",
            "device": self.device,
            "scope": self.scope,
            "query": self.query,
            "best": self.best.to_dict(),
            "matches": [m.to_dict() for m in self.matches],
        }


@dataclass(frozen=True)
class ScreenshotResult:
    path: str
    width: int
    height: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Board reservation (persistent systest session)
# ---------------------------------------------------------------------------


import threading


@dataclass
class ReservationStatus:
    active: bool
    board: str
    farm_host: Optional[str] = None
    pid: Optional[int] = None
    log: str = ""
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d = {k: v for k, v in d.items() if v is not None}
        d["active"] = self.active
        return d


class _BoardReservation:
    """Holds a single systest reservation in a background pexpect process."""

    def __init__(self) -> None:
        self._proc: Any = None
        self._board: str = ""
        self._farm_host: Optional[str] = None
        self._log_lines: List[str] = []
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error: Optional[str] = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.isalive()

    def reserve(self, board: str, *, timeout: float = 120.0) -> ReservationStatus:
        """Start a systest reservation. Blocks until Systest# prompt or timeout."""
        import pexpect as _pexpect

        with self._lock:
            if self._proc is not None and self._proc.isalive():
                return ReservationStatus(
                    active=True, board=self._board,
                    farm_host=self._farm_host,
                    pid=self._proc.pid,
                    log="\n".join(self._log_lines[-20:]),
                    error="Reservation already active. Release first.",
                )
            self._board = board
            self._farm_host = None
            self._log_lines = []
            self._ready.clear()
            self._error = None

        cmd = f"/proj/systest/bin/systest {board}"
        try:
            proc = _pexpect.spawn(cmd, timeout=timeout, encoding="utf-8")
        except Exception as e:
            return ReservationStatus(
                active=False, board=board,
                error=f"Failed to start systest: {e}",
            )

        with self._lock:
            self._proc = proc

        EOF = _pexpect.EOF
        TIMEOUT = _pexpect.TIMEOUT

        def _reader() -> None:
            """Background thread reading systest output until prompt or death."""
            try:
                while proc.isalive():
                    try:
                        idx = proc.expect(
                            [r'Systest#', r'<<Starting on (\S+)>>', TIMEOUT, EOF],
                            timeout=10,
                        )
                    except EOF:
                        break
                    except TIMEOUT:
                        continue
                    except Exception:
                        break

                    before = proc.before or ""
                    with self._lock:
                        for line in before.splitlines():
                            line = line.strip()
                            if line:
                                self._log_lines.append(line)

                    if idx == 0:
                        with self._lock:
                            self._log_lines.append("Systest#")
                        self._ready.set()
                    elif idx == 1:
                        farm = proc.match.group(1) if proc.match else None  # type: ignore[union-attr]
                        with self._lock:
                            self._farm_host = farm
                    elif idx == 3:
                        break
            except Exception as e:
                with self._lock:
                    self._error = str(e)

        t = threading.Thread(target=_reader, daemon=True, name=f"systest-{board}")
        t.start()

        self._ready.wait(timeout=timeout)

        with self._lock:
            if self._error:
                return ReservationStatus(
                    active=False, board=board, error=self._error,
                    log="\n".join(self._log_lines[-20:]),
                )
            return ReservationStatus(
                active=proc.isalive(),
                board=board,
                farm_host=self._farm_host,
                pid=proc.pid if proc.isalive() else None,
                log="\n".join(self._log_lines[-20:]),
            )

    def status(self) -> ReservationStatus:
        with self._lock:
            return ReservationStatus(
                active=self._proc is not None and self._proc.isalive(),
                board=self._board,
                farm_host=self._farm_host,
                pid=self._proc.pid if self._proc and self._proc.isalive() else None,
                log="\n".join(self._log_lines[-20:]),
            )

    def release(self) -> ReservationStatus:
        """Send 'exit' to systest and tear down the process."""
        import pexpect as _pexpect

        with self._lock:
            proc = self._proc
            board = self._board

        if proc is None or not proc.isalive():
            return ReservationStatus(active=False, board=board, log="No active reservation")

        try:
            proc.sendline("exit")
            proc.expect([_pexpect.EOF, _pexpect.TIMEOUT], timeout=15)
        except Exception:
            pass
        finally:
            if proc.isalive():
                proc.terminate(force=True)

        with self._lock:
            self._proc = None
            self._log_lines.append("--- reservation released ---")
            return ReservationStatus(
                active=False, board=board,
                farm_host=self._farm_host,
                log="\n".join(self._log_lines[-20:]),
            )


_reservation = _BoardReservation()


def reserve_board(*, board: str, timeout: float = 120.0) -> ReservationStatus:
    """Reserve a board via systest. Keeps the reservation alive in the background.

    The reservation persists until ``release_board()`` is called or the
    MCP server exits. Only one board can be reserved at a time.
    """
    _refuse_on_replay("reserve_board")
    return _reservation.reserve(board, timeout=timeout)


def reservation_status() -> ReservationStatus:
    """Check the current board reservation status."""
    return _reservation.status()


def release_board() -> ReservationStatus:
    """Release the current board reservation (sends 'exit' to systest)."""
    _refuse_on_replay("release_board")
    return _reservation.release()


# ---------------------------------------------------------------------------
# Replay targets (offline captured state)
# ---------------------------------------------------------------------------


def _replay_target(target: Optional[str] = None) -> Optional[str]:
    """The replay target in effect (explicit, else ``AIEDBG_TARGET``), or None."""
    from aiedbg.transport.replay import is_replay_target
    t = (target or os.environ.get("AIEDBG_TARGET") or "").strip()
    return t if is_replay_target(t) else None


def _refuse_on_replay(what: str, target: Optional[str] = None) -> None:
    """Raise ReadOnlyTargetError when a replay target is in effect."""
    t = _replay_target(target)
    if t:
        from aiedbg.transport.replay import refusal
        raise ReadOnlyTargetError(refusal(what, t))


def _default_device(target: Optional[str], device_type: Optional[str]) -> Optional[str]:
    """Explicit device_type, else the replay capture's device, else None."""
    if device_type:
        return device_type
    t = _replay_target(target)
    if not t:
        return None
    from aiedbg.transport.replay import get_backend
    try:
        return get_backend(t).device_type
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Connection resolution (extracted from __main__.py)
# ---------------------------------------------------------------------------


def test_proxy_connection(host: str, port: int, *, timeout: float = 2.0) -> bool:
    """Test if a proxy port is responding on a farm host."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return True
    except (socket.error, OSError):
        return False


def test_ssh_access(host: str, *, timeout: float = 5.0) -> Tuple[bool, str]:
    """Test if SSH key-based auth works to a host.

    Returns ``(success, message)``.  Does not attempt password auth —
    uses ``BatchMode=yes`` so it fails immediately if keys aren't set up.
    """
    import glob
    has_key = bool(glob.glob(os.path.expanduser("~/.ssh/id_*")))

    try:
        result = subprocess.run(
            [
                "ssh", "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=" + str(int(timeout)),
                "-o", "StrictHostKeyChecking=no",
                host, "echo", "ok",
            ],
            capture_output=True, text=True, timeout=timeout + 2,
        )
        if result.returncode == 0 and "ok" in result.stdout:
            return True, "SSH key auth works"

        board_hint = ""
        if any(farm in host for farm in (
            "muscaria", "truffle", "galerina", "chanterelle", "bolete",
            "morel", "gomphus", "crimini", "portobello",
        )):
            board_hint = (
                f"\n\nNote: Farm hosts require a board reservation before SSH works.\n"
                f"  Reserve first:  /proj/systest/bin/systest <board-name>\n"
                f"  Example:        /proj/systest/bin/systest vek280-4"
            )

        if has_key:
            steps = (
                f"SSH key exists but auth failed for {host}. "
                f"Possible causes:\n"
                f"  - Board not reserved (run: /proj/systest/bin/systest <board-name>)\n"
                f"  - Public key not on host (run: ssh-copy-id {host})\n"
                f"Verify with:\n"
                f"  ssh {host} echo ok"
                f"{board_hint}"
            )
        else:
            steps = (
                f"SSH key auth not configured for {host}. "
                f"Run these commands to set up:\n"
                f"  1. Reserve board:   /proj/systest/bin/systest <board-name>\n"
                f"  2. Generate a key:  ssh-keygen -t rsa -f ~/.ssh/id_rsa\n"
                f"  3. Push to host:    ssh-copy-id {host}\n"
                f"  4. Verify:          ssh {host} echo ok"
                f"{board_hint}"
            )
        return False, steps
    except subprocess.TimeoutExpired:
        return False, f"SSH to {host} timed out after {timeout}s"
    except FileNotFoundError:
        return False, "ssh not found in PATH"
    except Exception as e:
        return False, f"SSH test failed: {e}"


def auto_discover_board(*, silent: bool = False) -> Optional[Tuple[str, str, int]]:
    """Auto-discover an active board and farm host using cluster-ping.

    Returns:
        ``(device_type, farm_host, port)`` or ``None`` if no board found.
    """
    for device_type in DEVICE_CONFIGS:
        try:
            result = subprocess.run(
                ["/proj/systest/bin/cluster-ping", device_type],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                continue

            current_user = os.getenv("USER", "unknown")
            user_boards: List[Tuple[str, str]] = []
            recent_boards: List[Tuple[str, str]] = []
            available_boards: List[Tuple[str, str]] = []

            for line in result.stdout.splitlines():
                line = line.strip()
                if not line or "hostname" in line or device_type not in line:
                    continue
                parts = line.split()
                if len(parts) < 3:
                    continue
                board_name, farm_host = parts[0], parts[1]
                status_info = " ".join(parts[2:])

                if current_user in status_info:
                    user_boards.append((board_name, farm_host))
                elif "muscaria18" in farm_host and "ok" in status_info:
                    recent_boards.append((board_name, farm_host))
                elif "ok" in status_info:
                    available_boards.append((board_name, farm_host))

            for board_name, farm_host in user_boards + recent_boards + available_boards:
                if test_proxy_connection(farm_host, 15555):
                    if not silent:
                        print(f"Auto-discovered active board: {board_name} on {farm_host}:15555")
                    return device_type, farm_host, 15555

        except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
            continue

    return None


def parse_xsdb_target(target: str) -> Tuple[str, int]:
    """Parse ``xsdb://host`` or ``xsdb://host:port``."""
    prefix = "xsdb://"
    if not target.lower().startswith(prefix):
        raise ValueError(f"expected target starting with {prefix!r}, got {target!r}")
    rest = target[len(prefix):]
    if not rest:
        raise ValueError("empty host in xsdb target URL")
    if ":" in rest:
        host, port_s = rest.rsplit(":", 1)
        return host.strip(), int(port_s.strip())
    return rest.strip(), 3121


def resolve_endpoint(
    *,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
) -> Tuple[str, str, int]:
    """Resolve connection target. Returns ``(scheme, host, port)``.

    Resolution order:
        1. Explicit ``target`` (or ``AIEDBG_TARGET`` env var)
        2. Explicit ``host``/``port``
        3. ``AIEDBG_PROXY_HOST``/``AIEDBG_PROXY_PORT`` env vars
        4. Auto-discovery via cluster-ping

    Raises ``DeviceNotFoundError`` if nothing resolves.
    """
    target = target or os.environ.get("AIEDBG_TARGET")
    if target:
        target = target.strip()
        if target.lower().startswith("xsdb://"):
            h, p = parse_xsdb_target(target)
            return "xsdb", h, p
        if target.lower().startswith("sim://"):
            from aiedbg.transport.sim import parse_sim_target
            return "sim", parse_sim_target(target), 0
        from aiedbg.transport.replay import is_replay_target, parse_replay_target
        if is_replay_target(target):
            return "replay", parse_replay_target(target)["run_dir"], 0
        h, p = baremetal.parse_baremetal_target(target)
        return "baremetal", h, p

    if host:
        return "baremetal", host, port

    proxy_host = os.environ.get("AIEDBG_PROXY_HOST")
    if proxy_host:
        p = int(os.environ.get("AIEDBG_PROXY_PORT", "15555"))
        return "baremetal", proxy_host, p

    discovered = auto_discover_board(silent=True)
    if discovered:
        _, farm_host, proxy_port = discovered
        return "baremetal", farm_host, proxy_port

    raise DeviceNotFoundError(
        "No target found. Use target=, set AIEDBG_TARGET, "
        "set AIEDBG_PROXY_HOST, or run aiedbg-setup."
    )


def resolve_register_address(
    col: int,
    row: int,
    addr_or_name: str,
    device_type: Optional[str],
) -> Tuple[int, Optional[str]]:
    """Resolve a register address from numeric value or name.

    Returns ``(resolved_address, event_decode_module_type)``.
    ``event_decode_module_type`` is ``None`` for numeric addresses.
    """
    try:
        return int(addr_or_name, 0), None
    except ValueError:
        pass

    if not device_type:
        raise RegisterNotFoundError(
            "Device type required for named register lookup (use device_type=)"
        )
    cfg = DEVICE_CONFIGS.get(device_type)
    if cfg is None or cfg.get("reg_dir") is None:
        raise RegisterNotFoundError(
            f"Device {device_type!r} has no register definitions; "
            f"use a device with reg_dir (e.g. vek385, pal)"
        )

    from aiedbg.device.regaddr import faddr

    try:
        result = faddr(device_type, col, row, addr_or_name)
    except Exception as e:
        raise RegisterNotFoundError(f"Named register lookup failed: {e}") from e

    if result is None:
        raise RegisterNotFoundError(
            f"No register matches for {addr_or_name!r} in tile ({col},{row})"
        )

    module_name = result["module"].lower()
    if "memory" in module_name:
        event_decode_type = "coremem"
    elif "core" in module_name:
        event_decode_type = "core"
    elif "shim" in module_name:
        event_decode_type = "shim"
    else:
        event_decode_type = None

    return int(result["offset"], 16), event_decode_type


# ---------------------------------------------------------------------------
# ConnectionManager
# ---------------------------------------------------------------------------


class ConnectionManager:
    """Unified interface over baremetal TCP and XSDB backends.

    Resolves the target once at construction and dispatches all operations
    to the appropriate backend.  Use as a context manager::

        with ConnectionManager(target="baremetal://10.10.70.10") as conn:
            info = conn.get_device_info()
    """

    def __init__(
        self,
        *,
        target: Optional[str] = None,
        host: Optional[str] = None,
        port: int = 5555,
        device_type: Optional[str] = None,
    ) -> None:
        self.scheme, self.host, self.port = resolve_endpoint(
            target=target, host=host, port=port,
        )
        self.device_type = device_type
        self._xsdb_be: Any = None
        self._replay_be: Any = None
        if self.scheme == "replay":
            from aiedbg.transport.replay import ReplayError, get_backend
            try:
                self._replay_be = get_backend(_replay_target(target),
                                              device_type=device_type)
            except (ReplayError, OSError, ValueError) as e:
                raise ConnectionFailedError(f"replay target: {e}") from e
            self.device_type = device_type or self._replay_be.device_type

    def _backend(self) -> Any:
        """In-process register backend (xsdb or replay), or None for baremetal."""
        if self.scheme == "replay":
            return self._replay_be
        if self.scheme == "xsdb":
            return self._xsdb()
        return None

    def scan_tiles(self, info: Any) -> List[Dict[str, Any]]:
        """Tiles an array-wide scan visits: captured tiles on replay, else all."""
        if self.scheme == "replay":
            return self._replay_be.captured_tiles()
        return enumerate_tiles(info.num_cols, info.num_rows)

    def _xsdb(self) -> Any:
        if self._xsdb_be is None:
            from aiedbg.transport.xsdb import XsdbBackend
            self._xsdb_be = XsdbBackend(
                self.host, self.port,
                device_type=self.device_type or "vek280",
            )
        return self._xsdb_be

    def _wrap_errors(self, fn, *args, **kwargs):
        """Call *fn* and translate backend exceptions into API exceptions."""
        try:
            return fn(*args, **kwargs)
        except baremetal.ProtocolError as e:
            raise ProtocolError(str(e)) from e
        except socket.timeout as e:
            raise TimeoutError(str(e)) from e
        except (socket.error, ConnectionError, OSError) as e:
            raise ConnectionFailedError(str(e)) from e
        except Exception as e:
            from aiedbg.transport.replay import ReplayError, ReplayReadOnlyError
            if isinstance(e, ReplayReadOnlyError):
                raise ReadOnlyTargetError(str(e)) from e
            if isinstance(e, ReplayError):
                raise ProtocolError(str(e)) from e
            from aiedbg.transport.xsdb import XsdbError
            if isinstance(e, XsdbError):
                raise ProtocolError(str(e)) from e
            raise

    def get_device_info(self) -> baremetal.DeviceInfo:
        if self.scheme in ("xsdb", "replay"):
            return self._wrap_errors(self._backend().get_device_info)

        if self.device_type and self.device_type in DEVICE_CONFIGS:
            cfg = DEVICE_CONFIGS[self.device_type]
            raw_info = self._wrap_errors(
                baremetal.get_device_info, self.host, self.port,
            )
            return baremetal.DeviceInfo(
                num_rows=cfg["rows"],
                num_cols=cfg["cols"],
                backend_id=raw_info.backend_id,
            )
        return self._wrap_errors(baremetal.get_device_info, self.host, self.port)

    def read_reg(self, col: int, row: int, addr: int, *, timeout: float = 10.0) -> int:
        if self.scheme in ("xsdb", "replay"):
            return self._wrap_errors(self._backend().read_reg, col, row, addr)
        return self._wrap_errors(
            baremetal.read_reg, self.host, self.port, col, row, addr, timeout=timeout,
        )

    def write_reg(
        self, col: int, row: int, addr: int, value: int, *, timeout: float = 10.0,
    ) -> int:
        if self.scheme in ("xsdb", "replay"):
            return self._wrap_errors(self._backend().write_reg, col, row, addr, value)
        return self._wrap_errors(
            baremetal.write_reg, self.host, self.port, col, row, addr, value,
            timeout=timeout,
        )

    def read_mem(
        self, col: int, row: int, addr: int, nwords: int, *, timeout: float = 30.0,
    ) -> List[int]:
        if self.scheme in ("xsdb", "replay"):
            return self._wrap_errors(self._backend().read_mem, col, row, addr, nwords)
        return self._wrap_errors(
            baremetal.read_mem, self.host, self.port, col, row, addr, nwords,
            timeout=timeout,
        )

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]], *, timeout: float = 120.0,
    ) -> List[int]:
        if self.scheme in ("xsdb", "replay"):
            return self._wrap_errors(self._backend().read_regs_sequence, reqs)
        return self._wrap_errors(
            baremetal.read_regs_sequence, self.host, self.port, reqs, timeout=timeout,
        )

    def close(self) -> None:
        if self._xsdb_be is not None:
            self._xsdb_be.close()
            self._xsdb_be = None

    def __enter__(self) -> "ConnectionManager":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Public API functions
# ---------------------------------------------------------------------------


def tile_list(
    *,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> TileListResult:
    """Return device geometry and tile layout."""
    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        info = conn.get_device_info()
        tiles = enumerate_tiles(info.num_cols, info.num_rows)
        return TileListResult(
            num_rows=info.num_rows,
            num_cols=info.num_cols,
            backend_id=info.backend_id,
            backend=conn.scheme,
            tiles=[TileEntry(col=int(t["col"]), row=int(t["row"]), kind=str(t["kind"])) for t in tiles],
        )


def scan_cores(
    *,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> ScanCoresResult:
    """Survey core status across all AIE tiles."""
    device_type = _default_device(target, device_type)
    cs_offset: int = get_core_status_offset(device_type) if device_type else CORE_STATUS_OFFSET

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        info = conn.get_device_info()
        tiles = conn.scan_tiles(info)
        aie_tiles = [t for t in tiles if t["kind"] == "aie"]

        reqs = [(int(t["col"]), int(t["row"]), cs_offset) for t in aie_tiles]
        values = conn.read_regs_sequence(reqs)

        cores = []
        for t, reg in zip(aie_tiles, values):
            if reg is None:  # replay: not captured
                continue
            cores.append(CoreEntry(
                col=int(t["col"]),
                row=int(t["row"]),
                state=summarize_core_status(reg),
                core_status_reg=reg,
                flags=flags_from_core_status(reg) or None,
            ))
        return ScanCoresResult(cores=cores, core_status_offset=cs_offset)


def scan_dma(
    *,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> DmaScanResult:
    """Scan DMA channel status across all tiles."""
    from aiedbg.decode.dma_status import (
        MEM_EVENT_STATUS_OFFSETS,
        decode_tile_dma,
    )

    device_type = _default_device(target, device_type)
    dev = device_type or "unknown"

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        info = conn.get_device_info()
        tiles = conn.scan_tiles(info)
        aie_tiles = [t for t in tiles if t["kind"] == "aie"]

        reqs: List[Tuple[int, int, int]] = []
        for t in aie_tiles:
            col, row = int(t["col"]), int(t["row"])
            for off in MEM_EVENT_STATUS_OFFSETS:
                reqs.append((col, row, off))

        values = conn.read_regs_sequence(reqs)

        tile_results: List[Dict[str, Any]] = []
        for i, t in enumerate(aie_tiles):
            col, row = int(t["col"]), int(t["row"])
            regs = (values[i * 4], values[i * 4 + 1],
                    values[i * 4 + 2], values[i * 4 + 3])
            if any(r is None for r in regs):  # replay: not captured
                continue
            channels = decode_tile_dma(regs)
            tile_results.append({
                "col": col,
                "row": row,
                "tile_type": "aie",
                "event_status": list(regs),
                "event_status_hex": [f"0x{r:08X}" for r in regs],
                "channels": channels,
            })

        return DmaScanResult(device=dev, tiles=tile_results)


def reg_read(
    *,
    col: int,
    row: int,
    addr: str,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> RegisterReadResult:
    """Read a single 32-bit tile register.

    ``addr`` may be a hex string (``"0x32004"``) or a named register
    (``"corestatus"``).
    """
    device_type = _default_device(target, device_type)
    resolved_addr, event_module = resolve_register_address(col, row, addr, device_type)

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        value = conn.read_reg(col, row, resolved_addr)

    event_decode = None
    if event_module:
        try:
            from aiedbg.decode.events import decode_event_status, format_event_status
            events = decode_event_status(event_module, value)
            event_decode = {
                "module_type": event_module,
                "events": events,
                "formatted": format_event_status(event_module, value, events),
            }
        except Exception:
            pass

    reg_name = None
    try:
        int(addr, 0)
    except ValueError:
        reg_name = addr

    return RegisterReadResult(
        col=col,
        row=row,
        addr=resolved_addr,
        value=value,
        value_hex=f"0x{value:08X}",
        register_name=reg_name,
        event_decode=event_decode,
    )


def reg_write(
    *,
    col: int,
    row: int,
    addr: str,
    value: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> RegisterWriteResult:
    """Write a 32-bit tile register and read back.

    ``addr`` may be a hex string (``"0x32004"``) or a named register
    (``"corecontrol"``) on VEK385/PAL devices.
    """
    _refuse_on_replay(f"reg_write tile({col},{row}) {addr}", target)
    resolved_addr, _ = resolve_register_address(col, row, addr, device_type)

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        readback = conn.write_reg(col, row, resolved_addr, value)
    return RegisterWriteResult(
        col=col, row=row, addr=resolved_addr, written=value, readback=readback,
    )


def mem_read(
    *,
    col: int,
    row: int,
    addr: int,
    nwords: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> MemoryReadResult:
    """Read consecutive 32-bit words from tile memory."""
    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        words = conn.read_mem(col, row, addr, nwords)
    return MemoryReadResult(col=col, row=row, addr=addr, words=words)


def device_status(
    *,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> DeviceStatus:
    """Health check — probe the device and return structured status.

    Unlike other API functions, this **never raises** for "device is down".
    It returns ``alive=False`` with an ``error`` message instead.
    """
    try:
        scheme, h, p = resolve_endpoint(target=target, host=host, port=port)
    except (AiedbgError, ValueError) as e:
        return DeviceStatus(
            alive=False, backend="unknown", host=host or "unknown",
            port=port, error=str(e),
        )

    t0 = time.monotonic()
    try:
        with ConnectionManager(target=target, host=h, port=p, device_type=device_type) as conn:
            info = conn.get_device_info()
        latency = round((time.monotonic() - t0) * 1000, 1)
        return DeviceStatus(
            alive=True,
            backend=scheme,
            host=h,
            port=p,
            num_rows=info.num_rows,
            num_cols=info.num_cols,
            backend_id=info.backend_id,
            latency_ms=latency,
        )
    except Exception as e:
        latency = round((time.monotonic() - t0) * 1000, 1)
        return DeviceStatus(
            alive=False, backend=scheme, host=h, port=p,
            latency_ms=latency, error=str(e),
        )


def reg_lookup(
    *,
    device_type: str,
    scope: str,
    register: str,
) -> RegisterLookupResult:
    """Offline named register lookup (no connection needed)."""
    cfg = DEVICE_CONFIGS.get(device_type)
    if cfg is None or cfg.get("reg_dir") is None:
        raise RegisterNotFoundError(
            f"Device {device_type!r} has no register definitions; "
            f"use a device with reg_dir (e.g. vek385, pal)"
        )

    from aiedbg.device.regaddr import addr as reg_addr

    try:
        result = reg_addr(device_type, scope, register)
    except ValueError as e:
        raise RegisterNotFoundError(str(e)) from e

    if result is None:
        raise RegisterNotFoundError(
            f"No matches for scope={scope!r} register={register!r} "
            f"on device {device_type!r}"
        )

    best = RegisterLookupMatch(
        module=result["module"],
        register=result["register"],
        offset=result["offset"],
        score=result["score"],
    )
    matches = [
        RegisterLookupMatch(
            module=m["module"],
            register=m["register"],
            offset=m["offset"],
            score=m["score"],
        )
        for m in result.get("all_matches", [])
    ]

    return RegisterLookupResult(
        device=device_type,
        scope=scope,
        query=register,
        best=best,
        matches=matches,
    )


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------


def capture_grid_screenshot(
    ansi_text: str,
    output_path: str,
    *,
    cols: int = 120,
    rows: int = 40,
    font_size: int = 14,
) -> ScreenshotResult:
    """Render ANSI grid text (e.g. from aieshow grids) to a PNG."""
    try:
        import pyte
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as e:
        # Both are base dependencies; the guard stays so a partially installed
        # environment reports the cause instead of a bare ImportError traceback.
        raise AiedbgError(
            "Screenshot needs 'pyte' and 'Pillow'. Reinstall aiedbg: pip install aiedbg"
        ) from e

    import re
    normalized = ansi_text
    normalized = normalized.replace("\\033[", "\x1b[")
    normalized = normalized.replace("\\x1b[", "\x1b[")
    if "\x1b[" not in normalized:
        normalized = re.sub(
            r'\[(\d+(?:;\d+)*)m',
            lambda m: f"\x1b[{m.group(1)}m",
            normalized,
        )

    screen = pyte.Screen(cols, rows)
    stream = pyte.Stream(screen)
    stream.feed(normalized)

    # ANSI-16 palette
    ansi_colors = {
        "black": (0, 0, 0), "red": (204, 0, 0), "green": (78, 154, 6),
        "brown": (196, 160, 0), "yellow": (196, 160, 0), "blue": (52, 101, 164),
        "magenta": (117, 80, 123), "cyan": (6, 152, 154), "white": (211, 215, 207),
    }
    bg_color = (30, 30, 30)
    fg_default = (211, 215, 207)

    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    ]
    font = ImageFont.load_default()
    for fp in font_paths:
        if os.path.exists(fp):
            font = ImageFont.truetype(fp, size=font_size)
            break

    bbox = font.getbbox("M")
    cell_w = int(bbox[2] - bbox[0]) or (font_size // 2 + 1)
    try:
        ascent, descent = font.getmetrics()  # type: ignore[union-attr]
        cell_h = int(ascent + descent)
    except Exception:
        cell_h = int(bbox[3] - bbox[1])

    padding = 6
    img_w = int(cols * cell_w + padding * 2)
    img_h = int(rows * cell_h + padding * 2)
    img = Image.new("RGB", (img_w, img_h), bg_color)
    draw = ImageDraw.Draw(img)

    for r in range(screen.lines):
        line = screen.buffer.get(r) or {}
        for c in range(screen.columns):
            char = line.get(c)
            if char is None:
                continue
            ch = char.data or " "
            if ch == " ":
                continue

            fg_name = char.fg if char.fg != "default" else None
            bg_name = char.bg if char.bg != "default" else None

            fg_rgb = ansi_colors.get(fg_name, fg_default) if fg_name else fg_default
            bg_rgb_cell = ansi_colors.get(bg_name, None) if bg_name else None

            if fg_name and len(fg_name) == 6:
                try:
                    fg_rgb = (int(fg_name[0:2], 16), int(fg_name[2:4], 16), int(fg_name[4:6], 16))
                except ValueError:
                    pass
            if bg_name and len(bg_name) == 6:
                try:
                    bg_rgb_cell = (int(bg_name[0:2], 16), int(bg_name[2:4], 16), int(bg_name[4:6], 16))
                except ValueError:
                    pass

            if char.reverse:
                fg_rgb, bg_rgb_cell = (bg_rgb_cell or bg_color), fg_rgb

            x = padding + c * cell_w
            y = padding + r * cell_h

            if bg_rgb_cell and bg_rgb_cell != bg_color:
                draw.rectangle([x, y, x + cell_w, y + cell_h], fill=bg_rgb_cell)

            try:
                draw.text((x, y), ch, font=font, fill=fg_rgb)
            except Exception:
                pass

    img.save(output_path, format="PNG", optimize=True)
    return ScreenshotResult(path=os.path.abspath(output_path), width=cols, height=rows)


# ---------------------------------------------------------------------------
# Board discovery and deployment
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoardInfo:
    board_name: str
    farm_host: str
    status: str
    device_type: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DiscoveryResult:
    boards: List[BoardInfo]
    proxy_reachable: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": "discover boards",
            "boards": [b.to_dict() for b in self.boards],
            "proxy_reachable": self.proxy_reachable,
        }


def discover_boards(
    *,
    device_type: Optional[str] = None,
) -> DiscoveryResult:
    """Discover available boards on the farm via cluster-ping.

    Scans all device types (or a specific one) and reports which boards
    exist, their farm hosts, and whether the proxy port is reachable.
    """
    _refuse_on_replay("discover_boards")
    types_to_scan = [device_type] if device_type else list(DEVICE_CONFIGS.keys())
    all_boards: List[BoardInfo] = []
    reachable: List[Dict[str, Any]] = []

    for dt in types_to_scan:
        try:
            result = subprocess.run(
                ["/proj/systest/bin/cluster-ping", dt],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode != 0:
                continue
            for line in result.stdout.splitlines():
                line = line.strip()
                if not line or "hostname" in line or dt not in line:
                    continue
                parts = line.split()
                if len(parts) >= 3:
                    board_name = parts[0]
                    farm_host = parts[1]
                    status_info = " ".join(parts[2:])
                    all_boards.append(BoardInfo(
                        board_name=board_name,
                        farm_host=farm_host,
                        status=status_info,
                        device_type=dt,
                    ))
        except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
            continue

    for board in all_boards:
        if test_proxy_connection(board.farm_host, 15555, timeout=2.0):
            reachable.append({
                "board": board.board_name,
                "farm_host": board.farm_host,
                "port": 15555,
                "device_type": board.device_type,
            })

    return DiscoveryResult(boards=all_boards, proxy_reachable=reachable)


@dataclass(frozen=True)
class DeployResult:
    success: bool
    board: str
    farm_host: Optional[str]
    message: str
    output: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _resolve_farm_host(board: str) -> Optional[str]:
    """Resolve farm host for a board name via cluster-ping."""
    dt = board.split("-")[0] if "-" in board else board
    try:
        cp = subprocess.run(
            ["/proj/systest/bin/cluster-ping", dt],
            capture_output=True, text=True, timeout=10,
        )
        for line in cp.stdout.splitlines():
            if board in line:
                parts = line.split()
                if len(parts) >= 2:
                    return parts[1]
    except Exception:
        pass
    return None


def _run_deploy_subprocess(
    cmd: List[str],
    board: str,
    farm_host: Optional[str],
    timeout: float,
) -> DeployResult:
    """Run a deploy/setup command and return the result."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
        )
        return DeployResult(
            success=(result.returncode == 0),
            board=board,
            farm_host=farm_host,
            message="Completed successfully" if result.returncode == 0 else f"Failed (exit {result.returncode})",
            output=result.stdout + result.stderr,
        )
    except subprocess.TimeoutExpired:
        return DeployResult(
            success=False, board=board, farm_host=farm_host,
            message=f"Timed out after {timeout}s", output="",
        )
    except FileNotFoundError as e:
        return DeployResult(
            success=False, board=board, farm_host=farm_host,
            message=f"Command not found: {e}", output="",
        )
    except Exception as e:
        return DeployResult(
            success=False, board=board, farm_host=farm_host,
            message=str(e), output="",
        )


def deploy_board(
    *,
    board: Optional[str] = None,
    host: Optional[str] = None,
    boot_bin: Optional[str] = None,
    customer_elf: Optional[str] = None,
    com0_seconds: float = 20.0,
) -> DeployResult:
    """Deploy debug server to an AIE board.

    Either ``board`` (e.g. "vek280-4") or ``host`` (SSH farm host) is required.
    Optionally provide ``boot_bin`` and ``customer_elf`` to deploy a customer
    application before attaching the debug server.

    After successful deployment, the board's debug server will be accessible
    via the proxy at farm_host:15555. Use device_status to verify.

    This operation may take several minutes. The deployment process:
    1. Resolves the farm host for the board
    2. Deploys BOOT.BIN + ELF to the board via JTAG
    3. Starts the debug server
    4. Returns connection details
    """
    _refuse_on_replay("deploy_board")
    if not board and not host:
        raise AiedbgError("One of board= or host= is required for deploy")

    farm_host = host
    if not farm_host and board:
        farm_host = _resolve_farm_host(board)
        if not farm_host:
            return DeployResult(
                success=False, board=board, farm_host=None,
                message=f"Could not resolve farm host for board {board!r}",
                output="",
            )

    cmd = ["aiedbg-deploy"]
    if host:
        cmd.extend(["--host", host])
    else:
        cmd.extend(["--board", board])  # type: ignore[arg-type]
    if boot_bin:
        cmd.extend(["--boot-bin", boot_bin])
    if customer_elf:
        cmd.extend(["--customer-elf", customer_elf])
    cmd.extend(["--com0-seconds", str(com0_seconds)])

    return _run_deploy_subprocess(cmd, board or "", farm_host, timeout=300)


def setup_debug(
    *,
    board: Optional[str] = None,
    host: Optional[str] = None,
) -> DeployResult:
    """Full debug setup: proxy + debug server deployment.

    Equivalent to running ``aiedbg-setup --board <board>``. Performs:
    1. Resolves farm host via cluster-ping
    2. Sets up COM0 console monitoring
    3. Builds and starts TCP proxy on farm host (port 15555)
    4. Deploys debug server to the board

    After success, the board is ready for all aiedbg debugging tools.
    Use device_status to verify the connection is live.

    This operation may take several minutes.
    """
    _refuse_on_replay("setup_debug")
    if not board and not host:
        raise AiedbgError("One of board= or host= is required for setup")

    farm_host = host
    if not farm_host and board:
        farm_host = _resolve_farm_host(board)
        if not farm_host:
            return DeployResult(
                success=False, board=board, farm_host=None,
                message=f"Could not resolve farm host for board {board!r}",
                output="",
            )

    cmd = ["aiedbg-setup"]
    if host:
        cmd.extend(["--host", host])
    else:
        cmd.extend(["--board", board])  # type: ignore[arg-type]

    return _run_deploy_subprocess(cmd, board or "", farm_host, timeout=600)


# ---------------------------------------------------------------------------
# MMIO register access
# ---------------------------------------------------------------------------


def reg_read_mmio(
    *,
    mmio_addr: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> RegisterReadResult:
    """Read a register via full 64-bit MMIO address.

    Decomposes the MMIO address into (col, row, offset) automatically.
    """
    col, row, offset = baremetal.decompose_mmio_addr(mmio_addr)

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        value = conn.read_reg(col, row, offset)

    return RegisterReadResult(
        col=col, row=row, addr=offset, value=value,
        value_hex=f"0x{value:08X}",
    )


def reg_write_mmio(
    *,
    mmio_addr: int,
    value: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> RegisterWriteResult:
    """Write a register via full 64-bit MMIO address and read back."""
    _refuse_on_replay(f"reg_write_mmio 0x{mmio_addr:X}", target)
    col, row, offset = baremetal.decompose_mmio_addr(mmio_addr)

    with ConnectionManager(
        target=target, host=host, port=port, device_type=device_type,
    ) as conn:
        readback = conn.write_reg(col, row, offset, value)

    return RegisterWriteResult(
        col=col, row=row, addr=offset, written=value, readback=readback,
    )


# ---------------------------------------------------------------------------
# Callstack operations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CallstackResult:
    command: str
    tile: Optional[Dict[str, int]]
    data: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"command": self.command}
        if self.tile is not None:
            d["tile"] = self.tile
        d.update(self.data)
        return d


def _run_callstack_cli(
    action: str,
    *,
    col: Optional[int] = None,
    row: Optional[int] = None,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
    enhanced: bool = False,
) -> CallstackResult:
    """Run a callstack subcommand via the Click CLI runner and return parsed JSON."""
    if action in ("show", "layers", "stream"):
        _refuse_on_replay(f"callstack {action} (unwinds live core state over "
                          f"JTAG)", target)
    try:
        from aiedbg.callstack.unified_cli import callstack
        from click.testing import CliRunner
    except ImportError as e:
        raise AiedbgError(f"Callstack module not available: {e}") from e

    cmd_args = [
        "--work-dir", work_dir,
        "--json",
    ]
    if device_type:
        cmd_args.extend(["--device-type", device_type])
    if target:
        cmd_args.extend(["--target", target])

    cmd_args.append(action)

    if col is not None and row is not None:
        cmd_args.extend([str(col), str(row)])
    if enhanced and action == "stream":
        cmd_args.append("--enhanced")

    runner = CliRunner()
    result = runner.invoke(callstack, cmd_args)

    if result.exit_code and result.exit_code != 0:
        error_msg = result.output.strip() if result.output else "callstack command failed"
        raise AiedbgError(error_msg)

    import json as _json
    try:
        parsed = _json.loads(result.output)
    except (ValueError, TypeError):
        parsed = {"raw_output": result.output.strip()}

    tile_info = None
    if col is not None and row is not None:
        tile_info = {"col": col, "row": row}

    return CallstackResult(
        command=f"callstack {action}",
        tile=tile_info,
        data=parsed,
    )


def callstack_show(
    *,
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
) -> CallstackResult:
    """Get GDB-style call stack for an AIE tile.

    Requires ``--work-dir`` pointing to a directory containing
    ``aie/<col>_<row>/Release/<col>_<row>.txt`` debug artifacts.
    """
    return _run_callstack_cli(
        "show", col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type,
    )


def callstack_host(
    *,
    work_dir: str,
) -> CallstackResult:
    """Analyse host ARM CPU processes related to AIE workloads."""
    return _run_callstack_cli("host", work_dir=work_dir)


def callstack_tiles(
    *,
    work_dir: str,
) -> CallstackResult:
    """List tiles that have debug artifacts in the work directory."""
    return _run_callstack_cli("tiles", work_dir=work_dir)


def callstack_layers(
    *,
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
) -> CallstackResult:
    """Run L4-to-L1 hierarchical analysis for an AIE tile.

    Returns four layers of analysis: L4 (computation semantics),
    L3 (computation unit), L2 (scheduling logic), L1 (physical hardware).
    """
    return _run_callstack_cli(
        "layers", col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type,
    )


def callstack_stream(
    *,
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
    enhanced: bool = False,
) -> CallstackResult:
    """Stream-aware callstack with bottleneck analysis for an AIE tile."""
    return _run_callstack_cli(
        "stream", col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type, enhanced=enhanced,
    )


# ---------------------------------------------------------------------------
# __all__
# ---------------------------------------------------------------------------


__all__ = [
    # Exceptions
    "AiedbgError", "ConnectionFailedError", "DeviceNotFoundError",
    "RegisterNotFoundError", "ProtocolError", "TimeoutError",
    "ReadOnlyTargetError",
    # Dataclasses
    "TileEntry", "TileListResult", "CoreEntry", "ScanCoresResult",
    "DmaScanResult", "RegisterReadResult", "RegisterWriteResult",
    "MemoryReadResult", "DeviceStatus", "RegisterLookupMatch",
    "RegisterLookupResult", "ScreenshotResult", "CallstackResult",
    "BoardInfo", "DiscoveryResult", "DeployResult",
    # Connection
    "ConnectionManager",
    # Resolution helpers
    "resolve_endpoint", "auto_discover_board", "test_proxy_connection",
    "test_ssh_access", "parse_xsdb_target", "resolve_register_address",
    # API functions
    "tile_list", "scan_cores", "scan_dma", "reg_read", "reg_write",
    "reg_read_mmio", "reg_write_mmio",
    "mem_read", "device_status", "reg_lookup", "capture_grid_screenshot",
    "callstack_show", "callstack_host", "callstack_tiles",
    "callstack_layers", "callstack_stream",
    "discover_boards", "deploy_board", "setup_debug",
    "ReservationStatus", "reserve_board", "reservation_status", "release_board",
]
