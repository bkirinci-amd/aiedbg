# AIE schedule debug UI (`aiedbg.debugui`)

The schedule debug UI, live diagnostics, embedded-LLM tab, cross-reference tools,
timelines, and producer adapters. It is a **consumer** of build artifacts; see
[bundle-contract.md](bundle-contract.md) for the exact file/schema contract with the
two producers (AIEHLC and aiebaremetal). In the AIEHLC repo this package lives at
`tool/aiegdb/`.

## Layout

```
bin/                            uninstalled wrappers, one per [project.scripts] command
src/aiedbg/debugui/
├── schedule_view.py            static render → schedule_view.json + host_schedule.html
├── assets/                     schedule_view.html (shell + CSS) + schedule_view.js (browser app)
├── schedule_debug_server.py    browser daemon: run orchestration, /grid, /ctrlplan, LLM tab, MCP bridge
├── aiediag.py / aiegdb.py      DMA/register diagnostics + scoped CLI over aiedbg
├── aiemcp.py / debug_ui_mcp.py MCP servers (scoped live + static UI state)
├── controlpan_pmap.py          CONTROLPAN-PMAP applog lines → control-plan ports/edges/tile switch view
├── switch_scan.py / switch_reconstruct.py / streamswitch_crossref.py / flow_crossref.py
├── timeline.py / host_aie_timeline.py / timeline_gui.py / core_trace_decode.py
├── work2provenance.py          aiebaremetal Work/ → bundle adapter
├── xaiehost2provenance.py      AIEHLC raw-XAie host.cc → bundle adapter
├── live_scan_summary.py        LLM scan summaries
├── adapters/                   producer contract (root resolution, artifact markers)
└── runners/                    board runners + ssh helper (apppaltest, appvek385, runhw_vek385, ssh_pexpect, boot_bin)

src/aiedbg/skills/              two skill tiers; the embedded assistant loads both
├── shared/                     symlinked as .cursor/skills and .claude/skills (AIEHLC links each skill)
└── embedded/                   plugin dbg-llm-skills (10 skills)

tests/debugui/                  pytest + node-backed cross-ref tests + fixtures
```

## Running it

Three equivalent ways; paths are from the AIEHLC repo root.

**Installed.** `script/install_aiegdb.sh` makes an editable install of
`tool/aiegdb` (`--user`, or into the active venv), so the entry points are on
`PATH` and always run this checkout's sources; `--check` reports where `aiedbg`
resolves.

| Script | Module |
|--------|--------|
| `aiedbg-ui` | `aiedbg.debugui.schedule_debug_server:main` |
| `aiedbg-view` | `aiedbg.debugui.schedule_view:main` |
| `aiegdb` | `aiedbg.debugui.aiegdb:main` |

**`bin/` wrappers.** `export PATH="$PWD/tool/aiegdb/bin:$PATH"` gives the same
command names with no install.

**Plain script path.** Each entry point imports the `_bootstrap` shim beside it,
so it runs with no `PYTHONPATH`:

```bash
python3 tool/aiegdb/src/aiedbg/debugui/schedule_debug_server.py aout/worklocal --open
```

Run bare inside an app to open it, or name any app path from anywhere:

```bash
cd aout/worklocal && aiedbg-ui --open --no-password
aiedbg-ui aout/worklocal --open --no-password
```

aiebaremetal has no launcher of its own. Point the daemon straight at an app; it
converts `Work/` and detects the sim and VEK385 devices from build artifacts:

```bash
aiedbg-ui --app /path/to/aiebaremetal/example/testkernel --device vek385 --open --no-password
aiedbg-ui --app-root /path/to/aiebaremetal/example --device vek385 --open --no-password
```

## The AIEHLC hook

`script/aiehlc.sh` runs every debug-UI step (provenance for raw-XAie apps,
`aiedbg-view`, `aiedbg-ui` for `--prettydebug`) through `aiegdb_run`, which
prepends `tool/aiegdb/bin` to `PATH` and exports `AIEDBG_PRODUCER_ROOT`. It never
searches for another checkout or relies on the installed package, so a build
always uses the UI from its own tree.

## Producer root contract

The daemon serves one producer repo's output, resolved in three steps:

1. `$AIEDBG_PRODUCER_ROOT`, then `$AIEHLC_ROOT`/`$AIEHLC_DIR`, via
   `aiedbg.debugui.adapters.producer_root()`.
2. The named app or workdir, by walking up for `script/runsim.sh` or
   `script/runsim_ipc.sh`. This is what lets `aiedbg-ui /path/to/app` work from
   any directory.
3. The current working directory, for a bare invocation that names no app.

Per-app artifacts (aiebaremetal `runsim_ipc.sh`, `runhw_vek385.py`) are found by
walking up from each app path, so multi-app roots work regardless of daemon
location.

## Tests

```bash
cd tool/aiegdb
AIE_XREF_WORKDIR=<some worklocal> python3 -m pytest tests/debugui/
```

Several cross-reference tests require `node`; the trace-decode Cython test needs a
baremetal `xtime_l.h` and is skipped on a host toolchain. The decoder cross-check
reads the AIEHLC runtime (`src/mlir/runtime/aie_runtime.c`) from the enclosing
repo.

## Upstream sync

`tool/aiegdb/` tracks [SSW-SIP/aiedbg](https://gitenterprise.xilinx.com/SSW-SIP/aiedbg),
last synced at `bdcb055` (2026-09-03). To take newer upstream commits, 3-way merge
each changed file with the last-synced commit as base:

```bash
U=/path/to/aiedbg; OLD=bdcb055; NEW=origin/main
for f in $(git -C $U diff --name-only $OLD $NEW); do
  git -C $U show $OLD:$f > /tmp/base; git -C $U show $NEW:$f > /tmp/theirs
  git merge-file -L aiehlc -L $OLD -L $NEW tool/aiegdb/$f /tmp/base /tmp/theirs
done
cd tool/aiegdb && python3 -m pytest
```

Added and deleted upstream files need a manual `cp` / `git rm`. Then update the
commit above. Skill `aiegdb-upstream-merge` lists the traps.
