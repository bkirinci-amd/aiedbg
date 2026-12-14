# Debug UI bundle contract

The AIE debug UI (`aiedbg.debugui`) is a **consumer** of build artifacts produced
by two producers: AIEHLC (which also carries this package at `tool/aiegdb/`) and
aiebaremetal. This document pins the file names, schemas, and
markers the UI depends on so producers and the UI can evolve independently.

Nothing here may be renamed without a coordinated change on both sides —
including the historical typo `dmaphopprovenacemap.json`.

## Producer root

The daemon resolves the producer root from
`AIEDBG_PRODUCER_ROOT` (via `aiedbg.debugui.adapters.producer_root()`), else by
walking up from the named app or workdir for `script/runsim.sh` or
`script/runsim_ipc.sh`, else from the cwd. A producer that launches the daemon
itself should export `AIEDBG_PRODUCER_ROOT` to pin the choice.

The root is used only for producer-root-relative artifacts (e.g. AIEHLC
`script/runsim.sh` and `aout/`). Per-app artifacts are found by walking up from
each app path, so multi-app roots such as `--app-root ../aiebaremetal/example`
work regardless of where the daemon runs.

## The `worklocal` bundle

Both producers converge on a `worklocal/` bundle. Producer inputs:

| File | Producer(s) | Notes |
|------|-------------|-------|
| `dfscheduleprovenancemap.json` | tilinglinalg pass · `xaiehost2provenance.py` · `work2provenance.py` | per-tile DMA/BD, `flow_summary`, `host_entry_fn` (required) |
| `dmaphopprovenacemap.json` | same | end-to-end `comm_paths`; **name keeps the typo** |
| `routingprovenancemap.json` | tilinglinalg pass · `work2provenance.py` | stream-switch groups + `routing_connections`; absent for raw-XAie |
| `routingresourcemap.json` | tilinglinalg pass | tiling only; consumed by AIEHLC's build step, not the UI |
| `host.cc` / `kernel.cc` / `routing.cc` | compiler / `work2provenance.py` | generated sources; `host.cc` comment anchors drive line attribution |
| `app_source.txt` | `aiehlc.sh` | original `--runtime-source-file` path |
| `sim_config.sh` | `aiehlc.sh --platform sim` | in the bundle or its parent |

UI-generated outputs written into the bundle:

| File | Producer |
|------|----------|
| `schedule_view.json` | `schedule_view.py` |
| `host_schedule.html` | `schedule_view.py` |
| `debugcache/code/tile_c*_r*.cc` | `schedule_view.py` |
| `backend_status.json` | `schedule_debug_server.py` (session/live state) |
| `routingprovenancemap.dynamic.json` | daemon after a Switch scan |

## AIEHLC flow

- `aiehlc.sh` runs the static render (`aiedbg-view`), raw-XAie provenance
  (`xaiehost2provenance.py`) and `--prettydebug` (`aiedbg-ui`) through
  `tool/aiegdb/bin`, with `AIEDBG_PRODUCER_ROOT` exported.
- Simulator is detected (not declared): `script/runsim.sh` under the producer
  root plus `sim_config.sh` beside the build. See `adapters/aiehlc.py`.
- Live simulator reads: while the aiesim runs, `aiehlc_dbg_server` (linked into
  `aiehlc_ps.so`) binds `dbg/aiehlc_ps_<pid>.sock.dbg` next to `sim_config.sh`
  and writes `dbg/dbg_info.json` (`base_address`, `column_shift`, `row_shift`,
  `aie_gen`, `writes_enabled`). The daemon polls that dir, uses the same
  READ32/NPI_READ32 wire protocol as the AEG IPC socket, and derives register
  addresses from `dbg_info.json` (aiehlc has no `aie_control_config.json`).
  Writes are refused unless the sim ran with `AIEHLC_DBG_ALLOW_WRITE=1`.
- `routingresourcemap.json -> aie_resource_map.h` is an AIEHLC build step
  (`script/resource_json_to_header.py`), not UI code.

## aiebaremetal flow

- `work2provenance.py` converts an aiecompiler `Work/` tree into the bundle above.
- IPC simulator preconditions (both required): `ipc/build_sim.env` and
  `Work/ps/c_rts/systemC`; launcher `script/runsim_ipc.sh` found up-tree.
- Hardware run needs `build/vek385.BIN`; runner `src/tool/test/runhw_vek385.py`.
- See `adapters/aiebaremetal.py`.

## Runtime contract (not a bundle file)

- `[TIMESYNC]` lines emitted by the AIEHLC runtime (`aie_runtime.c`) are parsed
  from the applog by the timeline tools. The contract is the log format, not a
  Python import.
- `CONTROLPAN-PMAP col= row= port= idx= dir=fwd|ret ms=master|slave id= [sw= slot=
  arb= msel= mask=]` lines, emitted by the AIEHLC control-packet runtime when
  `__Runtime_ctrl_pmap_enable(1)` (or `AIE_CTRL_PMAP=1` where `getenv` works) is on,
  are parsed by `controlpan_pmap.py` for `/ctrlplan/load` and `/ctrlplan/tile`.
  Missing optional fields default to `sw=circuit`, `-1`.
