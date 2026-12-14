---
name: debug-ui-framework
description: AIEHLC schedule debug UI — schedule_debug_server daemon, schedule_view browser UI, aiegdb/aiemcp live debug, session provenance, sim/hw capability detection, control-plan device-map overlay, and UI feature map. Read when working on debug UI, live board or simulator debug, the embedded LLM tab, or changes to schedule_view.py, assets/schedule_view.{html,js} or schedule_debug_server.py.
---

# Debug UI Framework

> **One package, two homes.** The debug UI is the package `aiedbg.debugui`
> (`src/aiedbg/debugui/`) of the aiedbg tree. AIEHLC carries that tree in-repo
> at `tool/aiegdb/`, so every path below is relative to the aiedbg root
> (`tool/aiegdb/` inside AIEHLC). Producers (AIEHLC, aiebaremetal) invoke it
> with the producer repo as `$AIEDBG_PRODUCER_ROOT`. The `*.py` filenames below
> are the `aiedbg.debugui.*` modules.

## Entry points

| Resource | Role |
|----------|------|
| `src/aiedbg/debugui/README.md` | User guide, CLI, endpoints |
| `docs/debug-ui/README.md` | Usage from a checkout |
| `docs/debug-ui/bundle-contract.md` | Producer artifact/schema contract |
| [reference.md](reference.md) | Implementation notes |
| `src/aiedbg/skills/embedded/` | The embedded-assistant skill tier (10 skills) |

## Quick launch

```bash
# Inside AIEHLC: either install once (editable, follows this checkout) ...
script/install_aiegdb.sh                             # --check: where does `aiedbg` resolve?
# ... or run uninstalled via the in-tree wrappers
export PATH="$PWD/tool/aiegdb/bin:$PATH"
aiedbg-ui aout/worklocal --open                      # TilingLinalg bundle (sim or hw)
aiedbg-ui --app aout/worklocal --sim-only --open     # single-app sim-only
aiedbg-ui --app-root .                               # bare multi-app daemon

# Standalone aiedbg checkout, from the producer repo root
AIEDBG_PRODUCER_ROOT="$(pwd)" PYTHONPATH=/path/to/aiedbg/src \
  python3 -m aiedbg.debugui.schedule_debug_server aout/worklocal --open
```

Build with live UI (AIEHLC): `aiehlc.sh --prettydebug` (sim: build-only; launch via **Run** or `runsim.sh`).

## Core components

| File | Purpose |
|------|---------|
| `schedule_view.py` | Static render; page = `assets/schedule_view.html` (shell + CSS) with `assets/schedule_view.js` spliced in at `@@JS@@` |
| `schedule_debug_server.py` | `http.server` daemon: run orchestration, `/grid`, `/ctrlplan/*`, LLM tab, MCP bridge |
| `aiegdb.py` | Scoped CLI over `aiedbg`; `COMMAND_SPEC` is the grammar source |
| `aiemcp.py` | MCP server wrapping in-process `AieGdb` |
| `aiediag.py` | Flow-aware DMA diagnosis via provenance JSONs |
| `xaiehost2provenance.py` | Static provenance for raw-XAie `host.cc` (no tiling bundle), incl. control-packet sends |
| `controlpan_pmap.py` | Parses applog `CONTROLPAN-PMAP` lines into device-map ports/edges and per-tile switch views |
| `debug_ui_mcp.py` | MCP server for UI state / panes / source manifest |

## Session states (read before quoting hardware)

Four states from `session_state()` / `backend_status.json`:

| State | Meaning |
|-------|---------|
| `none` | No Connect yet — do not treat board reads as current |
| `connected` | `/ping` passed |
| `attached` | Adopted an external run — prior board history unknown |
| `ran` | Started from this UI — only here may applog + live state be current |

Embedded LLM: read plugin skill `session-provenance` before any register or log claim.

## Related skills

Skills in the aiedbg tree (both tiers under `src/aiedbg/skills/`, see its README):

| Task | Skill | Tier |
|------|-------|------|
| Live DMA stall triage | `dma-stall-triage` | embedded |
| What may I claim about board state | `session-provenance` | embedded |
| VEK280 / VEK385 hardware debug walkthrough | `aiedbg-vek280`, `aiedbg-vek385` | shared |

**Provided by AIEHLC's own `.cursor/skills/`.** In a standalone aiedbg checkout
these are absent — do not go looking for them in that tree.

| Task | Skill (AIEHLC) |
|------|----------------|
| LLM context loss on retarget | `debugui-llm-reset` |
| Profile timeline misses part of the app | `profile-full-app-span` |
| Simulator segfault at PS.so load | `aiesimloaddebug` |
| Live sim register socket | `aiesim-debug-socket` |
| VEK385 board runs / Rev B boot | `vek385-board-benchmark`, `vek385-revb-boot` |

## Feature reference

Detailed per-feature notes (daemon endpoints, UI behaviour, pitfalls) live in
[reference.md](reference.md). Read that file when editing a specific subsystem
rather than searching CLAUDE.md.

Sections: tools (aiediag, xaiehost2provenance, aiegdb, aiemcp), daemon (session,
app detection, run-state, sim-only, source grounding), browser UI (panes, device
map, control-plan overlay, LLM tab, source viewer, scan controls).
