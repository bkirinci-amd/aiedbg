<!-- Copyright (C) 2025 Advanced Micro Devices, Inc. All Rights Reserved.
     SPDX-License-Identifier: Apache-2.0 -->
---
name: aiedbg-reference
description: PRECEDENCE - this skill owns the UNDERLYING `aiedbg` tool and its source tree at <aiedbg> (tool/aiegdb in the AIEHLC repo); every other debug skill stops at aiegdb's wrapper, this one goes beneath it. Read when you need a raw aiedbg command or flag that aiegdb does NOT wrap (`scan cores`, `scan dma`, `scan switch`, `reg read-mmio`, `mem read`, `callstack layers/stream`, `aiedbg-deploy`), when you need a NAMED REGISTER or its numeric offset (`reg lookup` - offline, needs no board), when aiediag's decode disagrees with what the board reports and you must settle it against aiedbg's own register tables, or when the device is NOT this repo's default `pal` (vek280 / vck190 / vek385 have different geometry AND different core-status offsets, and only vek385/pal have named registers or event decoding at all). Carries the question-to-document routing table for the tree's docs (CLAUDE.md, docs/architecture.md, src/aiedbg/skills/shared/skills/aiedbg-vek385/SKILL.md, src/aiedbg/skills/shared/skills/aiedbg-vek280/SKILL.md, README.md, docs/deploy/manual-steps.md, docs/debugging/testkernel-scenarios.md, docs/cli/*), the TCP / XSDB / simulator backend split with the VEK385-is-XSDB-only constraint, the device matrix straight from src/aiedbg/device/config.py, the tile-to-MMIO formula, and which README commands (`lock`, `debug`, `routing`) are documented but have no subparser and will simply fail. aie_exec spelling is aiegdb-console's, symptom-to-root-cause procedure is dma-stall-triage's, permission to read the board at all is session-provenance's.
---

# aiedbg — the tool underneath aiegdb

**Audience: both.** (a) The embedded debug assistant spawned by
`schedule_debug_server.py` for the browser UI's LLM tab, and (b) ordinary Claude Code
sessions in the AIEHLC repo. Both have file tools, so every "go read <path>" below is
actionable. The embedded assistant reaches aiedbg only *indirectly*, via
`mcp__aiegdb__aie_exec` passthrough — no shell — so use this file to decide **what to ask
for**, and read the tree's source when a decode is in doubt.

## 1. Where it lives — resolve it, do not assume it

**The path differs per machine. Never hardcode one.** Every `<aiedbg>` below is the
aiedbg source tree (the directory holding `pyproject.toml` and `src/aiedbg/`); in the
AIEHLC repo it is `tool/aiegdb/`. Resolve it in this order:

1. **Your context.** The system prompt's "Where this app lives on disk" block carries an
   `aiedbg clone:` line, and `mcp__debugui__get_backend_status()` returns the same value
   under `aiedbg_paths.src`. This is the daemon's own resolution — the tree it is running
   from — so prefer it.
2. **An explicit override.** `$AIEDBG_SRC` points at a different aiedbg tree.
3. **The installed dist.** `script/install_aiegdb.sh` makes an *editable* install, whose
   source is recorded in `direct_url.json`:
   `python3 -c "import importlib.metadata as m;print(m.distribution('aiedbg').read_text('direct_url.json'))"`

Confirm a candidate by checking `<aiedbg>/CLAUDE.md` exists — that is the daemon's own test.

- **Executable:** `which aiedbg` (`~/.local/bin/aiedbg` when installed,
  `<aiedbg>/bin/aiedbg` for the uninstalled wrappers `aiehlc.sh` uses)
- **Package code:** `python3 -c "import aiedbg,os;print(os.path.dirname(aiedbg.__file__))"`
  — `<aiedbg>/src/aiedbg` for an editable install or the wrappers.

## 2. Question → document routing table

| You need | Read (absolute path) |
|---|---|
| One-page orientation: modules, device matrix, connection env vars, key diagnostic registers | `<aiedbg>/CLAUDE.md` |
| How the backends actually work end to end; the proxy/JTAG topology diagrams; callstack architecture; per-device PC/SP addressing; what is *not* implemented yet | `<aiedbg>/docs/architecture.md` |
| A VEK385/PAL-flavoured 7-phase debug procedure; the largest raw register list (locks, stream switch, shim DMA status/current-addr/remaining-count); named-register names | `<aiedbg>/src/aiedbg/skills/shared/skills/aiedbg-vek385/SKILL.md` |
| Same procedure for VEK280 (legacy, numeric addresses only) plus the TCP↔XSDB fallback troubleshooting ladder and `aiedbg-xsdb` alias pattern | `<aiedbg>/src/aiedbg/skills/shared/skills/aiedbg-vek280/SKILL.md` |
| Install, the copy-paste command menu per method (TCP, XSDB, simulator), XSDB speed expectations (`lock*` reads 4,864 registers → 2-5 min), which commands are offline | `<aiedbg>/README.md` |
| Board bring-up by hand: cluster-ping, power cycle, hw_server, `tar` numbers, `device program`, `dow -force`, the 3-console sequencing | `<aiedbg>/docs/deploy/manual-steps.md` |
| What a *known* bug looks like in registers — injected hang / memory violation / DMA corruption / early exit, each with expected `core_status_reg` and PC evidence | `<aiedbg>/docs/debugging/testkernel-scenarios.md` |
| The formal CLI contract: global options, per-command syntax, JSON output shapes, `aieshow` options | `<aiedbg>/docs/cli/reference.md` |
| The TCP wire protocol: frame layout, 4 opcodes, error struct, and the tile→MMIO address formula | `<aiedbg>/docs/cli/low-level-api.md` |

Code, when the docs are not enough (all under `<aiedbg>/src/aiedbg/`):
`cli/main.py` (argparse = the real grammar), `device/config.py`, `device/regaddr.py`,
`device/regdata.py`, `decode/events.py`, `decode/core_status.py`, `decode/dma_status.py`,
`transport/xsdb.py` + `transport/xsdb_py.py`, `transport/baremetal.py`,
`transport/sim.py`, `callstack/`.

## 3. Facts worth inlining

### Backend split
Three ways in, same JSON out:

- **TCP / baremetal** — `-t baremetal://HOST[:PORT]`, port 5555, needs a debug-server ELF
  running on the board's second APU core. Usually reached through a farm proxy
  (`AIEDBG_PROXY_HOST` / `AIEDBG_PROXY_PORT`, e.g. 15555). Length-prefixed binary
  protocol v1.2, opcodes `0x01` device info, `0x02` reg read, `0x03` reg write,
  `0x04` mem read (≤256 words).
- **XSDB / JTAG** — `-t xsdb://HOST[:PORT]` (3121), reads registers straight over JTAG
  through an existing `hw_server`; no board-side firmware. **XSDB requires an explicit
  `-d DEVICE`** — `cli/main.py` refuses with "XSDB backend requires explicit device
  specification" otherwise.
- **Simulator** — `-t sim://<path>.sock.dbg`, the live debug socket a running simulator
  opens (AIEHLC: `dbg/aiehlc_ps_<pid>.sock.dbg` beside `sim_config.sh`). Also needs `-d`.
- **VEK385 is XSDB-only on hardware**: the debug-server ELF is not supported there
  (CLAUDE.md, docs/architecture.md, README.md all state this). This repo's board target
  is an `xsdb://…:3121` URL, so you are on the XSDB path.

### Device matrix (verified against `src/aiedbg/device/config.py`)

| `-d` | Tiles (cols × rows) | reg_dir | core status offset | Named regs + event decode |
|---|---|---|---|---|
| `vck190` | 50 × 9 | none | `0x00032004` | no |
| `vek280` | 38 × 11 | none | `0x00032004` | no |
| `vek385` | 38 × 7 | `aie2ps` | `0x00038004` | yes |
| `pal` | 12 × 7 | `aie2ps` | `0x00038004` | yes |

"Legacy" (`vck190`, `vek280`) = numeric hex addresses only. "Enhanced"
(`vek385`, `pal`) = a register-name database ships with the package, so names resolve and
event-status registers are decoded to bit→event-name lists. **This repo defaults to
`pal`** (`aiegdb.py --device` default), i.e. the enhanced path.
`-d` also accepts `DEVICE-BOARD` (`vek280-4`); the prefix before the dash is the device.

### Named registers and register discovery — the distinguishing feature

`reg lookup SCOPE REGISTER` fuzzy-matches a register name and prints its offset. It is
handled **before any backend connection is opened** (`_cmd_reg_lookup`, "offline, no
backend"), so it works with no board, no session, and no target. It needs a device with
register definitions (`pal` or `vek385`):

```
aiedbg -d pal reg lookup core status
aiedbg --json -d pal reg lookup mem dma
```

Scopes are fuzzy too; they match module names such as `aie2ps_core_module`,
`aie2ps_memory_module`, `aie2ps_mem_tile_module` — `core`, `mem`, `tile`, `shim` all hit.
The backing tables ship inside the package at `aiedbg/device/data/aie2ps/*.json` — resolve
the directory with
`python3 -c "from aiedbg.device import data_dir;print(data_dir('aie2ps'))"`:
`aie2ps{tile,mem,shim}.json`, `aie2ps{tile,shim}dmastatus.json`, plus event-name maps
`core_events.json`, `core_mem_module_events.json`, `memtile_events.json`,
`shimtile_events.json`. Grep them to answer "what is at offset 0x…?" with no board.

### CLI command groups (from `cli/main.py`'s subparsers, not from prose)

`tile list` · `scan cores|dma|switch` ·
`reg read|write|read-mmio|write-mmio|lookup` · `mem read COL ROW ADDR NWORDS` (≤256) ·
`show cores|dmaevent|dmastatus` (`-i` interval, default 5 s) ·
`callstack show|host|tiles|layers|stream --work-dir Work/`.
Deprecated aliases still present: `callstack-legacy`, `advanced-callstack`.
Global: `--json` (always use it for machine parsing), `-t/--target`, `-d/--device`.

Tile→MMIO: `MMIO = 0x20000000000 + (col << 25) + (row << 20) + offset`
(so `0x20000332004` = col 0, row 3, offset `0x32004`) — that is what `read-mmio` takes.

**Documented but not real:** README lists `lock status|deadlock|contention|dependency`,
`debug analyze|comprehensive|correlate|report` and `routing parse|flows|kernels|…` as
[WIP]. There is **no subparser for any of them** in `cli/main.py` — they will fail on
argument parsing. Do not suggest them.

**Destructive:** `reg write` / `reg write-mmio` are immediate and irreversible.
`show *` never exits (aiegdb blocks those three by name), and array-wide `scan` holds the
JTAG link for the whole sweep — prefer a scoped read.

## 4. Relationship to the debug UI (and how to settle a decode dispute)

- `aiedbg/debugui/aiegdb.py` shells out to
  `["aiedbg", "-d", self.device] + ["--target", target] + args` for every raw
  passthrough (`_passthrough`, ~line 570). Special case: `callstack` is re-routed to
  `python -m aiedbg.callstack.unified_cli` directly, because aiedbg's top-level
  dispatcher rewrites `xsdb://` to `baremetal://` and you eat a ~120 s TCP timeout.
- `aiedbg/debugui/aiediag.py` keeps its **own**
  offset tables — `DMA_STATUS_OFFSETS` (~L48), `CORE_PC_OFFSET` (~L80),
  `CORE_STATUS_OFFSET` (~L88), `BD_BASE_STRIDE` (~L129), the `*_EVENT_IDS` maps — and
  does the decoding itself. It only uses aiedbg as a transport: `run_aiedbg_reg_read`
  (~L684) runs `aiedbg --json [--target T] [--device D] reg read COL ROW 0xADDR` and takes
  `value_hex`/`value` out of the JSON.

**So when aiediag's decode looks wrong, the tables are the suspect, not the wire.** The
resolution path, all offline:

1. Read the raw value out of the `[registers read]` appendix that `run_line` prints — that
   is aiedbg's own number, undecoded.
2. Ask aiedbg what that offset *is*: `aiedbg -d pal reg lookup <scope> <name>`,
   or grep the packaged tables (`data_dir('aie2ps')`, above) for the offset.
   Worked example: aiediag's `DMA_STATUS_OFFSETS["core"]["mm2s"] = 0x1DF10` matches
   `aie2ps_memory_module dma_mm2s_status_0 = 0x0001DF10`. Agreement confirmed.
3. For bit meanings, read `<aiedbg>/src/aiedbg/decode/dma_status.py`, `core_status.py`,
   `events.py` and compare against `aiediag.decode_dma_status` /
   `decode_core_status` / `decode_shim_event_status`.
4. Only then call it a bug — and say which side you believe and why.

Related trap, owned by dma-stall-triage: aiediag can decode a register **offset** as if it
were the **value**, fabricating `BD_UNAVAIL`/`BD_INVALID`. Step 1 is how you catch it.
