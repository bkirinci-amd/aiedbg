"""Offline replay backend: a captured board state served as a read-only device.

A *run directory* holds what a register dump of a stopped (usually hung) app
captured on the board:

* ``regdump.json``  — every named register of the app's tiles
  (:func:`aiedbg.debugui.regdump.dump_tiles`);
* ``snapshot.json`` — the raw blocks a contract check reads (BDs, DMA
  ctrl/status, locks, stream switch, shim mux/demux, core status/PC) and the
  partition ``startcol``.
* ``mem/`` (optional, ``runbug.py --full-dump``) — tile data/program and
  memtile memory (:func:`aiedbg.debugui.memdump.dump_memories`), served
  wherever no register was captured.

Both are partition-relative (tile ``"col,row"`` keys, tile-relative
addresses).  :class:`ReplayBackend` puts them behind the same surface as
:class:`aiedbg.transport.xsdb.XsdbBackend` — ``read_reg`` / ``read_mem`` /
``read_regs_sequence`` / ``get_device_info`` — with **absolute** columns, so
every consumer that reads a live board can read the capture instead.

Target syntax::

    replay://<run_dir>[?app=<app_dir>&device=<dev>&startcol=<n>]

``replay:///abs/run`` and ``replay://rel/run`` both work.  ``app`` names the
app's provenance bundle (schedule_view.json, provenance maps, ``build/``); it
is optional for the register reads and used by the debug-UI front-ends.
``device`` defaults to ``vek385``; ``startcol`` defaults to the snapshot's.

Semantics:

* Reads of registers the capture did not record (data/program memory unless
  ``mem/`` exists, unnamed addresses, tiles outside the app) are not fabricated: ``read_reg`` raises
  :class:`ReplayUncapturedError`, ``read_mem`` raises if any word is missing,
  and ``read_regs_sequence`` / :meth:`ReplayBackend.peek` return ``None`` for
  them so sweeps can skip what was not captured.
* Writes raise :class:`ReplayReadOnlyError`.  Anything that needs a running
  device (callstack unwinding over JTAG, live ``show`` grids, board
  reservation/deploy) is refused by the callers with :func:`refusal`.
* :meth:`ReplayBackend.captured_tiles` lists the captured tiles in
  :func:`aiedbg.device.tiles.enumerate_tiles` form; array-wide scans use it in
  place of the whole device grid.

The capture format, and how a snapshot's blocks map onto tile offsets, is
owned by :mod:`aiedbg.debugui.regdump` (the module that writes the dump); it is
imported lazily so this transport stays importable on its own.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote

from aiedbg.device.config import DEVICE_CONFIGS
from aiedbg.transport.baremetal import DeviceInfo

PREFIX = "replay://"
DEFAULT_DEVICE = "vek385"
REGDUMP = "regdump.json"
MEMDIR = "mem"
SNAPSHOT = "snapshot.json"

_KIND = {"core": "aie", "memtile": "memtile", "shim": "shim"}

# Snapshot words the regdump (named registers only) may lack. Offsets match
# aiedbg.debugui.contracts.LAYOUT, which captured them.
_SNAP_SINGLE = {"core_status": 0x38004, "core_pc": 0x30F00}
_SNAP_MUXDEMUX = 0x2104


class ReplayError(Exception):
    """A replay target could not serve a request."""


class ReplayReadOnlyError(ReplayError):
    """A write (or other state change) was attempted on a replay target."""


class ReplayUncapturedError(ReplayError):
    """The capture holds no value for the requested address."""


def is_replay_target(target) -> bool:
    return bool(target) and str(target).strip().lower().startswith(PREFIX)


def parse_replay_target(target: str) -> Dict[str, Optional[str]]:
    """``replay://RUN[?app=APP&device=D&startcol=N]`` -> dict of the parts."""
    t = str(target).strip()
    if not is_replay_target(t):
        raise ValueError(f"expected target starting with {PREFIX!r}, got {target!r}")
    rest = t[len(PREFIX):]
    path, _, query = rest.partition("?")
    path = unquote(path)
    if not path:
        raise ValueError("empty run directory in replay:// target")
    q = {k: v[-1] for k, v in parse_qs(query, keep_blank_values=False).items()}
    startcol = q.get("startcol")
    return {
        "run_dir": path,
        "app_dir": q.get("app") or None,
        "device": (q.get("device") or "").lower() or None,
        "startcol": int(startcol, 0) if startcol not in (None, "") else None,
    }


def format_replay_target(run_dir: str, app_dir: Optional[str] = None, *,
                         device: Optional[str] = None,
                         startcol: Optional[int] = None) -> str:
    """Inverse of :func:`parse_replay_target` (absolute paths)."""
    t = PREFIX + os.path.abspath(run_dir)
    q = []
    if app_dir:
        q.append("app=" + os.path.abspath(app_dir))
    if device:
        q.append("device=" + device)
    if startcol is not None:
        q.append("startcol=%d" % int(startcol))
    return t + ("?" + "&".join(q) if q else "")


def refusal(what: str, target: Optional[str] = None) -> str:
    """Uniform message for operations a captured state cannot perform."""
    where = f" ({target})" if target else ""
    return (f"{what} is not available on a replay target{where}: it serves a "
            f"captured, stopped board state read-only. Register reads, scans "
            f"and decoded views work; writes, live/JTAG execution and board "
            f"management need a live target.")


def _load(path):
    with open(path) as f:
        return json.load(f)


class ReplayBackend:
    """Read-only register backend over a captured run directory."""

    def __init__(self, run_dir: str, *, app_dir: Optional[str] = None,
                 device_type: Optional[str] = None,
                 startcol: Optional[int] = None) -> None:
        run_dir = os.path.abspath(os.path.expanduser(run_dir))
        dump_path = os.path.join(run_dir, REGDUMP)
        if not os.path.isfile(dump_path):
            raise ReplayError(f"replay run dir {run_dir} has no {REGDUMP}")
        snap_path = os.path.join(run_dir, SNAPSHOT)
        self.run_dir = run_dir
        self.app_dir = os.path.abspath(app_dir) if app_dir else None
        self.device_type = (device_type or DEFAULT_DEVICE).lower()
        if self.device_type not in DEVICE_CONFIGS:
            raise ValueError(
                f"unknown device type {device_type!r}; supported: "
                f"{', '.join(sorted(DEVICE_CONFIGS))}")
        dump = _load(dump_path)
        snap = _load(snap_path) if os.path.isfile(snap_path) else None
        self.snapshot_meta = {k: v for k, v in (snap or {}).items() if k != "tiles"}
        meta_path = os.path.join(run_dir, "meta.json")
        self.meta = _load(meta_path) if os.path.isfile(meta_path) else {}
        from aiedbg.debugui.regdump import Replay
        memory = None
        mem_dir = os.path.join(run_dir, MEMDIR)
        if os.path.isfile(os.path.join(mem_dir, "memdump.json")):
            from aiedbg.debugui.memdump import MemImage
            memory = MemImage(mem_dir)
        self.has_memory = memory is not None
        self._replay = Replay(dump, snap, memory)
        self._types = {k: t.get("type") for k, t in dump.items()}
        for key, e in ((snap or {}).get("tiles") or {}).items():
            self._types.setdefault(key, e.get("type"))
            self._merge_extra(key, e)
        if startcol is None:
            startcol = self.snapshot_meta.get("startcol")
        if startcol is None:
            startcol = self._app_startcol()
        self.startcol = int(startcol or 0)

    @classmethod
    def from_target(cls, target: str, *, device_type: Optional[str] = None
                    ) -> "ReplayBackend":
        p = parse_replay_target(target)
        return cls(p["run_dir"], app_dir=p["app_dir"],
                   device_type=p["device"] or device_type,
                   startcol=p["startcol"])

    def _merge_extra(self, key, entry):
        regs = self._replay.tiles.setdefault(key, {})
        for name, off in _SNAP_SINGLE.items():
            if entry.get(name) is not None:
                regs.setdefault(off, int(entry[name]))
        for i, w in enumerate(entry.get("muxdemux") or []):
            if w is not None:
                regs.setdefault(_SNAP_MUXDEMUX + 4 * i, int(w))

    def _app_startcol(self):
        if not self.app_dir:
            return None
        for name in ("dfscheduleprovenancemap.json", "dmaphopprovenacemap.json",
                     "dmaphopprovenancemap.json"):
            p = os.path.join(self.app_dir, name)
            if os.path.isfile(p):
                try:
                    sc = _load(p).get("startcol")
                except (OSError, ValueError):
                    continue
                if sc is not None:
                    return sc
        return None

    # ---- description ----------------------------------------------------
    @property
    def target(self) -> str:
        return format_replay_target(self.run_dir, self.app_dir,
                                    device=self.device_type,
                                    startcol=self.startcol)

    @property
    def label(self) -> str:
        return self.meta.get("id") or os.path.basename(self.run_dir)

    def captured_tiles(self) -> List[dict]:
        """Captured tiles as ``{"col", "row", "kind"}`` with absolute columns."""
        out = []
        for key in self._replay.tiles:
            c, r = (int(x) for x in key.split(","))
            out.append({"col": c + self.startcol, "row": r,
                        "kind": _KIND.get(self._types.get(key), "unknown")})
        out.sort(key=lambda t: (t["col"], t["row"]))
        return out

    def describe(self) -> str:
        return (f"replay of {self.label} ({self.run_dir}), device "
                f"{self.device_type}, startcol {self.startcol}, "
                f"{len(self._replay.tiles)} tiles captured")

    # ---- reads ------------------------------------------------------------
    def peek(self, col: int, row: int, addr: int) -> Optional[int]:
        """Captured value at absolute ``(col, row)``, or None."""
        return self._replay.read_reg(int(col) - self.startcol, int(row),
                                     int(addr))

    def read_reg(self, col: int, row: int, addr: int) -> int:
        v = self.peek(col, row, addr)
        if v is None:
            raise ReplayUncapturedError(
                f"tile({col},{row}) offset 0x{addr:X} was not captured in "
                f"{self.label} (the capture holds named registers and DMA/lock/"
                f"switch blocks of the app's tiles"
                + (", plus their memories; " if self.has_memory else
                   "; data/program memory and ")
                + "tiles outside the app are not captured)")
        return v

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        words = [self.peek(col, row, addr + 4 * i) for i in range(int(nwords))]
        missing = [i for i, w in enumerate(words) if w is None]
        if missing:
            raise ReplayUncapturedError(
                f"{len(missing)} of {len(words)} words at tile({col},{row}) "
                f"0x{addr:X}.. were not captured in {self.label} (first "
                f"missing 0x{addr + 4 * missing[0]:X}); data/program memory "
                f"is not part of a capture")
        return words

    def read_words(self, col: int, row: int, addr: int, nwords: int
                   ) -> List[Optional[int]]:
        """Like :meth:`read_mem` but None for uncaptured words."""
        return [self.peek(col, row, addr + 4 * i) for i in range(int(nwords))]

    def read_regs_sequence(self, reqs: List[Tuple[int, int, int]]
                           ) -> List[Optional[int]]:
        return [self.peek(c, r, a) for c, r, a in reqs]

    def reg_read_fn(self) -> Callable[[int, int, int], Optional[int]]:
        """Per-register reader for sparse sweeps (switch scan)."""
        return self.peek

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        raise ReplayReadOnlyError(refusal(
            f"register write tile({col},{row}) 0x{addr:X}=0x{value:X}",
            self.target))

    def get_device_info(self) -> DeviceInfo:
        cfg = DEVICE_CONFIGS[self.device_type]
        return DeviceInfo(num_rows=cfg["rows"], num_cols=cfg["cols"],
                          backend_id=f"replay-{self.device_type}")

    def close(self) -> None:
        """Cached backends are shared; nothing to release."""

    def __enter__(self) -> "ReplayBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


_CACHE: Dict[Tuple[str, str], ReplayBackend] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(target: str, device_type: Optional[str]) -> Tuple[str, str]:
    t = str(target).strip()
    dev = parse_replay_target(t)["device"] or device_type or DEFAULT_DEVICE
    return t, dev.lower()


def get_backend(target: str, *, device_type: Optional[str] = None
                ) -> ReplayBackend:
    """Shared backend for a replay target (the JSON is parsed once).

    A ``device=`` in the target wins over ``device_type``."""
    key = _cache_key(target, device_type)
    with _CACHE_LOCK:
        be = _CACHE.get(key)
        if be is None:
            be = ReplayBackend.from_target(key[0], device_type=key[1])
            _CACHE[key] = be
        return be


def register_backend(backend: ReplayBackend) -> str:
    """Share an existing backend under its canonical target; returns it."""
    target = backend.target
    with _CACHE_LOCK:
        _CACHE[_cache_key(target, backend.device_type)] = backend
    return target


def scan_tiles(backend, info=None) -> List[dict]:
    """Tiles an array-wide scan should visit: the captured ones on a replay,
    else the whole device grid."""
    tiles = getattr(backend, "captured_tiles", None)
    if callable(tiles):
        return tiles()
    from aiedbg.device.tiles import enumerate_tiles
    info = info or backend.get_device_info()
    return enumerate_tiles(info.num_cols, info.num_rows)
