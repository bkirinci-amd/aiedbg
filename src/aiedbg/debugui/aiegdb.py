#!/usr/bin/env python3
###############################################################################
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
###############################################################################
"""aiegdb - a GDB-like scoped CLI frontend over aiedbg for live AIE debug.

A stateful, interactive console that keeps a *current scope*
(partition -> tile -> channel). A `target` command descends a level, e.g.

    partition(startcol=3)> target tile 0 0
    partition(startcol=3)/tile(0,0)> target channel mm2s0
    partition(startcol=3)/tile(0,0)/mm2s0> dma status

Commands default to the current scope; tile scope auto-injects col/row, channel
scope auto-injects col/row + direction/channel. Decoding/offsets come from
aiediag.py (imported as a library); raw register access shells out to `aiedbg`.

Design reference: doc/design/live_debug_framework.md
"""


# Runnable both as `python3 -m aiedbg.debugui.<mod>` and as a plain script
# path; see _bootstrap.py. No-op when imported as part of the package.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
import types

# Import aiediag as a library (offsets, reg read via aiedbg --json, decoders,
# provenance, startcol). aiediag.py lives in the same package (aiedbg.debugui); it guards
# main() behind __main__, so importing it has no side effects. (Same shim as
# schedule_debug_server.py:48-52.)
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
from aiedbg.debugui import aiediag
from aiedbg.transport.sim import SimIpcConn
# For FILL_IN: ~/.aiedbg_env is aiedbg-config's output, and this file must not
# mistake an unfilled placeholder in it for a real board.
from aiedbg.cli import config

try:
    import readline  # noqa: F401  (enables line editing + history)
    _HAVE_READLINE = True
except ImportError:
    _HAVE_READLINE = False

HISTORY_FILE = os.path.expanduser("~/.aiegdb_history")

# Framing marker for --server mode: a daemon writes a command to stdin and reads
# stdout until a line starting with this marker, whose remainder is the current
# prompt/scope. The record-separator prefix (\x1e) never appears in normal output.
_SERVER_MARKER = "\x1e@AIEGDB@ "

# ── Machine-readable command grammar ──────────────────────────────────────────
# Mirrors _dispatch / _tile_cmd / _channel_cmd. Exists so front-ends (the browser
# console's autocomplete, the MCP `aie_commands` tool) can offer scope-correct
# suggestions without hand-copying the grammar into JS, where it would silently
# drift from this file. `spec` prints it as JSON; `_commands` renders `?` from it,
# so a command added here shows up in every front-end at once.
#
#   args        arg template shown after the name in a suggestion
#   intrusive   WRITES to hardware — front-ends must flag these before firing
#   passthrough forwarded verbatim to `aiedbg` rather than decoded here
#   blocking    live/TUI command that never exits on its own. Fatal in the browser
#               console: _passthrough blocks for passthrough_timeout (120s) while
#               the daemon gives up reading at 60s and DISCARDS the aiegdb
#               subprocess, losing scope and leaving the child holding the JTAG
#               link. Front-ends must refuse or hard-warn these.
#   slow        array-wide; can monopolise the JTAG link for a long time
#   needs_work_dir  aiedbg requires --work-dir, which aiegdb does not pass
def _cmd(name, summary, args="", aliases=(), intrusive=False, passthrough=False,
         blocking=False, slow=False, needs_work_dir=False):
    return {"name": name, "summary": summary, "args": args,
            "aliases": list(aliases), "intrusive": intrusive,
            "passthrough": passthrough, "blocking": blocking, "slow": slow,
            "needs_work_dir": needs_work_dir}


COMMAND_SPEC = {
    # Available in every scope (handled at the top of _dispatch).
    "universal": [
        _cmd("target tile", "descend to a tile scope", "<col> <row>",
             aliases=("tar tile", "tile")),
        _cmd("target channel", "descend to a channel scope", "<dir_ch>",
             aliases=("tar channel", "channel")),
        _cmd("target partition", "return to partition scope, set its params",
             "[startcol=N] [target=..] [device=..] [aie=5|2ps]",
             aliases=("tar partition",)),
        _cmd("up", "pop one scope level", aliases=("..",)),
        _cmd("top", "jump straight back to partition scope"),
        _cmd("where", "breadcrumb + phys_col/row + target/device",
             aliases=("info", "pwd")),
        _cmd("set", "change a partition parameter in place",
             "startcol N | target .. | device .. | aie .."),
        _cmd("?", "list only the current scope's commands",
             aliases=("commands", "cmds")),
        _cmd("help", "full command reference"),
        _cmd("spec", "print this command grammar as JSON"),
        _cmd("exit", "leave the console", aliases=("quit", "q")),
    ],
    # Partition scope: no tile is selected, so aiegdb decodes nothing here —
    # everything is an aiedbg passthrough, discovered at runtime (see below).
    "partition": [],
    # Tile scope: col/row are auto-injected into the decoded commands.
    "tile": [
        _cmd("dma", "decoded DMA status for one channel", "<dir_ch>"),
        _cmd("pc", "core PC resolved to source via the line map"),
        _cmd("status", "decoded core status (enable/reset/stall)",
             aliases=("core", "core status")),
        _cmd("event", "memory-module DMA event-status registers",
             aliases=("event mem",)),
        _cmd("core event", "full core-module event list (0x34200..; core tiles)",
             aliases=("core events", "event core")),
        _cmd("channels", "list this tile's DMA channels", aliases=("chans",)),
        _cmd("show switch", "decoded stream-switch config for this tile",
             aliases=("switch", "switches")),
        _cmd("scan switch", "flow-trace all stream connections through this tile",
             aliases=("scanswitch",)),
        _cmd("log", "dump the kernel klog buffer (core tiles only)",
             aliases=("klog",)),
    ],
    # Channel scope: col/row AND direction/channel are auto-injected.
    "channel": [
        _cmd("dma status", "decoded DMA status register",
             aliases=("status", "dma")),
        _cmd("bd", "BD chain from provenance JSON + live HW lengths"),
        _cmd("event", "per-channel DMA start/finish/error events"),
        _cmd("dma counter", "AIE performance counters (read-only)",
             aliases=("counter",)),
        _cmd("dma counter setup", "arm a perf counter — WRITES to hardware",
             "[finished|started]", intrusive=True),
        _cmd("log", "dump the kernel klog buffer (core tiles only)",
             aliases=("klog",)),
    ],
}

# ── aiedbg passthrough grammar, discovered at runtime ─────────────────────────
# Anything aiegdb does not decode is forwarded verbatim to `aiedbg`, so *aiedbg*
# is the authority for those commands — hand-copying them here would drift the
# moment aiedbg is updated. Instead we parse the "Available Commands:" block of
# `aiedbg --help`, which is already name + args + summary per line:
#
#   reg read COL ROW OFFSET       Read register via tile coordinates or name
#   show {cores,dmaevent,dmastatus}   Real-time visualizations (...)
#   callstack show COL ROW        Enhanced GDB-style call stack (requires --work-dir)
#
# `--help` never touches hardware, so this is safe to run with no board attached.
# If aiedbg is missing we return nothing rather than inventing entries: without
# aiedbg those commands genuinely cannot run, so suggesting them would be a lie.
_AIEDBG_SPEC_CACHE = None

# Tile/channel scope auto-injects phys_col/row for exactly these aiedbg
# sub-commands (see _tile_cmd: `reg` guarded on read|write, and any `mem <sub>`,
# and callstack show/layers/stream which append logical col/row),
# so their COL/ROW placeholders must be dropped from the suggested template.
_COORD_INJECTED = ("reg read", "reg write", "mem read",
                   "callstack show", "callstack layers", "callstack stream")

# Safety must fail CLOSED. _blocked_tui() derives its refusal set from the parsed
# help, so if aiedbg is off PATH or the "Available Commands:" wording changes,
# discovery returns nothing and the refusal would silently vanish — reinstating
# the exact hang it exists to prevent. These names are checked in addition to
# whatever discovery finds, so the guard survives a broken parse.
_KNOWN_BLOCKING = ("show cores", "show dmaevent", "show dmastatus")

# Corrections for facts a one-line help summary cannot express. Kept as a small
# override table rather than a full curated copy, so aiedbg stays the source of
# truth for *which* commands exist and this only refines how they are presented.
#   - callstack --work-dir is auto-injected from self.work_dir (set by daemon or
#     AIEMCP_WORK_DIR env var); at tile scope col/row are also auto-filled.
#   - `show` grids take a refresh interval.
#   - `mem read` caps nwords at 256.
# Commands that need --work-dir auto-injected (hidden from suggestions).
_NEEDS_WORK_DIR = {
    "callstack show", "callstack host", "callstack tiles",
    "callstack layers", "callstack stream",
}

_AIEDBG_ARG_OVERRIDES = {
    "show cores":       "[-i <sec>]",
    "show dmaevent":    "[-i <sec>]",
    "show dmastatus":   "[-i <sec>]",
    "mem read":         "<col> <row> <addr> <nwords 1-256>",
    "callstack show":   "[col] [row]",
    "callstack host":   "",
    "callstack tiles":  "",
    "callstack layers": "[col] [row]",
    "callstack stream": "[--enhanced] [col] [row]",
}

#: (verb, sub) passthroughs a replay serves in-process through the simulator's
#: read-only implementations; anything else goes to the aiedbg CLI.
_REPLAY_INPROCESS = frozenset((
    ("reg", "read"), ("reg", "read-mmio"), ("reg", "lookup"), ("mem", "read"),
    ("tile", "list"), ("scan", "cores"), ("scan", "core"), ("scan", "dma"),
    ("scan", "switch"), ("callstack", "tiles"), ("callstack", "host"),
))

_SIM_SCOPED_DECODED = {
    "status":   "target tile <col> <row>   then   status",
    "core":     "target tile <col> <row>   then   status",
    "pc":       "target tile <col> <row>   then   pc",
    "dma":      "target tile <col> <row>   then   dma <dir_ch>",
    "event":    "target tile <col> <row>   then   event",
    "channels": "target tile <col> <row>   then   channels",
    "chans":    "target tile <col> <row>   then   channels",
    "bd":       "target tile <col> <row>   then   target channel <dir_ch>"
                "   then   bd",
    "switch":   "target tile <col> <row>   then   switch",
    "switches": "target tile <col> <row>   then   switch",
    "log":      "target tile <col> <row>   then   log",
    "klog":     "target tile <col> <row>   then   log",
}


def _parse_aiedbg_help(text):
    """Extract command entries from the 'Available Commands:' block of aiedbg --help."""
    out = []
    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines)
                     if l.strip().lower() == "available commands:")
    except StopIteration:
        return out
    for line in lines[start + 1:]:
        if not line.strip():
            break                      # blank line ends the block
        if not line.startswith(" "):
            break                      # a new unindented section heading
        m = re.match(r"^\s{2,}(\S.*?)\s{2,}(\S.*)$", line)
        if not m:
            continue
        sig, summary = m.group(1).strip(), m.group(2).strip()
        # `show {cores,dmaevent,dmastatus}` is three commands on one line.
        brace = re.search(r"\{([^}]*)\}", sig)
        sigs = ([sig[:brace.start()] + alt + sig[brace.end():]
                 for alt in brace.group(1).split(",")] if brace else [sig])
        for s in sigs:
            toks = s.split()
            # Placeholders are the SHOUTY tokens (COL, ROW, MMIO_ADDR, NWORDS).
            name = " ".join(t for t in toks if not t.isupper())
            args = " ".join("<" + t.lower() + ">" for t in toks if t.isupper())
            if not name:
                continue
            low = summary.lower()
            args = _AIEDBG_ARG_OVERRIDES.get(name, args)
            out.append(_cmd(
                name, summary, args, passthrough=True,
                # startswith, not equality: `reg write-mmio` writes too.
                intrusive=any(t.startswith("write") for t in name.split()),
                # aiedbg words its live TUI grids "Real-time …" / "Live … grid".
                blocking=("real-time" in low or low.startswith("live")),
                slow=name.startswith("scan"),
                needs_work_dir=name in _NEEDS_WORK_DIR))
    return out


_AIEDBG_ARGHELP_CACHE = {}


def _parse_positionals(text):
    """[{name, desc, values}] from the 'positional arguments:' block of a sub-help.

    An arg template like `<scope> <register>` says nothing about what to type.
    aiedbg's sub-help does — either as explicit `{a,b,c}` choices or as a
    comma-list inside the description, e.g.
        scope   tile type or module name (shim, tile, mem, core, ...)
    """
    out = []
    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines)
                     if l.strip().lower() == "positional arguments:")
    except StopIteration:
        return out
    for line in lines[start + 1:]:
        if not line.strip() or not line.startswith(" "):
            break
        m = re.match(r"^\s{2,}(\S+)\s{2,}(\S.*)$", line)
        if not m:
            continue
        name, desc = m.group(1).strip(), m.group(2).strip()
        values = []
        brace = re.match(r"^\{(.*)\}$", name)
        if brace:
            values = [v.strip() for v in brace.group(1).split(",") if v.strip()]
            name = "choice"
        else:
            # A parenthesised group is only a value list if it actually has
            # commas — "(0-based)" and "(1-256)" are prose, not choices.
            for grp in re.findall(r"\(([^)]*)\)", desc):
                if "," in grp:
                    values = [v.strip() for v in grp.split(",")
                              if v.strip() and v.strip() != "..."]
                    break
        out.append({"name": name, "desc": desc, "values": values})
    return out


def arg_help(name, refresh=False):
    """Per-argument help for one aiedbg command, from `aiedbg <name> --help`.

    Fetched lazily (only when a front-end actually needs to complete an
    argument) and cached, so page render never pays for N subprocess calls."""
    if name in _AIEDBG_ARGHELP_CACHE and not refresh:
        return _AIEDBG_ARGHELP_CACHE[name]
    args = []
    if re.match(r"^[a-z][a-z0-9 _-]*$", name):        # never shell a typed string
        try:
            p = subprocess.run(["aiedbg"] + name.split() + ["--help"],
                               capture_output=True, text=True, timeout=15)
            args = _parse_positionals(p.stdout or "")
        except (OSError, subprocess.SubprocessError):
            args = []
    _AIEDBG_ARGHELP_CACHE[name] = args
    return args


def discover_aiedbg_spec(refresh=False):
    """aiedbg's own command list, parsed from `aiedbg --help` (cached per process)."""
    global _AIEDBG_SPEC_CACHE
    if _AIEDBG_SPEC_CACHE is not None and not refresh:
        return _AIEDBG_SPEC_CACHE
    try:
        p = subprocess.run(["aiedbg", "--help"], capture_output=True,
                           text=True, timeout=15)
        _AIEDBG_SPEC_CACHE = _parse_aiedbg_help(p.stdout or "")
    except (OSError, subprocess.SubprocessError):
        _AIEDBG_SPEC_CACHE = []        # no aiedbg → those commands cannot run
    return _AIEDBG_SPEC_CACHE


def _scope_passthrough_cmds(scope, discovered):
    """Adapt discovered aiedbg commands to one scope's argument conventions."""
    out = []
    for c in discovered:
        e = dict(c)
        if scope in ("tile", "channel") and c["name"] in _COORD_INJECTED:
            # aiegdb fills phys_col/row in, so drop them from the template.
            e["args"] = " ".join(a for a in c["args"].split()
                                 if a not in ("<col>", "<row>"))
            e["summary"] = c["summary"] + "  (col/row auto-filled)"
            # aiedbg's positional list still starts with col/row, so a front-end
            # mapping "what am I typing now?" onto arg_help() must skip them.
            e["coord_skip"] = 2
        out.append(e)
    return out


def command_spec(refresh=False):
    """The full grammar: aiegdb's decoded commands plus aiedbg's passthroughs.

    Single source of truth for the CLI `?` listing, the `spec` verb, the daemon's
    /aiegdb/spec endpoint and the copy schedule_view.py bakes into the page."""
    discovered = discover_aiedbg_spec(refresh)
    spec = {k: list(v) for k, v in COMMAND_SPEC.items()}
    for scope in ("partition", "tile", "channel"):
        spec[scope] = spec[scope] + _scope_passthrough_cmds(scope, discovered)
    return spec

# ── AIE performance-counter register offsets (AIE2PS) ─────────────────────────
# From thirdparty/alib/aie-rt/driver/src/global/xaie2psgbl_params.h.
# DMA start/finish events live in the MEMORY module on core tiles, which is why
# the runtime debug path counts "MM2S BD finished" via MEM_MOD perf counters
# (src/mlir/runtime/aie_runtime_debug.c:1494,1973).
PERF_OFFSETS = {
    # memory module of a core tile (DMA events counted here)
    "core_mem": {"ctrl0": 0x11000, "cnt": (0x11020, 0x11024)},
    # core (compute) module of a core tile
    "core":     {"ctrl0": 0x37500, "cnt": (0x37520, 0x37524)},
    # PL module of a shim tile (row 0)
    "shim_pl":  {"ctrl0": 0x31000, "cnt": (0x31020, 0x31024)},
}
# CONTROL0 field layout (7-bit event ids for core/mem; PL uses 8-bit but the
# same LSB positions, so a 7-bit read still yields the low 7 bits which cover
# the DMA event ids we care about).
_PERF_FIELDS = {
    "cnt0_start": (0, 0x7F),
    "cnt0_stop":  (8, 0x7F),
    "cnt1_start": (16, 0x7F),
    "cnt1_stop":  (24, 0x7F),
}


def _perf_key(tile_type):
    """Perf-counter register bank used for a tile's *DMA* counters."""
    return "shim_pl" if tile_type == "shim" else "core_mem"


def _reverse_event_ids():
    """Build {event_id: 'S2MM0.FINISHED_TASK'} for core-mem and shim DMA events."""
    core_rev = {}
    for (d, ch), m in aiediag.CORE_MEM_DMA_EVENT_IDS.items():
        for name, eid in m.items():
            core_rev[eid] = f"{d.upper()}{ch}.{name}"
    shim_rev = {}
    for (d, ch), m in aiediag.SHIM_DMA_EVENT_IDS.items():
        for name, eid in m.items():
            shim_rev[eid] = f"{d.upper()}{ch}.{name}"
    return core_rev, shim_rev


_CORE_EVT_REV, _SHIM_EVT_REV = _reverse_event_ids()


def _evt_label(tile_type, eid):
    rev = _SHIM_EVT_REV if tile_type == "shim" else _CORE_EVT_REV
    if eid == 0:
        return "NONE(0)"
    return rev.get(eid, f"evt{eid}")


# ── small parse helpers ───────────────────────────────────────────────────────

_DIR_CH_RE = re.compile(r"^(mm2s|s2mm)(\d+)$", re.IGNORECASE)


def _is_dir_ch(tok):
    return bool(_DIR_CH_RE.match(tok.strip().lstrip("-")))


def _parse_dir_ch(tok):
    """'mm2s0' / '-s2mm1' -> ('mm2s', 0). Returns (None, None) on bad input."""
    m = _DIR_CH_RE.match(tok.strip().lstrip("-"))
    if not m:
        return None, None
    return m.group(1).lower(), int(m.group(2))


def _expand_parens(line):
    """Turn parenthesized forms into space forms: tile(0,0) -> tile 0 0."""
    line = re.sub(r"\(\s*(\d+)\s*,\s*(\d+)\s*\)", r" \1 \2", line)
    line = re.sub(r"\(\s*(\d+)\s*\)", r" \1", line)
    return line


# ── the REPL ──────────────────────────────────────────────────────────────────

class AieGdb:
    """Stateful scoped console. Partition config always present; tile/channel
    are pushed/popped by `target`/`up`."""

    # Ceiling on the `scan switch` BFS. See _scan_switch.
    SWITCH_SCAN_MAX_TILES = 32

    def __init__(self, target=None, device="pal", startcol=0, aie_version="5",
                 json_dir=None, dry_run=False, work_dir=None):
        # partition scope (always present)
        self.target = target
        self.device = device
        self.startcol = int(startcol) if startcol is not None else 0
        self.aie_version = str(aie_version)
        self.json_dir = json_dir
        self.dry_run = dry_run
        # Auto-injected into callstack commands that require --work-dir.
        self.work_dir = work_dir
        try:
            self.passthrough_timeout = float(
                os.environ.get("AIEGDB_PASSTHROUGH_TIMEOUT", "120"))
        except (TypeError, ValueError):
            self.passthrough_timeout = 120.0
        # Non-interactive front-ends (the browser console via --server, the MCP
        # server) cannot drive aiedbg's live TUI grids: the command never exits,
        # so it blocks for passthrough_timeout while the server read gives up.
        # callstack uses 300s regardless of this value (XSDB farm round-trip).
        self.no_tui = False
        # deeper scopes (None until pushed)
        self.tile = None       # dict {col, row, type}
        self.channel = None    # dict {direction, channel}
        # lazily-loaded provenance
        self._dfsche = None
        self._dmaphop = None
        self._jsons_loaded = False
        self._shim_events = None
        self._shim_loaded = False
        self._tiles = None     # schedule_view.json tiles
        # per-command register-read sink: run_line resets it at the start of
        # each command and flushes it as a light-yellow block at the bottom.
        self._reg_trace = []
        self.sim_dbg_socket = None
        self.sim_addr = (0, 25, 20)
        self.sim_writes = False
        self.sim_target = None
        self.replay = None     # ReplayBackend once patch_gdb_for_replay ran

    # ---- scope helpers ---------------------------------------------------
    @property
    def phys_col(self):
        if self.tile is None:
            return None
        return self.tile["col"] + self.startcol

    def prompt(self):
        s = f"partition(startcol={self.startcol})"
        if self.tile is not None:
            s += f"/tile({self.tile['col']},{self.tile['row']})"
        if self.channel is not None:
            s += f"/{self.channel['direction']}{self.channel['channel']}"
        return s + "> "

    def scope_name(self):
        """Bare current level — the COMMAND_SPEC key, as opposed to prompt()'s
        decorated breadcrumb. Front-ends use it to pick the suggestion set."""
        if self.channel is not None:
            return "channel"
        if self.tile is not None:
            return "tile"
        return "partition"

    def _load_jsons(self):
        if not self._jsons_loaded:
            self._dfsche, self._dmaphop = aiediag.load_jsons(self.json_dir)
            self._jsons_loaded = True
        return self._dfsche, self._dmaphop

    def _load_shim_events(self):
        if not self._shim_loaded:
            path = os.path.expanduser("~/aiejson/shimtile_events.json")
            self._shim_events = aiediag.load_shim_events_json(path)
            self._shim_loaded = True
        return self._shim_events

    def _load_tiles(self):
        """Tile list from schedule_view.json (for `channels`)."""
        if self._tiles is not None:
            return self._tiles
        import json
        candidates = []
        if self.json_dir:
            candidates.append(os.path.join(self.json_dir, "schedule_view.json"))
        candidates += [
            "./worklocal/schedule_view.json",
            "./aout/worklocal/schedule_view.json",
        ]
        for p in candidates:
            if os.path.isfile(p):
                with open(p) as f:
                    self._tiles = json.load(f).get("tiles", [])
                return self._tiles
        self._tiles = []
        return self._tiles

    # ---- aiedbg backends -------------------------------------------------
    def blocking_names(self):
        """Live-TUI command names a non-interactive front-end must refuse.

        Union of what `aiedbg --help` advertises and _KNOWN_BLOCKING: discovery
        keeps this current as aiedbg grows new live views, while the constant
        keeps the guard alive if aiedbg is absent or the help format changes."""
        names = set(_KNOWN_BLOCKING)
        names.update(c["name"] for c in discover_aiedbg_spec() if c["blocking"])
        return sorted(names)

    def _blocked_tui(self, args):
        """True (and explains) if this is a live TUI command a non-interactive
        front-end must not run."""
        if not self.no_tui:
            return False
        typed = " ".join(str(a) for a in args).lower()
        for name in self.blocking_names():
            if typed.startswith(name):
                print("error: '%s' is a live/interactive aiedbg view that never "
                      "exits, so it cannot run in this console — it would block "
                      "for %gs and drop the aiegdb session.\n"
                      "  Run it in a terminal instead:  aiedbg -d %s %s\n"
                      "  For a live view here, use the grid overlay in the UI."
                      % (name, self.passthrough_timeout, self.device, typed))
                return True
        return False

    def _passthrough(self, args):
        """Run a verbatim aiedbg command (raw passthrough). Echoes stdout."""
        if self._blocked_tui(args):
            return
        args = [str(a) for a in args]
        # Auto-inject --work-dir for callstack commands when the user has not
        # already supplied it and a work_dir is known from the active app.
        if (self.work_dir and "--work-dir" not in args
                and len(args) >= 2 and args[0] == "callstack"):
            # aiedbg callstack <subcommand> --work-dir <dir> [col row]
            args = [args[0], args[1], "--work-dir", self.work_dir] + args[2:]
        if args and args[0] == "callstack":
            # aiedbg's top-level dispatcher rewrites xsdb:// targets to
            # baremetal:// before forwarding to the callstack Click CLI, causing
            # a ~120s TCP timeout.  Invoke the Click CLI directly so the correct
            # backend type is preserved.
            #   aiedbg callstack show --work-dir W col row
            #   \u2192 python -m aiedbg.callstack.unified_cli
            #         --work-dir W --device-type D --target T show col row
            sub = args[1:]  # everything after "callstack"
            work_dir_val = self.work_dir
            # extract --work-dir from sub if user supplied it
            if "--work-dir" in sub:
                idx = sub.index("--work-dir")
                work_dir_val = sub[idx + 1]
                sub = sub[:idx] + sub[idx + 2:]
            cli_cmd = [sys.executable, "-m", "aiedbg.callstack.unified_cli",
                       "--device-type", self.device]
            if work_dir_val:
                cli_cmd += ["--work-dir", work_dir_val]
            if self.target:
                cli_cmd += ["--target", self.target]
            cli_cmd += sub
            cmd = cli_cmd
        else:
            cmd = ["aiedbg", "-d", self.device]
            if self.target:
                cmd += ["--target", self.target]
            cmd += args
        if self.dry_run:
            print("  [dry-run] would execute: " + " ".join(cmd))
            return
        timeout = self.passthrough_timeout
        try:
            subprocess.run(cmd, timeout=timeout)
        except FileNotFoundError:
            print("Error: 'aiedbg' not found in PATH", file=sys.stderr)
        except subprocess.TimeoutExpired:
            print("Error: aiedbg timed out after %gs (%s). The JTAG link may be "
                  "blocked \u2014 a board run can hold it, or the target/"
                  "hw_server is unresponsive. Prefer a scoped read (e.g. "
                  "'target tile C R' then 'dma status') over an array-wide "
                  "'scan'." % (timeout, " ".join(cmd[3:])),
                  file=sys.stderr)

    def _reg_read(self, phys_col, row, off):
        """Decoded-path register read via aiediag (respects dry_run).

        Collects the raw address + raw value into the per-command sink so
        run_line can flush a light-yellow block at the bottom of the output."""
        return aiediag.run_aiedbg_reg_read(
            phys_col, row, off, target=self.target, device=self.device,
            dry_run=self.dry_run, sink=self._reg_trace)


    @staticmethod
    def _sim_int(tok):
        """Parse a decimal or 0x-prefixed argument. Raises ValueError."""
        return int(str(tok), 0)

    def _quiet_reads(self):
        """Detach the per-command register-read sink for the duration of a
        sweep, returning the saved one. An array-wide scan collects hundreds of
        reads, and flushing them all as the yellow trace block buries the table
        they were gathered to produce."""
        saved = self._reg_trace
        self._reg_trace = []
        return saved

    def _sim_passthrough(self, args):
        args = [str(a) for a in args]
        verb = args[0].lower() if args else ""
        rest = args[1:]
        sub = rest[0].lower() if rest else ""
        cmd = " ".join(args)

        if verb == "reg" and sub == "read":
            self._sim_reg_read_cmd(rest[1:])
            return
        if verb == "reg" and sub == "read-mmio":
            self._sim_reg_read_mmio_cmd(rest[1:])
            return
        if verb == "mem" and sub == "read":
            self._sim_mem_read_cmd(rest[1:])
            return
        if verb == "tile" and sub == "list":
            self._sim_tile_list()
            return
        if verb == "scan" and sub in ("cores", "core"):
            self._sim_scan_cores()
            return
        if verb == "scan" and sub == "dma":
            self._sim_scan_dma()
            return
        if verb == "show" and sub in ("cores", "dmastatus", "dmaevent"):
            print(f"  ('show {sub}' is a live TUI grid; showing a single scan. "
                  f"For continuous updates use the AIE Debug pane's `live` "
                  f"checkbox.)")
            if sub == "cores":
                self._sim_scan_cores()
            else:
                self._sim_scan_dma()
            return

        if verb == "reg" and sub == "lookup":
            self._sim_reg_lookup_cmd(rest[1:])
            return
        if verb == "callstack" and sub in ("tiles", "host"):
            AieGdb._passthrough(self, args)
            return

        if verb in _SIM_SCOPED_DECODED and self.tile is None:
            print(f"error: '{verb}' decodes one tile's registers, so select a "
                  f"tile first:\n  {_SIM_SCOPED_DECODED[verb]}")
            return

        if verb == "reg" and sub in ("write", "write-mmio"):
            if getattr(self, "sim_writes", False):
                print(f"error: '{cmd}' is not implemented over the debug "
                      f"socket yet (this simulator does accept writes).")
            else:
                print(f"error: '{cmd}' needs a write, and this simulator bound "
                      f"its debug socket read-only. Relaunch the sim with "
                      f"AIEHLC_DBG_ALLOW_WRITE=1 to permit register writes.")
            return
        if verb == "callstack":
            print(f"error: '{cmd}' unwinds live core state through aiedbg's own "
                  f"JTAG connection to --target, so it would unwind the board "
                  f"named by $AIEDBG_TARGET, not this sim.\n"
                  f"  Offline views do work here: callstack tiles, callstack "
                  f"host.\n"
                  f"  For live core state, use:  pc   and   status")
            return

        if verb == "scan" and sub == "switch":
            self._sim_scan_switch()
            return

        if getattr(self, "sim_target", None):
            self._sim_forward(args)
            return
        print(f"error: '{cmd}' is an aiedbg passthrough with no simulator "
              f"equivalent. Read-only commands that work here: status, pc, dma, "
              f"event, channels, bd, switch, scan switch/cores/dma, reg "
              f"read/read-mmio/lookup, mem read, tile list, log, callstack "
              f"tiles/host.")

    def _replay_passthrough(self, args):
        """aiedbg passthroughs on a `replay://` capture (see patch_gdb_for_replay).

        Reads are served in-process by the same implementations the simulator
        uses (they only need _reg_read and the schedule tiles); anything that
        writes, unwinds a live core or needs a repainting grid is refused."""
        from aiedbg.transport.replay import refusal
        args = [str(a) for a in args]
        verb = args[0].lower() if args else ""
        rest = args[1:]
        sub = rest[0].lower() if rest else ""
        cmd = " ".join(args)
        if verb == "reg" and sub in ("write", "write-mmio"):
            print("error: " + refusal(f"'{cmd}'", self.target))
            return
        if verb == "callstack" and sub not in ("tiles", "host"):
            print("error: " + refusal(f"'{cmd}' (unwinds live core state over "
                                      f"JTAG)", self.target)
                  + "\n  For the captured core state use:  pc   and   status")
            return
        if verb == "show":
            print(f"  ('show {sub}' is a live TUI grid; a replay holds one "
                  f"captured state, so showing a single scan.)")
            if sub == "cores":
                self._sim_scan_cores()
            elif sub in ("dmastatus", "dmaevent"):
                self._sim_scan_dma()
            elif sub in ("switch", "switches"):
                self._sim_scan_switch()
            else:
                self._replay_forward(args)
            return
        if (verb, sub) in _REPLAY_INPROCESS or verb in _SIM_SCOPED_DECODED:
            AieGdb._sim_passthrough(self, args)
            return
        self._replay_forward(args)

    def _replay_forward(self, args):
        """Run a command aiegdb does not decode itself through the aiedbg CLI
        on the same replay target (in this interpreter, so no PATH lookup)."""
        import aiedbg
        cmd = [sys.executable, "-m", "aiedbg.cli.main",
               "-d", self._sim_reg_device(), "-t", self.target] + list(args)
        if self.dry_run:
            print("  [dry-run] would execute: " + " ".join(cmd))
            return
        env = dict(os.environ)
        src = os.path.dirname(os.path.dirname(os.path.abspath(aiedbg.__file__)))
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (src, env.get("PYTHONPATH", "")) if p)
        try:
            r = subprocess.run(cmd, timeout=self.passthrough_timeout, env=env,
                               capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            print(f"Error: aiedbg timed out after {self.passthrough_timeout}s "
                  f"({' '.join(args)})")
            return
        out = (r.stdout or "") + (r.stderr or "")
        if out:
            print(out.rstrip("\n"))

    def _sim_forward(self, args):
        """Forward a read-only command to the real aiedbg CLI over this sim's
        `sim://` socket target — the same SimBackend the standalone CLI uses, so
        commands aiegdb does not decode in-process still reach the array."""
        target = getattr(self, "sim_target", None)
        if not target:
            print("error: no simulator socket to forward to")
            return
        cmd = ["aiedbg", "-d", self._sim_reg_device(), "-t", target] + list(args)
        if self.dry_run:
            print("  [dry-run] would execute: " + " ".join(cmd))
            return
        try:
            subprocess.run(cmd, timeout=self.passthrough_timeout)
        except FileNotFoundError:
            print("Error: 'aiedbg' not found in PATH", file=sys.stderr)
        except subprocess.TimeoutExpired:
            print(f"Error: aiedbg timed out after {self.passthrough_timeout}s "
                  f"({' '.join(cmd[3:])})", file=sys.stderr)

    def _sim_reg_device(self):
        """Device whose register JSON to use for named-register and lookup
        resolution. The console's device is often 'simulator', which ships none,
        so fall back to an aie2ps device (pal/vek385 share the aie2ps reg_dir)
        when the sim is Gen2."""
        from aiedbg.device.config import DEVICE_CONFIGS
        dev = (self.device or "").strip().lower()
        if DEVICE_CONFIGS.get(dev, {}).get("reg_dir"):
            return dev
        return "pal" if str(self.aie_version) == "2ps" else (dev or "pal")

    def _sim_resolve_offset(self, col, row, tok):
        """Numeric offset, or a named register resolved through the device's
        register JSON. Prints and returns None when a name cannot be resolved."""
        try:
            return self._sim_int(tok)
        except ValueError:
            pass
        try:
            from aiedbg.api import (resolve_register_address,
                                    RegisterNotFoundError)
        except ImportError:
            print(f"error: cannot resolve register name {tok!r}")
            return None
        try:
            off, _decode = resolve_register_address(
                col, row, tok, self._sim_reg_device())
            return off
        except RegisterNotFoundError as e:
            print(f"error: {e}")
            return None

    def _sim_reg_read_mmio_cmd(self, args):
        """`reg read-mmio FULL_ADDR` — one READ32. The full MMIO address encodes
        col/row/offset exactly as the board's does, so decompose it and read the
        tile register over the socket."""
        if len(args) < 1:
            print("usage: reg read-mmio <mmio_addr>")
            return
        try:
            full = self._sim_int(args[0])
        except ValueError:
            print(f"error: non-numeric address in 'reg read-mmio "
                  f"{' '.join(args)}'")
            return
        from aiedbg.transport.baremetal import decompose_mmio_addr
        col, row, off = decompose_mmio_addr(full)
        self._reg_read(col, row, off)

    def _sim_reg_lookup_cmd(self, args):
        """`reg lookup <scope> <register>` — offline register-name search over
        the packaged JSON, exactly like `aiedbg reg lookup`."""
        if len(args) < 2:
            print("usage: reg lookup <scope> <register>")
            return
        from aiedbg.device.regaddr import addr as reg_addr
        dev = self._sim_reg_device()
        try:
            result = reg_addr(dev, args[0], args[1])
        except ValueError as e:
            print(f"error: {e}")
            return
        if not result:
            print(f"  no matches for scope={args[0]!r} register={args[1]!r}")
            return
        print(f"  best: {result['module']}  {result['register']}  "
              f"{result['offset']}  (score={result['score']})")
        matches = result.get("all_matches", [])
        if len(matches) > 1:
            print(f"  all matches ({len(matches)}):")
            for m in matches[:15]:
                print(f"    {m['module']:30s} {m['register']:42s} "
                      f"{m['offset']:12s} score={m['score']}")
            if len(matches) > 15:
                print(f"    ... and {len(matches) - 15} more")

    def _sim_reg_read_cmd(self, args):
        """`reg read [col row] OFF|NAME` — one READ32. Names resolve through the
        same table aiedbg uses; at tile scope _tile_cmd injects col/row, so both
        arities land here."""
        if len(args) >= 3:
            col_tok, row_tok, off_tok = args[0], args[1], args[2]
        elif len(args) == 1 and self.tile is not None:
            col_tok, row_tok, off_tok = (str(self.phys_col),
                                         str(self.tile["row"]), args[0])
        else:
            print("usage: reg read <col> <row> <offset|name>   "
                  "(col/row auto-filled at tile scope)")
            return
        try:
            phys_col, row = self._sim_int(col_tok), self._sim_int(row_tok)
        except ValueError:
            print(f"error: non-numeric col/row in 'reg read {' '.join(args)}'")
            return
        off = self._sim_resolve_offset(phys_col, row, off_tok)
        if off is None:
            return
        self._reg_read(phys_col, row, off)

    def _sim_mem_read_cmd(self, args):
        """`mem read [col row] ADDR NWORDS` — a loop of READ32s, printed as a
        4-words-per-line hex dump like aiedbg's."""
        try:
            if len(args) >= 4:
                phys_col, row = self._sim_int(args[0]), self._sim_int(args[1])
                addr, nwords = self._sim_int(args[2]), self._sim_int(args[3])
            elif len(args) >= 2 and self.tile is not None:
                phys_col, row = self.phys_col, self.tile["row"]
                addr, nwords = self._sim_int(args[0]), self._sim_int(args[1])
            else:
                print("usage: mem read <col> <row> <addr> <nwords 1-256>   "
                      "(col/row auto-filled at tile scope)")
                return
        except ValueError:
            print(f"error: non-numeric argument in 'mem read {' '.join(args)}'")
            return
        nwords = max(1, min(nwords, 256))
        saved = self._quiet_reads()
        try:
            words = aiediag.run_aiedbg_mem_read(
                phys_col, row, addr, nwords, dry_run=self.dry_run,
                reader=lambda c, r, o: self._reg_read(c, r, o))
        finally:
            self._reg_trace = saved
        if not words:
            print(f"  no data read from tile({phys_col},{row}) 0x{addr:X}")
            return
        if len(words) < nwords:
            print(f"  (short read: {len(words)} of {nwords} words)")
        for i in range(0, len(words), 4):
            print(f"  0x{addr + i * 4:08X}: "
                  + "  ".join(f"0x{w:08X}" for w in words[i:i + 4]))

    def _sim_tile_list(self):
        """`tile list` — from the provenance JSON rather than a board probe.
        Same source the console already uses for `channels`."""
        tiles = self._load_tiles()
        if not tiles:
            print("  no schedule_view.json tiles found "
                  f"(json_dir={self.json_dir or 'unset'})")
            return
        print(f"  {'tile':<12} {'type':<9} {'phys_col':<9} channels")
        for t in sorted(tiles, key=lambda x: (x.get("loc", [0, 0])[1],
                                              x.get("loc", [0, 0])[0])):
            loc = t.get("loc", [None, None])
            col, row = loc[0], loc[1]
            chans = ", ".join(f"{c.get('direction', '?')}{c.get('channel', '?')}"
                              for c in t.get("dma_channels", [])) or "-"
            print(f"  ({col},{row}){'':<6} {t.get('type', '?'):<9} "
                  f"{(col or 0) + self.startcol:<9} {chans}")

    def _sim_scan_cores(self):
        """`scan cores` — Core_Status + PC for every core tile in the design."""
        tiles = [t for t in self._load_tiles() if t.get("type") == "core"]
        if not tiles:
            print("  no core tiles in this design")
            return
        entries, _ = aiediag.load_linemap()
        off = aiediag.core_status_offset(self.aie_version)
        saved = self._quiet_reads()
        rows = []
        try:
            for t in sorted(tiles, key=lambda x: (x.get("loc", [0, 0])[1],
                                                  x.get("loc", [0, 0])[0])):
                col, row = t["loc"][0], t["loc"][1]
                pcol = col + self.startcol
                rows.append((col, row,
                             self._reg_read(pcol, row, off),
                             self._reg_read(pcol, row, aiediag.CORE_PC_OFFSET)))
        finally:
            self._reg_trace = saved
        print(f"  {'tile':<10} {'state':<12} {'PC':<10} source / stalls")
        for col, row, raw, pcv in rows:
            if raw is None and pcv is None:
                print(f"  ({col},{row}){'':<4} {'unreachable':<12}")
                continue
            if raw is None:
                state, why = "unknown", "core status read failed"
            else:
                dec = aiediag.decode_core_status(raw)
                if dec["error_halt"]:
                    state = "error_halt"
                elif dec["debug_halt"]:
                    state = "debug_halt"
                elif dec["done"]:
                    state = "done"
                elif dec["stalls"]:
                    state = "stalled"
                elif dec["enable"]:
                    state = "running"
                else:
                    state = "idle"
                why = ", ".join(dec["stalls"])
            pc = None if pcv is None else pcv & aiediag.CORE_PC_MASK
            pctxt = "-" if pc is None else f"0x{pc:05X}"
            hit = (aiediag.pc_to_source(entries, pc)
                   if entries and pc is not None else None)
            if hit and not why:
                why = f"{hit['file']}:{hit['line']}"
            line = f"  ({col},{row}){'':<4} {state:<12} {pctxt:<10} {why}"
            print(aiediag.red(line) if state in ("error_halt", "stalled")
                  else line)

    def _sim_scan_switch(self):
        """`scan switch` at partition scope — stream-switch config for every
        tile in this design.

        Deliberately NOT forwarded to the aiedbg CLI. That path scans the whole
        DEVICE grid from DEVICE_CONFIGS (84 tiles for `pal`, 418 for `vek280`)
        and reaches it through SimBackend.read_mem, which has no bulk opcode and
        so walks the full 228-word switch block one READ32 round trip per word —
        ~18k round trips, each its own SystemC wake/drain cycle. The console
        gives up reading after 60s, so `scan switch` was the one sim command
        that could not finish. read_switch needs 35-48 of those words and this
        design has a couple of dozen tiles, which is why the UI's own switch
        scan (same registers, design grid) returns fine.
        """
        from aiedbg.debugui import switch_scan

        tiles = self._load_tiles()
        if not tiles:
            print("  no schedule_view.json tiles found "
                  f"(json_dir={self.json_dir or 'unset'})")
            return
        saved = self._quiet_reads()
        rows = []
        try:
            for t in sorted(tiles, key=lambda x: (x.get("loc", [0, 0])[1],
                                                  x.get("loc", [0, 0])[0])):
                col, row = t["loc"][0], t["loc"][1]
                phys_col = col + self.startcol
                ttype = t.get("type") or aiediag.tile_type_for_row(
                    row, self.aie_version)
                dec = switch_scan.read_tile_switch(
                    ttype, phys_col, row, reg_read_fn=self._reg_read)
                rows.append((col, row, ttype,
                             switch_scan.summarize_decoded(ttype, dec)))
                # A tile that will not read means the transport is gone, not the
                # routing — every later tile fails the same way, and grinding
                # through them reports a dead socket as an idle array.
                if dec is None:
                    print(aiediag.bold(
                        f"  ABORTED: tile({col},{row}) did not respond after "
                        f"{len(rows) - 1} tile(s) read — check the simulator is "
                        f"still running (the socket file outlives the process)."))
                    break
        finally:
            self._reg_trace = saved
        n = {"programmed": 0, switch_scan.EMPTY: 0, switch_scan.UNREACHABLE: 0}
        for _, _, _, e in rows:
            n[e["state"]] = n.get(e["state"], 0) + 1
        print(f"  stream_switch tiles={len(rows)}  "
              f"programmed={n['programmed']}  idle={n[switch_scan.EMPTY]}  "
              f"unreachable={n[switch_scan.UNREACHABLE]}")
        for col, row, ttype, e in rows:
            if e["state"] == switch_scan.UNREACHABLE:
                print(f"  ({col},{row}){'':<4} {ttype:<9} unreachable")
                continue
            if e["state"] == switch_scan.EMPTY:
                continue
            parts = [(f"{c['slave']}->{c['master']}" if c["mode"] == "circuit"
                      else f"{c['master']}[pkt arb={c['arbiter']} "
                           f"msel_en=0x{c['msel_en']:x}]")
                     for c in e["connections"]]
            print(f"  ({col},{row}){'':<4} {ttype:<9} "
                  f"masters={e['enabled_masters']}  {', '.join(parts)}")
        print("  (for the flows through one tile: target tile <col> <row>, "
              "then scan switch)")

    def _sim_scan_dma(self):
        """`scan dma` — one status register per DMA channel of every tile.

        Sweeps all channels the tile type has, not just the ones the schedule
        maps: an unmapped channel is still real hardware and can still be left
        in an error or stalled state by an earlier run, which is what a scan is
        for. Mapped channels are starred so the used set stays legible."""
        tiles = self._load_tiles()
        if not tiles:
            print("  no schedule_view.json tiles found "
                  f"(json_dir={self.json_dir or 'unset'})")
            return
        saved = self._quiet_reads()
        rows = []
        try:
            for t in sorted(tiles, key=lambda x: (x.get("loc", [0, 0])[1],
                                                  x.get("loc", [0, 0])[0])):
                loc = t.get("loc", [None, None])
                col, row = loc[0], loc[1]
                ttype = t.get("type", "core")
                mapped = {(str(ch.get("direction", "")).lower(),
                           int(ch["channel"]))
                          for ch in t.get("dma_channels", [])
                          if ch.get("channel") is not None}
                for d, c in aiediag.dma_channels_for(ttype):
                    off = aiediag.compute_reg_offset(ttype, d, c,
                                                     self.aie_version)
                    rows.append((col, row, d, c,
                                 self._reg_read(col + self.startcol, row, off),
                                 (d, c) in mapped))
        finally:
            self._reg_trace = saved
        print(f"  {'tile':<10} {'chan':<8} {'state':<10} {'BD':<5} "
              f"{'qsize':<6} detail        (* = used by the schedule)")
        for col, row, d, c, raw, mapped in rows:
            chan = f"{d}{c}" + ("*" if mapped else " ")
            if raw is None:
                print(f"  ({col},{row}){'':<4} {chan:<8} {'unreachable':<10}")
                continue
            dec = aiediag.decode_dma_status(raw)
            stalls = [n for n, on in (("lock_acq", dec["stall_lock_acq"]),
                                      ("lock_rel", dec["stall_lock_rel"]),
                                      ("stream", dec["stall_stream"]),
                                      ("tct", dec["stall_tct"])) if on]
            errs = [n for n, on in (("bd_unavail", dec["err_bd_unavail"]),
                                    ("bd_invalid", dec["err_bd_invalid"])) if on]
            if errs:
                state = "error"
            elif stalls:
                state = "stalled"
            elif dec["channel_running"]:
                state = "running"
            else:
                state = dec["status_str"].lower()
            detail = ", ".join(errs + stalls) or dec["status_str"]
            line = (f"  ({col},{row}){'':<4} {chan:<8} {state:<10} "
                    f"{dec['cur_bd']:<5} {dec['q_size']:<6} {detail}")
            print(aiediag.red(line) if state in ("error", "stalled") else line)

    # ---- dispatch --------------------------------------------------------
    def run_line(self, line):
        """Run one command, then flush any collected register reads as a
        light-yellow brace block at the bottom of the output.

        The per-command sink is reset here so each command shows only its own
        reads. Passthrough commands (reg/mem/scan) run aiedbg uncaptured and
        print addresses natively, so they don't feed the sink."""
        self._reg_trace = []
        try:
            return self._dispatch(line)
        finally:
            block = aiediag.format_reg_read_block(self._reg_trace)
            if block:
                print(block)

    def _dispatch(self, line):
        line = line.strip()
        if not line or line.startswith("#"):
            return True
        line = _expand_parens(line)
        parts = line.split()
        verb = parts[0].lower()
        args = parts[1:]

        # universal commands (available in every scope)
        if verb in ("exit", "quit", "q"):
            return False
        if verb == "help":
            self._help()
            return True
        if verb in ("?", "commands", "cmds"):
            self._commands()
            return True
        if verb == "spec":
            # Machine-readable grammar for front-ends (browser autocomplete).
            print(json.dumps({"scope": self.scope_name(),
                              "spec": command_spec()}, indent=1))
            return True
        if verb in ("where", "info", "pwd"):
            self._where()
            return True
        if verb in ("up", ".."):
            self._up()
            return True
        if verb == "top":
            self.tile = None
            self.channel = None
            return True
        if verb in ("target", "tar"):
            self._target(args)
            return True
        if verb == "set":
            self._set(args)
            return True

        # bare navigation shortcuts
        if verb == "tile":
            # `tile list` is an aiedbg passthrough; `tile 0 0` is navigation.
            if len(args) >= 2 and args[0].lstrip("-").isdigit():
                self._target(["tile"] + args)
                return True
            if len(args) == 1 and args[0].lower() == "list":
                self._scope_passthrough(parts)
                return True
            self._target(["tile"] + args)
            return True
        if verb == "channel":
            self._target(["channel"] + args)
            return True
        if _is_dir_ch(verb) and not args:
            # bare `mm2s0` selects a channel
            self._target(["channel", verb])
            return True

        # scope-specific handling
        if self.channel is not None:
            self._channel_cmd(verb, args, parts)
        elif self.tile is not None:
            self._tile_cmd(verb, args, parts)
        else:
            self._partition_cmd(verb, args, parts)
        return True

    # ---- navigation ------------------------------------------------------
    def _target(self, args):
        if not args:
            print("usage: target partition|tile <c> <r>|channel <dir_ch>")
            return
        obj = args[0].lower()
        rest = args[1:]
        if obj == "partition":
            self._config_partition(rest)
            self.tile = None
            self.channel = None
            print(f"scope -> {self.prompt().rstrip()}")
            return
        if obj == "tile":
            if len(rest) < 2 or not (rest[0].lstrip("-").isdigit()
                                     and rest[1].lstrip("-").isdigit()):
                print("usage: target tile <col> <row>   (e.g. tar tile(0,0))")
                return
            col, row = int(rest[0]), int(rest[1])
            self.tile = {"col": col, "row": row,
                         "type": aiediag.tile_type_for_row(row, self.aie_version)}
            self.channel = None
            print(f"scope -> {self.prompt().rstrip()}  "
                  f"(phys_col={self.phys_col}, row={row})")
            return
        if obj == "channel":
            if not rest:
                print("usage: target channel <dir_ch>   (e.g. mm2s0, s2mm1)")
                return
            self._push_channel(rest[0])
            return
        if _is_dir_ch(obj):
            self._push_channel(obj)
            return
        print(f"target: unknown object {obj!r} "
              f"(partition|tile|channel|<dir_ch>)")

    def _push_channel(self, tok):
        if self.tile is None:
            print("error: select a tile first (e.g. `target tile 0 0`)")
            return
        d, c = _parse_dir_ch(tok)
        if d is None:
            print(f"error: bad channel {tok!r}; expected mm2s0/s2mm1")
            return
        self.channel = {"direction": d, "channel": c}
        print(f"scope -> {self.prompt().rstrip()}")

    def _config_partition(self, kwargs):
        for kv in kwargs:
            key, _, val = kv.partition("=")
            key = key.lower()
            if key == "startcol":
                try:
                    self.startcol = int(val)
                except ValueError:
                    print(f"bad startcol: {val}")
            elif key == "target":
                self.target = val or None
            elif key == "device":
                self.device = val or self.device
            elif key in ("aie", "aie-version", "aie_version"):
                self.aie_version = val or self.aie_version
            else:
                print(f"unknown partition option: {kv}")

    def _set(self, args):
        if len(args) < 2:
            print("usage: set startcol N | set target ... | set device ... | "
                  "set aie 5|2ps")
            return
        self._config_partition([f"{args[0]}={args[1]}"])
        print(f"set {args[0]}={args[1]}")

    def _up(self):
        if self.channel is not None:
            self.channel = None
        elif self.tile is not None:
            self.tile = None
        else:
            print("already at partition scope")

    def _where(self):
        print(f"scope:     {self.prompt().rstrip()}")
        print(f"partition: startcol={self.startcol} device={self.device} "
              f"aie={self.aie_version} target={self.target or 'NONE'}")
        sock = getattr(self, "sim_dbg_socket", None)
        replay = getattr(self, "replay", None)
        if replay is not None:
            print(f"transport: {replay.describe()} — read-only, offline")
        elif sock:
            base, col_shift, row_shift = getattr(self, "sim_addr",
                                                 (0, 25, 20))
            print(f"transport: sim debug socket {sock} "
                  f"(base=0x{base:X} col<<{col_shift} row<<{row_shift}, "
                  f"writes={'enabled' if getattr(self, 'sim_writes', False) else 'refused'})")
        else:
            print(f"transport: aiedbg/JTAG -> {self.target or 'NONE'}")
        if self.tile is not None:
            print(f"tile:      logical col={self.tile['col']} row={self.tile['row']} "
                  f"type={self.tile['type']}  -> phys_col={self.phys_col}")
        if self.channel is not None:
            print(f"channel:   {self.channel['direction'].upper()} "
                  f"ch{self.channel['channel']}")

    # ---- partition scope -------------------------------------------------
    def _partition_cmd(self, verb, args, parts):
        # everything else is a verbatim aiedbg passthrough (explicit coords).
        self._scope_passthrough(parts)

    def _scope_passthrough(self, parts):
        self._passthrough(parts)

    # ---- tile scope ------------------------------------------------------
    def _tile_cmd(self, verb, args, parts):
        col, row = self.tile["col"], self.tile["row"]
        ttype = self.tile["type"]
        pc = self.phys_col

        if verb == "dma" and args:  # `dma <dir_ch>` decoded status
            self._dma_status_for(args[0])
            return
        if verb == "pc":
            self._pc()
            return
        if verb == "core" and args and args[0] in ("event", "events"):
            self._core_events()
            return
        if verb == "status" or (verb == "core" and (not args or args[0] == "status")):
            self._core_status()
            return
        if verb == "event":
            if args and args[0] in ("core", "module"):
                self._core_events()
            else:
                self._tile_events()
            return
        if verb in ("log", "klog"):
            self._klog()
            return
        if verb in ("channels", "chans"):
            self._list_channels()
            return
        # `show switch` / `switch` -> decoded stream-switch config. Intercepted
        # BEFORE the generic passthrough so aiedbg's `show cores`/`scan dma`
        # still pass through untouched.
        if (verb in ("switch", "switches")
                or (verb == "show" and args and args[0] in ("switch", "switches"))):
            self._show_switch()
            return
        if (verb == "scanswitch"
                or (verb == "scan" and args and args[0] == "switch")):
            self._scan_switch()
            return
        if verb == "reg" and args and args[0] in ("read", "write"):
            self._passthrough(["reg", args[0], str(pc), str(row)] + args[1:])
            return
        if verb == "mem" and args:
            self._passthrough(["mem", args[0], str(pc), str(row)] + args[1:])
            return
        # callstack show/layers/stream: auto-append col row from current tile
        # scope when the user hasn't supplied them.  unified_cli uses Work/
        # directory coordinates (col_row dir names), where row is aierow_offset
        # less than the physical/schedule row (aierow_offset=3 is hardcoded in
        # the unified_cli CoordinateMapper and is the shim+mem tile count).
        if (verb == "callstack" and args
                and args[0] in ("show", "layers", "stream")):
            sub = args[0]
            extra = args[1:]  # user-supplied flags (e.g. --enhanced) or col row
            has_coords = len(extra) >= 2 and extra[-2].lstrip("-").isdigit()
            if not has_coords:
                _aie_row_offset = 3  # shim (row 0) + mem tiles; matches unified_cli
                work_row = max(0, row - _aie_row_offset)
                extra = extra + [str(col), str(work_row)]
            self._passthrough(["callstack", sub] + extra)
            return
        # scan / tile list / show / anything else: verbatim (array-wide)
        self._scope_passthrough(parts)

    def _dma_status_for(self, tok):
        d, c = _parse_dir_ch(tok)
        if d is None:
            print(f"error: bad channel {tok!r}")
            return
        ttype = self.tile["type"]
        off = aiediag.compute_reg_offset(ttype, d, c, self.aie_version)
        raw = self._reg_read(self.phys_col, self.tile["row"], off)
        if raw is None:
            return
        dec = aiediag.decode_dma_status(raw)
        print(aiediag.format_dma_status(self.phys_col, self.tile["row"],
                                        d, c, dec))

    def _pc(self):
        if self.tile["type"] != "core":
            print(f"error: {self.tile['type']} tiles have no core PC register")
            return
        raw = self._reg_read(self.phys_col, self.tile["row"],
                             aiediag.CORE_PC_OFFSET)
        if raw is None:
            return
        pc = raw & aiediag.CORE_PC_MASK
        entries, lm = aiediag.load_linemap()
        hit = aiediag.pc_to_source(entries, pc) if entries else None
        if hit:
            print(aiediag.green(f"  PC=0x{pc:05X} -> {hit['file']}:{hit['line']}"))
        else:
            print(f"  PC=0x{pc:05X} (no line-map match)")

    def _core_status(self):
        if self.tile["type"] != "core":
            print(f"error: {self.tile['type']} tiles have no core status register")
            return
        off = aiediag.core_status_offset(self.aie_version)
        raw = self._reg_read(self.phys_col, self.tile["row"], off)
        if raw is None:
            return
        dec = aiediag.decode_core_status(raw)
        print(aiediag.format_core_status(self.phys_col, self.tile["row"], dec))

    def _klog(self):
        if self.tile["type"] != "core":
            print(f"error: {self.tile['type']} tiles have no core klog buffer")
            return
        saved = self._quiet_reads()
        try:
            res = aiediag.read_klog(
                self.phys_col, self.tile["row"], self.target, self.device,
                self.dry_run,
                reader=((lambda c, r, o: self._reg_read(c, r, o))
                        if getattr(self, "sim_dbg_socket", None) else None))
        finally:
            self._reg_trace = saved
        if res is None:
            print(f"  klog read failed for tile({self.phys_col},{self.tile['row']})")
            return
        wi, words = res
        print(aiediag.format_klog(self.phys_col, self.tile["row"], wi, words))

    def _tile_events(self):
        ttype = self.tile["type"]
        pc, row = self.phys_col, self.tile["row"]
        if ttype == "shim":
            # _reg_read collects addr+value into the sink for each read.
            for off in (aiediag.SHIM_EVT_STATUS_REG0,
                        aiediag.SHIM_EVT_STATUS_REG1):
                self._reg_read(pc, row, off)
        elif ttype == "memtile":
            regs = [self._reg_read(pc, row, off)
                    for off in aiediag.MEMTILE_EVT_STATUS_REGS]
            sel_reg = self._reg_read(pc, row, aiediag.MEMTILE_DMA_EVENT_SEL_REG)
            if not all(v is None for v in regs):
                print(aiediag.format_memtile_dma_events(pc, row, regs, sel_reg))
        else:
            regs4 = [self._reg_read(pc, row, off)
                     for off in aiediag.MEM_EVT_STATUS_REGS]
            if not all(v is None for v in regs4):
                print(aiediag.format_core_mem_dma_events(pc, row, regs4))

    def _core_events(self):
        """Full core-MODULE event list (0x34200..) — distinct from `event`,
        which decodes the memory-module DMA events (0x14200..)."""
        if self.tile["type"] != "core":
            print(f"error: {self.tile['type']} tiles have no core module events")
            return
        pc, row = self.phys_col, self.tile["row"]
        regs4 = [self._reg_read(pc, row, off)
                 for off in aiediag.CORE_EVT_STATUS_REGS]
        if not all(v is None for v in regs4):
            print(aiediag.format_core_module_events(pc, row, regs4))

    def _list_channels(self):
        col, row = self.tile["col"], self.tile["row"]
        tiles = self._load_tiles()
        found = False
        for t in tiles:
            if t.get("loc", [None, None])[:2] == [col, row]:
                found = True
                chans = t.get("dma_channels", [])
                if not chans:
                    print("  (no dma channels)")
                for ch in chans:
                    print(f"  {ch.get('direction', '?')}{ch.get('channel', '?')}"
                          f"  flow_index={ch.get('flow_index')}")
                break
        if not found:
            print(f"  tile ({col},{row}) not found in schedule_view.json")

    # ---- stream switch (show switch / scan switch) -----------------------
    def _read_switch_at(self, col, row):
        """Read+decode the stream switch of the tile at logical (col,row).

        One bulk mem read per tile on hardware; per-register reads on the
        simulator (cheap IPC) and in dry_run (tests mock _reg_read).
        """
        from aiedbg.debugui import switch_scan

        phys_col = col + self.startcol
        ttype = aiediag.tile_type_for_row(row, self.aie_version)
        reg_read_fn = None
        mem_read_fn = None
        dev = (self.device or "").strip().lower()
        if getattr(self, "sim_dbg_socket", None) or dev == "simulator" \
                or self.dry_run:
            reg_read_fn = self._reg_read
        else:
            from aiedbg.transport import xsdb_py
            if xsdb_py.is_xsdb_target(self.target):
                try:
                    mem_read_fn = xsdb_py.get_client(self.target).mem_read_fn()
                except xsdb_py.XsdbPyError:
                    pass
        # One tile is 35-48 registers and a scan walks many of them; flushing
        # that as the yellow trace block buries the decoded table it produced.
        saved = self._quiet_reads()
        try:
            dec = switch_scan.read_tile_switch(
                ttype, phys_col, row,
                reg_read_fn=reg_read_fn,
                mem_read_fn=mem_read_fn,
                target=self.target,
                device=self.device)
        finally:
            self._reg_trace = saved
        readable = dec is not None
        if dec is None:
            dec = aiediag.read_switch(ttype, lambda off: None)
        self._last_switch_readable = readable
        return phys_col, ttype, dec

    def _show_switch(self):
        col, row = self.tile["col"], self.tile["row"]
        phys_col, ttype, dec = self._read_switch_at(col, row)
        print(aiediag.format_switch(phys_col, row, ttype, dec))

    def _switch_neighbors(self, col, row, dec):
        """On-array neighbor tiles reachable from this tile's enabled
        directional ports. An enabled MASTER hops out; an enabled directional
        SLAVE means an upstream neighbor feeds in (walk it too). Returns a set
        of (ncol, nrow)."""
        out = set()
        for m in dec["masters"]:
            if not m["enable"]:
                continue
            nb = aiediag.master_neighbor(col, row, m["type"], m["num"],
                                         self.aie_version)
            if nb and nb[0] == "tile":
                out.add((nb[1], nb[2]))
        # Upstream: a directional enabled slave is fed by the opposite-direction
        # master of the adjacent tile — same delta as a master hop of that dir.
        for s in dec["slaves"]:
            if not s["enable"] or s["type"] not in aiediag._DIR_DELTA:
                continue
            if s["type"] == "SOUTH" and row == 0:
                continue  # shim SOUTH = PL/NoC boundary, no tile there
            dcr = aiediag._DIR_DELTA[s["type"]]
            out.add((col + dcr[0], row + dcr[1]))
        # Drop hops that land off the device. The bound is on the PHYSICAL
        # column, which is what the read addresses: a logical column inside the
        # array can still be off-array once startcol is added.
        return {(c, r) for (c, r) in out
                if aiediag.on_array(c + self.startcol, r, self.aie_version)}

    def _scan_switch(self):
        """Flow-trace: BFS the reachable set of tiles from this one along
        enabled directional ports, read each switch, then assemble the
        end-to-end flows that pass through the origin tile."""
        origin = (self.tile["col"], self.tile["row"])
        switches = {}          # (col,row) -> decoded switch
        meta = {}              # (col,row) -> (phys_col, ttype)
        visited = set()
        queue = [origin]
        truncated = False
        unreadable = None
        while queue:
            # Each tile costs 45-230 register reads, so an unprogrammed array --
            # where every port reads back enabled -- fans out far enough to blow
            # the console's 60s timeout. Stop and say so instead of hanging.
            if len(visited) >= self.SWITCH_SCAN_MAX_TILES:
                truncated = True
                break
            cr = queue.pop(0)
            if cr in visited:
                continue
            visited.add(cr)
            col, row = cr
            phys_col, ttype, dec = self._read_switch_at(col, row)
            switches[cr] = dec
            meta[cr] = (phys_col, ttype)
            # A tile that will not read means the transport died (simulator
            # exited, stale socket, JTAG dropped) -- every remaining tile will
            # fail the same way. Grinding through them burns the console's 60s
            # deadline and reports the dead link as an idle array.
            if not self._last_switch_readable:
                unreadable = cr
                break
            for nb in self._switch_neighbors(col, row, dec):
                if nb not in visited:
                    queue.append(nb)
        if unreadable:
            print(aiediag.bold(
                f"  ABORTED: tile{unreadable} did not respond after "
                f"{len(visited) - 1} tile(s) read. The transport is gone, not "
                f"the routing -- check the simulator is still running "
                f"(the socket file outlives the process)."))
        if truncated:
            print(aiediag.bold(
                f"  note: stopped at {self.SWITCH_SCAN_MAX_TILES} tiles with "
                f"{len(queue)} still queued -- the walk is not complete. "
                f"Ports reading back enabled across the whole array usually "
                f"means the switch was never programmed."))
        # Per-tile decoded config.
        print(aiediag.bold(f"== stream switches reachable from tile{origin} "
                           f"({len(visited)} tiles) =="))
        for cr in sorted(visited):
            phys_col, ttype = meta[cr]
            print(aiediag.format_switch(phys_col, cr[1], ttype, switches[cr]))
        # Assemble end-to-end flows for every enabled master of the origin tile.
        print(aiediag.bold(f"== flows through tile{origin} =="))
        chains = self._assemble_flows(origin, switches)
        if not chains:
            print("  (no enabled connections through this tile)")
        for chain in chains:
            print("  " + chain)

    def _slave_source(self, cr, slave_type, slave_num, switches):
        """Walk one hop UPSTREAM from a directional slave port of tile `cr`: the
        neighbor whose opposite-direction master feeds it. Returns
        (upstream_cr, master_port_label) or None (terminal / off-grid / not
        discovered)."""
        if slave_type not in aiediag._OPPOSITE_DIR:
            return None
        if slave_type == "SOUTH" and cr[1] == 0:
            return None
        dcr = aiediag._DIR_DELTA[slave_type]
        up = (cr[0] + dcr[0], cr[1] + dcr[1])
        if up[0] < 0 or up[1] < 0 or up not in switches:
            return None
        return up, aiediag.port_label(aiediag._OPPOSITE_DIR[slave_type], slave_num)

    def _port_at(self, cr):
        """'(phys_col,row)' for readability."""
        return f"({cr[0] + self.startcol},{cr[1]})"

    def _assemble_flows(self, origin, switches):
        """For each enabled master of the origin tile, walk upstream to its
        source and downstream to its sink(s); return printable chain strings.
        Nodes are `PORT@(c,r)`; upstream ends at the origin master and each
        downstream tail lists the nodes after it, so nothing is duplicated."""
        chains = []
        dec = switches.get(origin)
        if not dec:
            return chains
        for m in dec["masters"]:
            if not m["enable"]:
                continue
            up_nodes = self._trace_upstream(origin, m, switches, set())
            for tail in self._trace_downstream(origin, m, switches, set()):
                chains.append(" -> ".join(up_nodes + tail))
        return chains

    def _trace_upstream(self, cr, master, switches, guard):
        """Follow master.config (its source slave) back toward the flow origin.
        Returns a node list ending with this master, e.g.
        ['DMA0@(0,2)', 'NORTH0@(0,2)']. `guard` makes a cycle terminate."""
        here = f"{master['port']}@{self._port_at(cr)}"
        if cr in guard:
            return [here]
        guard = guard | {cr}
        slave_ports = aiediag.STRM_SW_SLAVE_PORTS[
            aiediag.tile_type_for_row(cr[1], self.aie_version)]
        idx = master["config"]
        if not (0 <= idx < len(slave_ports)):
            return [f"slave#{idx}?@{self._port_at(cr)}", here]
        st, sn = slave_ports[idx]
        src_label = f"{aiediag.port_label(st, sn)}@{self._port_at(cr)}"
        if st in aiediag.STRM_SW_TERMINALS:
            return [src_label, here]
        src = self._slave_source(cr, st, sn, switches)
        if src is None:
            return [src_label, here]
        up_cr, up_label = src
        up_dec = switches.get(up_cr)
        up_master = next((mm for mm in up_dec["masters"]
                          if mm["port"] == up_label and mm["enable"]),
                         None) if up_dec else None
        if up_master is None:
            return [src_label, here]
        return self._trace_upstream(up_cr, up_master, switches, guard) + [here]

    def _trace_downstream(self, cr, master, switches, guard):
        """From an enabled master, hop to the neighbor and follow every enabled
        master the arriving slave feeds. Returns a list of node-lists (the nodes
        AFTER master@cr). `guard` on (tile,slave) makes a cycle terminate."""
        nb = aiediag.master_neighbor(cr[0], cr[1], master["type"], master["num"],
                                     self.aie_version)
        if nb is None:
            return [["<off-grid>"]]
        if nb[0] == "terminal":
            # A non-directional master IS the endpoint (already in the chain);
            # the shim SOUTH boundary adds an explicit PL/NoC/DDR terminal.
            if master["type"] in aiediag.STRM_SW_TERMINALS:
                return [[]]
            return [[nb[1]]]
        ncr, arr = (nb[1], nb[2]), (nb[3], nb[4])
        arr_lbl = aiediag.port_label(*arr)
        key = (ncr, arr_lbl)
        if key in guard:
            return [[f"[{arr_lbl}]@{self._port_at(ncr)} (cycle)"]]
        guard = guard | {key}
        ndec = switches.get(ncr)
        if ndec is None:
            return [[f"[{arr_lbl}]@{self._port_at(ncr)}"]]
        nttype = aiediag.tile_type_for_row(ncr[1], self.aie_version)
        try:
            arr_idx = aiediag.STRM_SW_SLAVE_PORTS[nttype].index(arr)
        except ValueError:
            return [[f"[{arr_lbl}]@{self._port_at(ncr)}"]]
        tails = []
        for mm in ndec["masters"]:
            if mm["enable"] and mm["config"] == arr_idx:
                node = f"{mm['port']}@{self._port_at(ncr)}"
                for sub in self._trace_downstream(ncr, mm, switches, guard):
                    tails.append([node] + sub)
        return tails or [[f"[{arr_lbl}]@{self._port_at(ncr)} (sink)"]]

    # ---- channel scope ---------------------------------------------------
    def _channel_cmd(self, verb, args, parts):
        d = self.channel["direction"]
        c = self.channel["channel"]
        ttype = self.tile["type"]
        pc, row = self.phys_col, self.tile["row"]

        if verb in ("status",) or (verb == "dma" and args and args[0] == "status"):
            self._dma_status_for(f"{d}{c}")
            return
        if verb == "dma" and args and args[0] in ("counter",):
            self._dma_counter(args[1:])
            return
        if verb == "counter":
            self._dma_counter(args)
            return
        if verb == "dma":  # bare `dma` -> status
            self._dma_status_for(f"{d}{c}")
            return
        if verb == "bd":
            self._bd()
            return
        if verb == "event":
            self._channel_events()
            return
        if verb in ("log", "klog"):
            self._klog()
            return
        if verb == "reg" and args and args[0] in ("read", "write"):
            self._passthrough(["reg", args[0], str(pc), str(row)] + args[1:])
            return
        if verb == "mem" and args:
            self._passthrough(["mem", args[0], str(pc), str(row)] + args[1:])
            return
        self._scope_passthrough(parts)

    def _bd(self):
        d = self.channel["direction"]
        c = self.channel["channel"]
        col, row = self.tile["col"], self.tile["row"]
        dfsche, _ = self._load_jsons()
        tile = aiediag.find_tile_in_json(dfsche, col, row)
        ch = aiediag.find_channel_in_tile(tile, d, c) if tile else None
        if ch is None:
            print(f"  channel {d.upper()} ch{c} not found for tile({col},{row}) "
                  f"in provenance JSON")
            return
        bd_ids = [bd["bd_id"] for bd in ch.get("bd_chain", [])]
        if bd_ids:
            mask = aiediag.BD_LEN_MASK[aiediag._bd_type_key(
                self.tile["type"], self.aie_version)]
            hw = {}
            for bd_id in bd_ids:
                off = aiediag.bd_length_offset(
                    self.tile["type"], self.aie_version, bd_id)
                word0 = self._reg_read(self.phys_col, row, off)
                hw[bd_id] = None if word0 is None else (word0 & mask) * 4
            if all(v is None for v in hw.values()):
                hw = None
        else:
            hw = None
        print(aiediag.format_bd_chain(ch, hw))

    def _channel_events(self):
        d = self.channel["direction"]
        c = self.channel["channel"]
        ttype = self.tile["type"]
        pc, row = self.phys_col, self.tile["row"]
        if ttype == "shim":
            shim_ev = self._load_shim_events()
            reg0 = self._reg_read(pc, 0, aiediag.SHIM_EVT_STATUS_REG0)
            reg1 = self._reg_read(pc, 0, aiediag.SHIM_EVT_STATUS_REG1)
            bits = aiediag.decode_shim_event_status(d, c, reg0, reg1)
            if bits:
                print(aiediag.format_shim_event_status(pc, d, c, bits, shim_ev))
        elif ttype == "memtile":
            regs = [self._reg_read(pc, row, off)
                    for off in aiediag.MEMTILE_EVT_STATUS_REGS]
            sel_reg = self._reg_read(pc, row, aiediag.MEMTILE_DMA_EVENT_SEL_REG)
            if all(v is None for v in regs):
                return
            sel = aiediag.memtile_dma_sel_for_channel(sel_reg, d, c)
            if sel is None:
                print(f"  {d.upper()} ch{c} is not currently mapped to an event "
                      f"slot (DMA_EVENT_CHANNEL_SELECTION=0x{(sel_reg or 0):08X}); "
                      f"showing all slots:")
                print(aiediag.format_memtile_dma_events(pc, row, regs, sel_reg))
                return
            emap = aiediag.MEMTILE_DMA_EVENT_IDS[(d, sel)]
            started = aiediag._evt_active(emap["START_TASK"], regs)
            finished_bd = aiediag._evt_active(emap["FINISHED_BD"], regs)
            finished = aiediag._evt_active(emap["FINISHED_TASK"], regs)
            error = aiediag._evt_active(emap["ERROR"], regs)
            label = f"{d.upper()} ch{c} (SEL{sel})"
            print(f"  {label} events tile({pc},{row}):")
            print(f"    START_TASK:    {'SET' if started else 'not set'}")
            print(f"    FINISHED_BD:   {'SET' if finished_bd else 'not set'}")
            print(f"    FINISHED_TASK: {'SET' if finished else 'not set'}")
            print(f"    ERROR:         {'SET' if error else 'not set'}"
                  f"{'  (S2MM/MM2S direction-wide)' if error else ''}")
            print(aiediag._memtile_evt_verdict(label, started, finished_bd,
                                               finished, error))
        else:
            emap = aiediag.CORE_MEM_DMA_EVENT_IDS.get((d, c))
            if emap is None:
                print(f"  no event map for {d}{c}")
                return
            regs4 = [self._reg_read(pc, row, off)
                     for off in aiediag.MEM_EVT_STATUS_REGS]
            if all(v is None for v in regs4):
                return
            started = aiediag._evt_active(emap["START_TASK"], regs4)
            finished_bd = aiediag._evt_active(emap["FINISHED_BD"], regs4)
            finished = aiediag._evt_active(emap["FINISHED_TASK"], regs4)
            error = aiediag._evt_active(emap["ERROR"], regs4)
            print(f"  {d.upper()} ch{c} events tile({pc},{row}):")
            print(f"    START_TASK:    {'SET' if started else 'not set'}")
            print(f"    FINISHED_BD:   {'SET' if finished_bd else 'not set'}")
            print(f"    FINISHED_TASK: {'SET' if finished else 'not set'}")
            print(f"    ERROR:         {'SET' if error else 'not set'}")
            if error:
                print(aiediag.red("    >> DMA ERROR event active"))
            elif started and finished:
                print(aiediag.green("    >> started and finished (completed)"))
            elif started and finished_bd:
                print(aiediag.yellow("    >> started, some BD(s) finished, but "
                                     "task never finished (still running or stuck)"))
            elif started:
                print(aiediag.yellow("    >> started but never finished (stuck)"))
            else:
                print(aiediag.yellow("    >> never started (start_io not issued?)"))

    # ---- performance counters (dma counter) ------------------------------
    def _dma_counter(self, args):
        """Read (default) or set up AIE performance counters for this channel's
        DMA. Read-only unless `setup` is given (an explicit write)."""
        if args and args[0].lower() == "setup":
            self._dma_counter_setup(args[1:])
            return
        d = self.channel["direction"]
        c = self.channel["channel"]
        ttype = self.tile["type"]
        pc, row = self.phys_col, self.tile["row"]
        if ttype == "memtile":
            print("  memtile perf counters not supported (MEM_TILE module uses a "
                  "different counter bank than the core memory module)")
            return
        bank = PERF_OFFSETS[_perf_key(ttype)]
        print(f"  Perf counters ({_perf_key(ttype)}) tile({pc},{row}) "
              f"for {d.upper()} ch{c}:")
        ctrl = self._reg_read(pc, row, bank["ctrl0"])
        cnt0 = self._reg_read(pc, row, bank["cnt"][0])
        cnt1 = self._reg_read(pc, row, bank["cnt"][1])
        if self.dry_run:
            return
        fields = {}
        if ctrl is not None:
            for name, (lsb, mask) in _PERF_FIELDS.items():
                fields[name] = (ctrl >> lsb) & mask
        self._print_counter("cnt0", cnt0, fields.get("cnt0_start"),
                            fields.get("cnt0_stop"), ttype)
        self._print_counter("cnt1", cnt1, fields.get("cnt1_start"),
                            fields.get("cnt1_stop"), ttype)

    def _print_counter(self, label, val, start, stop, ttype):
        if start is None:
            print(f"    {label}: value={'?' if val is None else val} "
                  f"(control0 unread)")
            return
        if start == 0 and stop == 0:
            print(f"    {label}: value={val}  (inactive: start==stop==0)")
            return
        s_lbl = _evt_label(ttype, start)
        e_lbl = _evt_label(ttype, stop)
        print(f"    {label}: value={val}  (start={s_lbl} stop={e_lbl})")

    def _dma_counter_setup(self, args):
        """INTRUSIVE: program CNT0 to count this channel's FINISHED_TASK (default)
        or START_TASK event via a reg write to CONTROL0."""
        d = self.channel["direction"]
        c = self.channel["channel"]
        ttype = self.tile["type"]
        pc, row = self.phys_col, self.tile["row"]
        if ttype == "memtile":
            print("  memtile perf counters not supported (MEM_TILE module uses a "
                  "different counter bank than the core memory module)")
            return
        which = (args[0].lower() if args else "finished")
        evt_name = "START_TASK" if which.startswith("start") else "FINISHED_TASK"
        if ttype == "shim":
            emap = aiediag.SHIM_DMA_EVENT_IDS.get((d, c), {})
        else:
            emap = aiediag.CORE_MEM_DMA_EVENT_IDS.get((d, c), {})
        eid = emap.get(evt_name)
        if eid is None:
            print(f"  no {evt_name} event id for {d}{c} on {ttype}")
            return
        bank = PERF_OFFSETS[_perf_key(ttype)]
        # CNT0_START = CNT0_STOP = eid so the counter increments on each event.
        ctrl_val = (eid & 0x7F) | ((eid & 0x7F) << 8)
        print(aiediag.yellow(
            f"  [intrusive] programming CONTROL0=0x{ctrl_val:08X} "
            f"(CNT0 start/stop={evt_name}={eid})"))
        self._passthrough(["reg", "write", str(pc), str(row),
                           f"0x{bank['ctrl0']:X}", f"0x{ctrl_val:X}"])
        val = self._reg_read(pc, row, bank["cnt"][0])
        if not self.dry_run:
            print(f"  cnt0 value now: {val}")

    # ---- help ------------------------------------------------------------
    def _help(self):
        print("Navigation (any scope):")
        print("  target partition [startcol=N] [target=..] [device=..] [aie=5|2ps]")
        print("  target tile <col> <row>   (or: tile 0 0 / tar tile(0,0))")
        print("  target channel <dir_ch>   (or: channel mm2s0 / tar s2mm1)")
        print("  up | ..    pop one level      top    go to partition")
        print("  where|info breadcrumb + phys_col/row + target/device")
        print("  set startcol N | set target .. | set device .. | set aie ..")
        print("  ? | commands  list only the current-level commands")
        print("  help | exit | quit")
        if self.channel is not None:
            print("Channel scope:")
            print("  dma status | status     decoded DMA status register")
            print("  bd                      BD chain (JSON) + live HW lengths")
            print("  event                   per-channel DMA start/finish/error")
            print("  dma counter | counter   AIE perf counters (read-only)")
            print("  dma counter setup [finished|started]   (INTRUSIVE write)")
            print("  log | klog              dump kernel klog buffer (core tiles only)")
            print("  reg read OFF            passthrough (col/row auto-filled)")
        elif self.tile is not None:
            print("Tile scope (col/row auto-injected):")
            print("  dma <dir_ch>            decoded DMA status")
            print("  pc                      core PC -> source (linemap)")
            print("  status | core [status]  decoded core status (enable/reset/stall)")
            print("  event                   event-status regs (decoded)")
            print("  log | klog              dump kernel klog buffer (core tiles only)")
            print("  channels | chans        list this tile's channels")
            print("  show switch | switch    decoded stream-switch config")
            print("  scan switch             flow-trace connections through this tile")
            print("  reg read OFF | reg write OFF VAL | mem read ADDR LEN")
            print("  scan .. | tile list | show ..   (array-wide passthrough)")
        else:
            print("Partition scope (explicit col/row):")
            print("  reg read C R OFF | reg write C R OFF VAL | mem read ..")
            print("  scan dma|cores | tile list | show ..  (aiedbg passthrough)")

    def _commands(self):
        """List only the commands available at the *current* scope level
        (`?`). Unlike `help`, this omits the universal navigation block and
        shows just what applies here, plus how to descend/ascend.

        Rendered from COMMAND_SPEC rather than hand-written so this listing, the
        browser autocomplete and the MCP discovery tool always agree."""
        scope = self.scope_name()
        print(f"{scope} scope commands  ({self.prompt().rstrip()}):")
        for c in command_spec()[scope]:
            sig = c["name"] + (" " + c["args"] if c["args"] else "")
            alias = ("  [" + " | ".join(c["aliases"]) + "]") if c["aliases"] else ""
            flag = "  (INTRUSIVE write)" if c["intrusive"] else ""
            # Trailing two spaces are explicit, not padding: a long sig would
            # otherwise butt straight against the summary and the browser
            # console's `?`-output parser splits on that gap.
            print(f"  {sig:<36}  {c['summary']}{alias}{flag}")
        if scope == "channel":
            print("  up | ..    -> tile scope     top -> partition")
        elif scope == "tile":
            print("  target channel <dir_ch> (or: channel mm2s0) -> descend")
            print("  up | ..    -> partition scope")
        else:
            print("  target tile <col> <row> (or: tile 0 0) -> descend")
        print("Universal: target|tar | set | where|info | help | exit  "
              "(help = full reference)")

    # ---- loops -----------------------------------------------------------
    def interactive(self):
        if _HAVE_READLINE:
            try:
                readline.read_history_file(HISTORY_FILE)
            except (OSError, FileNotFoundError):
                pass
        print("aiegdb - GDB-like AIE debug console. Type 'help' or 'exit'.")
        print(f"  device={self.device} startcol={self.startcol} "
              f"aie={self.aie_version} target={self.target or 'NONE'}"
              f"{'  [DRY-RUN]' if self.dry_run else ''}")
        try:
            while True:
                try:
                    line = input(self.prompt())
                except EOFError:
                    print()
                    break
                except KeyboardInterrupt:
                    print("^C")
                    continue
                if not self.run_line(line):
                    break
        finally:
            if _HAVE_READLINE:
                try:
                    readline.write_history_file(HISTORY_FILE)
                except OSError:
                    pass

    def batch(self, commands):
        for line in commands:
            for sub in line.split(";"):
                sub = sub.strip()
                if not sub:
                    continue
                print(f"{self.prompt()}{sub}")
                if not self.run_line(sub):
                    return

    def serve_stdin(self):
        """Framed REPL over stdin/stdout for a long-lived daemon subprocess.

        One command per stdin line; after each, emit a marker line whose
        remainder is the current prompt/scope so the reader knows the command
        finished and can update its breadcrumb. An exception in run_line must
        not kill the server. Exit on EOF or an exit/quit command.
        """
        def emit_marker():
            sys.stdout.write(_SERVER_MARKER + self.prompt().rstrip() + "\n")
            sys.stdout.flush()

        emit_marker()  # initial scope so the daemon learns the starting prompt
        for raw in sys.stdin:
            line = raw.rstrip("\n")
            keep_going = True
            try:
                keep_going = self.run_line(line)
            except Exception as e:  # never let a bad command kill the server
                print(f"error: {e}")
            sys.stdout.flush()
            emit_marker()
            if keep_going is False:
                break



_IPC_READ32    = 0x11
_IPC_STATUS_OK = 0x00
_IPC_REQ_FMT   = "<BxxxQI"
_IPC_RESP_FMT  = "<BxxxxxxxQ"
_IPC_RESP_SIZE = struct.calcsize(_IPC_RESP_FMT)


def _ipc_recvall(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def sim_ipc_read32(dbg_socket_path, addr):
    """Send one READ32 over the PS debug socket; return the value or None."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5.0)
        s.connect(dbg_socket_path)
        s.sendall(struct.pack(_IPC_REQ_FMT, _IPC_READ32, addr, 0))
        raw = _ipc_recvall(s, _IPC_RESP_SIZE)
        s.close()
        if raw is None or len(raw) < _IPC_RESP_SIZE:
            return None
        status, value = struct.unpack(_IPC_RESP_FMT, raw)
        return int(value) if status == _IPC_STATUS_OK else None
    except OSError:
        return None


def sim_tile_addr(phys_col, row, offset, base_addr, col_shift, row_shift):
    return base_addr + (phys_col << col_shift) + (row << row_shift) + offset


def sim_addr_params_from_env():
    """(base, col_shift, row_shift) from the AEG_SIM_* env vars, with the Gen2
    defaults when unset. The daemon fills these from the simulator's own
    dbg_info.json / aie_control_config.json, so they cannot drift from the .so."""
    base_s = os.environ.get("AEG_SIM_BASE_ADDR", "").strip()
    col_s  = os.environ.get("AEG_SIM_COL_SHIFT", "").strip()
    row_s  = os.environ.get("AEG_SIM_ROW_SHIFT", "").strip()
    try:
        return (int(base_s, 0) if base_s else 0,
                int(col_s) if col_s else 25,
                int(row_s) if row_s else 20)
    except ValueError:
        print("warning: invalid AEG_SIM_* address params; using defaults",
              file=sys.stderr)
        return 0, 25, 20


def patch_gdb_for_simulator(gdb, dbg_socket=None, addr_params=None):
    """Point one AieGdb at a simulator debug socket instead of a JTAG target.

    After patching, decoded reads (dma, pc, event, channels, bd) go over the
    socket, and the aiedbg passthroughs are served by _sim_passthrough — which
    reimplements the read-only ones (reg read, mem read, scan cores, scan dma,
    tile list) as READ32 loops and refuses only what genuinely needs JTAG or a
    write. Forwarding to aiedbg is never an option here: it has no sim target
    and would answer from whatever board --target names.

    Returns True when the transport was installed."""
    dbg_socket = (dbg_socket
                  or os.environ.get("AEG_PS_IPC_DBG_SOCKET", "").strip())
    if not dbg_socket:
        print("warning: simulator backend selected but no debug socket is set; "
              "register reads would return None", file=sys.stderr)
        return False
    base, col_shift, row_shift = addr_params or sim_addr_params_from_env()
    # One connection for this AieGdb, not one per register: the decoded commands
    # read tens of registers each and the _sim_passthrough loops (mem read, scan
    # cores, scan dma) read hundreds, which is what overwhelms the simulator's
    # per-connection thread spawn. See aiedbg.transport.sim.SimIpcConn.
    conn = SimIpcConn(dbg_socket)
    _read = conn.read32

    def _sim_reg_read(self_gdb, phys_col, row, off):
        addr = sim_tile_addr(phys_col, row, off, base, col_shift, row_shift)
        val = _read(addr)
        if val is None:
            print(f"sim: READ32 failed at 0x{addr:016x} "
                  f"(col={phys_col} row={row} off=0x{off:x}) — the simulator "
                  f"is not running, or the socket is stale", file=sys.stderr)
        trace = getattr(self_gdb, "_reg_trace", None)
        if trace is not None:
            trace.append((phys_col, row, off, val))
        return val

    gdb._reg_read = types.MethodType(_sim_reg_read, gdb)
    gdb._passthrough = types.MethodType(AieGdb._sim_passthrough, gdb)
    gdb.sim_conn = conn
    gdb.sim_dbg_socket = dbg_socket
    gdb.sim_addr = (base, col_shift, row_shift)
    gdb.sim_target = "sim://" + dbg_socket
    gdb.sim_writes = bool((aiediag.load_dbg_info(dbg_socket) or {})
                          .get("writes_enabled", False))
    return True


def patch_gdb_for_replay(gdb, target=None):
    """Point one AieGdb at a `replay://` capture instead of a live target.

    Decoded reads (dma, pc, status, event, bd, switch, log) go through the
    in-process replay backend; passthroughs are served by _replay_passthrough,
    which reuses the simulator's read-only implementations (reg read, mem read,
    scan cores/dma/switch, tile list) and refuses writes, live callstack
    unwinding and the TUI grids. Returns the ReplayBackend."""
    from aiedbg.transport import replay as _replay
    target = target or gdb.target
    be = _replay.get_backend(target)
    gdb.target = target
    gdb.replay = be
    if not getattr(gdb, "device", None) or gdb.device in ("pal", "simulator"):
        gdb.device = be.device_type

    def _replay_reg_read(self_gdb, phys_col, row, off):
        val = None if self_gdb.dry_run else be.peek(phys_col, row, off)
        if val is None and not self_gdb.dry_run:
            print(f"replay: tile({phys_col},{row}) 0x{off:X} was not captured",
                  file=sys.stderr)
        trace = getattr(self_gdb, "_reg_trace", None)
        if trace is not None:
            trace.append((phys_col, row, off, val))
        return val

    gdb._reg_read = types.MethodType(_replay_reg_read, gdb)
    gdb._passthrough = types.MethodType(AieGdb._replay_passthrough, gdb)
    gdb.sim_target = None
    gdb.sim_writes = False
    return be


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="aiegdb",
        description="GDB-like scoped CLI frontend over aiedbg for live AIE debug")
    ap.add_argument("--target", default=None,
                    help="aiedbg target xsdb://host:port "
                         "(default: $AIEDBG_TARGET, then ~/.aiedbg_env)")
    ap.add_argument("--device", default="pal", help="aiedbg -d device (default pal)")
    ap.add_argument("--startcol", type=int, default=None,
                    help="physical column offset: phys_col = col + startcol "
                         "(default: read from provenance JSON, else 0)")
    ap.add_argument("--aie-version", default=None,
                    help="AIE version for register offsets; accepts compiler "
                         "numbers (1/2/5) or debug strings (2ps), normalized via "
                         "debug_aie_version_from_gen "
                         "(default: auto-detected from provenance JSON)")
    ap.add_argument("--json-dir", default=None,
                    help="dir with provenance/schedule_view JSONs (auto-detected)")
    ap.add_argument("--work-dir", default=None,
                    help="aiecompiler Work/ dir auto-injected into callstack commands "
                         "(e.g. /path/to/example/Work); skipped if the user supplies "
                         "--work-dir explicitly in the command")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the aiedbg commands instead of running them")
    ap.add_argument("-c", "--command", default=None,
                    help="run ';'-separated commands non-interactively, then exit")
    ap.add_argument("--script", default=None,
                    help="run commands from FILE non-interactively, then exit")
    ap.add_argument("--server", action="store_true",
                    help="framed stdin/stdout REPL for a daemon subprocess "
                         "(one command per line; marker line after each)")
    args = ap.parse_args(argv)

    load_aiedbg_env()
    target = resolve_env_target(args.target)

    gdb = AieGdb(target=target, device=args.device, startcol=args.startcol,
                 aie_version=args.aie_version, json_dir=args.json_dir,
                 dry_run=args.dry_run, work_dir=args.work_dir)

    # Resolve startcol: explicit --startcol wins, else read from provenance JSON.
    if args.startcol is None:
        gdb._load_jsons()
        gdb.startcol = aiediag.startcol_from_jsons(gdb._dfsche, gdb._dmaphop) or 0
    else:
        gdb.startcol = args.startcol

    # Resolve aie_version (JSON wins so a compiler number from aiehlc.sh cannot
    # select the wrong offset map):
    #   1. provenance JSON aie_gen (authoritative, already a debug string)
    #   2. explicit --aie-version, normalized through the mapper (5 -> 2ps)
    #   3. warn loudly and fall back to a default
    gdb._load_jsons()
    ver = aiediag.aie_version_from_jsons(gdb._dfsche, gdb._dmaphop)
    if ver is None and args.aie_version is not None:
        ver = aiediag.debug_aie_version_from_gen(args.aie_version)
    if ver is None:
        ver = "2ps"
        print(f"warning: could not resolve aie_version from provenance JSON or "
              f"--aie-version flag; falling back to '{ver}'. Register reads may "
              f"be wrong.", file=sys.stderr)
    gdb.aie_version = ver

    from aiedbg.transport.replay import is_replay_target
    if is_replay_target(gdb.target):
        patch_gdb_for_replay(gdb)
    elif os.environ.get("AEG_PS_IPC_DBG_SOCKET", "").strip():
        patch_gdb_for_simulator(gdb)

    if args.server:
        # Framed stdin/stdout for the daemon: no terminal, so a live TUI grid
        # would hang the caller rather than render.
        gdb.no_tui = True
        gdb.serve_stdin()
        return
    if args.command:
        gdb.batch([args.command])
        return
    if args.script:
        with open(args.script) as f:
            gdb.batch(f.readlines())
        return
    gdb.interactive()


#: `$VAR`, `${VAR}`, `${VAR:-default}`, `${VAR:=default}`.
_ENV_VAR_RE = re.compile(r"\$\{(\w+)(?::[-=]([^{}]*))?\}|\$(\w+)")


def _expand_env_value(val, seen, depth=0):
    """Expand shell parameter references in `val` the way `source` would, so that
    parsing the file and sourcing it cannot disagree. Without this,
    `AIEDBG_TARGET=xsdb://$VEK385IP:3121` — the whole point of naming the board
    once — would come back with the reference unresolved.

    `seen` (an earlier assignment in this same file) wins over the environment,
    because by the time the shell reached this line it would have overwritten the
    inherited value. The environment is the fallback for names the file never
    assigns, and the `:-` default the last resort.
    """
    if "$" not in val or depth > 4:
        return val

    def sub(m):
        name = m.group(1) or m.group(3)
        cur = seen.get(name) or os.environ.get(name)
        if cur:
            return cur
        default = m.group(2)
        if default is None:
            return m.group(0)
        return _expand_env_value(default, seen, depth + 1)

    return _ENV_VAR_RE.sub(sub, val)


def usable_target(target):
    """`target` unless it is really an unfilled aiedbg-config placeholder.

    aiedbg-config writes `VEK385IP="${VEK385IP:-CHANGEME}"` live rather than
    commented, so an unedited file yields `xsdb://CHANGEME:3121` — which would be
    reported as a configured board and then fail much later as a connect
    timeout, instead of the far more legible "no target set". Sourcing that file
    exports the placeholder too, so the check has to sit on the resolved value
    rather than inside the file reader: $AIEDBG_TARGET is consulted first and
    would otherwise walk straight past it.
    """
    target = (target or "").strip()
    if not target or config.FILL_IN in target:
        return None
    return target


def resolve_env_target(explicit=None):
    """The startup target for every entry point: an explicit --target, then
    $AIEDBG_TARGET, then ~/.aiedbg_env. Shared so the daemon, the aiegdb console
    and the MCP servers cannot disagree about which board they are on."""
    return usable_target(explicit
                         or os.environ.get("AIEDBG_TARGET")
                         or _target_from_aiedbg_env())


#: Describe the shell that ran, not the toolchain it set up. bash sets COLUMNS
#: and LINES from the subshell's terminal, which is not this process's.
_ENV_FILE_SKIP = frozenset(("PWD", "OLDPWD", "SHLVL", "_", "COLUMNS", "LINES"))

#: Set to skip load_aiedbg_env entirely, for a shell that is already set up or
#: one where running the file is unwanted.
NO_ENV_FILE = "AIEDBG_NO_ENV_FILE"


def load_aiedbg_env(path=None, timeout=120):
    """Source ~/.aiedbg_env in a subshell and adopt what it sets. Returns the
    names adopted, empty if there was nothing to do.

    Reading AIEDBG_TARGET out of the file is not enough on its own: live reads
    shell out to `xsdb`, which reaches PATH only through Vitis' settings64.sh,
    and that is a `source` line the file *parser* necessarily skips. The result
    was a daemon that knew exactly which board you meant and then failed Connect
    with "xsdb not found in PATH" — with no hint that sourcing the file was the
    fix. Running it makes the file mean the same thing whether or not the user
    sourced it first.

    The file wins over the surrounding shell, deliberately: it is what these
    tools source, so editing it has to be how you switch boards. `--target`
    still overrides it, and NO_ENV_FILE skips it entirely. An unfilled template
    exports the placeholder, which `usable_target` discards.
    """
    path = path or os.path.expanduser("~/.aiedbg_env")
    if os.environ.get(NO_ENV_FILE) or not os.path.isfile(path):
        return []
    # The file's own output is discarded rather than forwarded: this also runs
    # inside a stdio MCP server, where a stray write to stdout corrupts the
    # protocol. Failures show up as an empty diff, which is the right outcome
    # anyway — nothing was set up, so nothing is adopted.
    script = '{ . "$1"; } >/dev/null 2>&1; env -0'
    try:
        out = subprocess.run(["bash", "-c", script, "bash", path],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []

    adopted = []
    for chunk in out.stdout.split(b"\0"):
        key, eq, val = chunk.decode("utf-8", "replace").partition("=")
        if not eq or not key or key in _ENV_FILE_SKIP:
            continue
        if os.environ.get(key) != val:
            os.environ[key] = val
            adopted.append(key)
    return adopted


def _target_from_aiedbg_env(path=None):
    """Read AIEDBG_TARGET from ~/.aiedbg_env, so the debug tools work after a
    restart without a manual `source`. `aiedbg-config` writes this file.

    The file is parsed, not executed: only this one key is honoured, and lines
    that are not assignments (the `source .../settings64.sh` line) are skipped.
    """
    path = path or os.path.expanduser("~/.aiedbg_env")
    seen = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):]
                key, eq, val = line.partition("=")
                if not eq:
                    continue
                key = key.strip()
                val = _expand_env_value(val.strip().strip('"').strip("'"), seen)
                if key == "AIEDBG_TARGET":
                    return usable_target(val)
                seen[key] = val
    except OSError:
        pass
    return None


if __name__ == "__main__":
    main()
