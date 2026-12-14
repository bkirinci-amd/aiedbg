# aiedbg command reference

Every command the package installs (`[project.scripts]` in `pyproject.toml`). Each
one except `aiedbg-mcp` prints its full option list with `--help`; this page is the
map plus the parts `--help` does not show.

## Getting the commands

| How | Command |
|-----|---------|
| Editable install (from an AIEHLC checkout) | `script/install_aiegdb.sh` (`--check` reports where `aiedbg` resolves) |
| Editable install (anywhere) | `pip install -e tool/aiegdb` |
| No install | put `tool/aiegdb/bin` on `PATH`; it has one wrapper per command |

| Command | What it does |
|---------|--------------|
| [`aiedbg-config`](#aiedbg-config) | Write `~/.aiedbg_env` (board host, JTAG target, Vitis) |
| [`aiedbg`](#aiedbg) | One-shot register, memory, survey and callstack reads |
| [`aieshow`](#aieshow) | Live terminal grid of core or DMA status |
| [`aiedbg-ui`](#aiedbg-ui) | Debug UI daemon (browser UI, live reads, board/sim runs, LLM tab) |
| [`aiedbg-view`](#aiedbg-view) | Render a provenance bundle into the static schedule view |
| [`aiegdb`](#aiegdb) | GDB-like scoped shell over `aiedbg` (partition, tile, channel) |
| [`aiedbg-mcp`](#aiedbg-mcp) | MCP server exposing `aiedbg` to an LLM client |
| [`aiedbg-deploy`](#aiedbg-deploy-and-aiedbg-setup) | Deploy BOOT.BIN + ELF (or the debug server) to a Systest board |
| [`aiedbg-setup`](#aiedbg-deploy-and-aiedbg-setup) | Deploy the proxy + debug server with hw_server configured |

## Which board: target resolution

The live commands need a target URL:

| Form | Backend |
|------|---------|
| `xsdb://HOST[:PORT]` | JTAG through the board's hw_server (default port 3121) |
| `baremetal://HOST[:PORT]` | TCP to the on-board debug server, or via `AIEDBG_PROXY_HOST`/`AIEDBG_PROXY_PORT` |
| `sim://<socket-path>` | A running simulator's `.sock.dbg` debug socket (`sim:///abs/path`) |
| `replay://<run_dir>[?app=<app_dir>]` | A captured board state, offline and read-only — see [Replay targets](#replay-targets-offline-captured-state) |

`aiedbg`, `aieshow` and `aiedbg-mcp` take `-t`/`--target` (or the MCP tool's
`target`), else `$AIEDBG_TARGET` (or the proxy variables); they never read
`~/.aiedbg_env`, so source it in the shell first.

`aiegdb` and `aiedbg-ui` **source** `~/.aiedbg_env` at startup, and the file wins over
the shell's `VEK385IP`/`AIEDBG_TARGET`, so editing it is how you switch boards. Their
precedence is `--target`, then that environment, then `AIEDBG_TARGET` parsed from the
file. The daemon reads it once: restart `aiedbg-ui` after an edit and check
`curl -s http://127.0.0.1:<port>/config` (`board_host`). `AIEDBG_NO_ENV_FILE=1` skips
sourcing (so the shell wins), but the target is still parsed from the file when
nothing else sets one.

## Replay targets (offline captured state)

`replay://<run_dir>[?app=<app_dir>&device=<dev>&startcol=<n>]` serves a board state
captured earlier, with no board attached. `<run_dir>` holds `regdump.json` (every named
register of the app's tiles) and `snapshot.json` (BD/DMA/lock/switch/mux blocks, core
status/PC, `startcol`); `app=` names the app's provenance bundle (`schedule_view.json`,
provenance maps, `build/kernel.linemap.json`). `device` defaults to `vek385`, `startcol`
to the snapshot's. Use absolute paths (`replay:///abs/run?app=/abs/app`).

A run captured with `runbug.py --full-dump` also has `mem/`: every captured tile's data
memory (`<col>_<row>_dm.bin`, 64 KB), program memory (`_pm.bin`, 16 KB at `0x20000`) and
memtile memory (`_mt.bin`, 512 KB), indexed by `mem/memdump.json`. The replay serves those
addresses too, so `mem read` and decoded reads of buffers/stack work offline; anything a
register was captured for still answers from the register. Capture by hand, any board:

```bash
python3 -m aiedbg.debugui.memdump capture -t xsdb://HOST:3121 --bundle aout/worklocal \
    --out run/mem --stop-app                # halt the host first; host PC + bt -> host_stop.json
python3 -m aiedbg.debugui.memdump capture -t xsdb://HOST:3121 --aie 5 --cols 0-3 --rows 7 --out d
```

Each region is one `mrd -b` (no 256-word cap, bytes straight to the file): measured on a
VEK280 (muscaria17) at ~117 KB/s against ~35 KB/s for 256-word `read_mem` calls, so a 4x4
GEMM's 33 app tiles (5.9 MB, memtiles included) take ~50 s. Two captures of one hung run,
and of two separate runs, were byte-identical; every kernel core's program memory equalled
the kernel ELF text. Dump registers *before* memories: reading never-written data memory
can latch ECC events. `--stop-app --host-elf build/host` names the halted host frames
(xsdb has no symbols for an ELF it did not download; `addr2line` resolves them).

```bash
T="replay:///path/runs/BUG-12?app=/path/art/BUG-12"
aiedbg -t "$T" scan cores                  # -d optional: the capture's device
aiedbg -t "$T" --json scan dma             # only the captured tiles are scanned
aiedbg -t "$T" reg read 0 3 0x1DF10
aiegdb --target "$T" --json-dir /path/art/BUG-12 -c "tile 0 3; dma mm2s0; status"
AIEDBG_TARGET="$T" AIEDBG_NO_ENV_FILE=1 aiedbg-mcp   # MCP tools default to it
```

Every reader resolves it — `aiedbg.api`/`aiedbg-mcp`, the `aiedbg` CLI, `aiediag`'s
register reads, `aiegdb`/`aiemcp` (patched like the simulator: decoded commands and
`reg read`/`mem read`/`scan`/`tile list` run in-process), the daemon's live-scan grid,
and `debug_ui_mcp` (`get_backend_status` reports `backend: replay`, `get_live_scan`
computes all four scan modes from the capture, `get_applog` reads the run's
`board.log`). Columns are absolute (`phys = partition col + startcol`), as on a board.

It is read-only: register writes, `callstack show/layers/stream` (JTAG unwinding),
`show` grids, and board management (`reserve_board`, `deploy_board`, `setup_debug`,
`discover_boards`, `release_board` while `$AIEDBG_TARGET` is a replay) are refused
with a "not available on a replay target" error. A register the capture did not
record is an error, not a zero: data/program memory (unless the run has `mem/`) and
tiles outside the app are not captured (`scan` skips such tiles; `mem read` of them fails).

`aiedbg.debugui.replay_session.open_session(run_dir, app_dir)` builds one session
for all three MCP layers (`api_kwargs`, `env`/`apply_env()`, a patched `gdb` and
`run(cmd)`, `install_aiemcp()`, `install_debug_ui_mcp()`, `servers()`,
`tool_functions()`). Set `AIEDBG_NO_ENV_FILE=1` (its `env` does) so `~/.aiedbg_env`
cannot retarget `aiegdb`/`aiemcp` at a live board.

## aiedbg-boarddump (dump a hung board)

When a board run script (`run_vek280.py`, `appvek385.py`, `apppaltest.py`) hangs, leave
it attached and, from another shell with Vitis sourced:

```bash
aiedbg-boarddump --board muscaria17 --out hang_dump          # whole live partition
aiedbg-boarddump --board gomphus8 --app aout/worklocal --out hang_dump   # app tiles only
aiedbg -t "replay://$PWD/hang_dump?device=vek280" scan cores # then debug offline
```

It needs the run's xsdb session alive: hw_server lives only as long as that session and
listens on the lab host's localhost, so the tool checks the port over ssh and opens its
own tunnel (`-t xsdb://host:port` skips both). Then it

1. finds the device from the host core (A72 = VEK280 / AIE-ML, A78 = VEK385 / AIE2PS),
2. **halts the host** (`--no-halt` to skip), so the hung host cannot time out in
   `wait_io` and tear the partition down mid-dump; `host_stop.json` holds its state and
   backtrace (names from `--host-elf`, or `<app>/build/host`),
3. picks the tiles: `--app` (the app's tiles), `--cols`, or by default every column whose
   shim `Column_Clock_Control` is enabled; a gated column reads back junk (all `0x2`), not
   an error, so it is skipped, and with no live column the tool stops instead of dumping
   junk (the partition was already torn down),
4. writes every named register (`regdump.json`), every tile memory (`mem/`: core data
   64 KB + program 16 KB, memtile 512 KB), `snapshot.json`, any `--ddr ADDR:SIZE` host
   range (`ddr/`), and `manifest.json` (columns, timings, the replay URL).

VEK280 registers come from `device/data/aieml/`, generated from aie-rt's
`xaiemlgbl_params.h` by `tools/gen_regdb_aiert.py`; the core PC/SP addresses were checked
on a board. Measured on a hung 4x4 GEMM (VEK280, muscaria17): 9 live columns, 99 tiles,
71,100 registers in 44 s and 15.3 MB of memory in 128 s, 3 minutes in all. `--no-mem`
makes it registers only; `--regions dm,pm` skips the memtiles.

## aiedbg-config

```bash
aiedbg-config --host <board>     # write ~/.aiedbg_env with the host filled in
aiedbg-config --print            # template to stdout
aiedbg-config --force            # overwrite an existing file
```

`--path` writes elsewhere; `--no-detect` leaves the username as a placeholder too.

## aiedbg

```
aiedbg [--json] [-t TARGET] -d DEVICE[-BOARD] <group> <action> [args] [--host H --port P]
```

`-d` is required for every command (`pal`, `vck190`, `vek280`, `vek385`, or a board
name such as `vek385-2`). `--host`/`--port` go **after** the subcommand.
`--json` prints one JSON object per invocation.

| Group | Actions |
|-------|---------|
| `tile` | `list`: device geometry and tile types |
| `scan` | `cores`, `dma`, `switch`: array-wide survey |
| `reg` | `read C R OFF\|NAME`, `write C R OFF VAL`, `read-mmio ADDR`, `write-mmio ADDR VAL`, `lookup SCOPE PATTERN` (offline name search) |
| `mem` | `read C R ADDR NWORDS` (1-256 words) |
| `show` | `cores`, `dmaevent`, `dmastatus` (same as `aieshow`) |
| `callstack` | `show C R`, `host`, `tiles`, `layers C R`, `stream C R`; all need `--work-dir <aiecompiler Work/>` |

```bash
aiedbg -d vek385 -t xsdb://portobello13:3121 scan cores
aiedbg -d vek385 reg read 1 3 corestatus           # named register, decoded
aiedbg -d vek385 reg lookup mem dma                # no board needed
aiedbg -d vek385 mem read 1 3 0x0 16
```

`write` and `write-mmio` change hardware state. Full specification:
[cli/reference.md](cli/reference.md).

## aieshow

```bash
aieshow -d vek385 -t xsdb://<board>:3121 [cores|dmaevent|dmastatus] [-i SECONDS]
```

ANSI grid refreshed every `-i` seconds (default 5).

## aiedbg-ui

```
aiedbg-ui [workdir] [--app PATH[=LABEL]] [--app-root DIR] [--sim-only]
          [--elf ELF] [--host ADDR] [--port N] [--open] ...
```

| Option | Effect |
|--------|--------|
| `workdir` | Provenance bundle (`aout/worklocal`) or an app dir containing `Work/`; default: the cwd if it is an app, else the newest `aout/` build |
| `--app PATH[=LABEL]` | Open one app; repeatable. Builds `worklocal/` from `Work/` when needed |
| `--app-root DIR` | Every app under `DIR`, switchable in the UI; repeatable |
| `--sim-only` | No board: hide board controls, refuse connect/attach/board run |
| `--elf ELF` | ELF that **Run** deploys (default `<workdir>/build/host` or `aout/main.elf`) |
| `--host ADDR` | Bind address; default `0.0.0.0` (all interfaces). Use `127.0.0.1` for local only |
| `--port N` | Exact port; omitted, the first free port from 8091 |
| `--open` | Open a browser at the URL |
| `--aie-version`, `--startcol` | Override what the provenance JSON says |
| `--device`, `--target` | `aiedbg` device and target for live reads |
| `--apppaltest`, `--applog` | Runner script and run log (default: bundled runner, `applog.$USER`) |
| `--no-llm` | Disable the LLM tab |
| `--password P` / `--no-password` | LLM-tab password (`SCHEDULE_DEBUG_PASSWORD`), or skip the prompt |
| `--claude-bin`, `--claude-model`, `--claude-cwd` | The `claude` CLI behind the LLM tab (`SCHEDULE_DEBUG_CLAUDE_MODEL`) |
| `--no-mcp-probe`, `--skip-aiedbg-check` | Skip startup checks |

```bash
aiedbg-ui aout/worklocal --open --no-password                    # one AIEHLC build
aiedbg-ui --app aout/worklocal --sim-only --open --no-password   # simulator build
aiedbg-ui --app-root ../aiebaremetal/example --device vek385 --open --no-password
```

## aiedbg-view

```bash
aiedbg-view [workdir] [--json-only]
```

Reads `dfscheduleprovenancemap.json` and the other provenance JSONs in `workdir`
(default `aout/worklocal`) and writes `schedule_view.json`, `host_schedule.html` and
`debugcache/code/`. `--json-only` skips the HTML. `aiehlc.sh` runs it after every
build; run it by hand after changing the renderer, then reload the page.

## aiegdb

```
aiegdb [--target T] [--device D] [--startcol N] [--aie-version V]
       [--json-dir DIR] [--work-dir WORK] [--dry-run]
       [-c "cmd; cmd"] [--script FILE] [--server]
```

Interactive by default; `-c` runs `;`-separated commands and exits, `--script`
runs a file, `--dry-run` prints the `aiedbg` commands instead of running them, and
`--server` is the framed REPL the debug UI's **aiegdb** tab uses. `--json-dir`
(auto-detected) supplies provenance, so tile and channel commands know the schedule.

Commands are scoped: `partition > tile(C,R) > channel`. `tile C R` or
`channel s2mm0` descends, `up`/`..` goes back, `top` returns to the partition,
`where` prints the scope, `?` lists the current scope's commands, and `help` lists
everything. Every `aiedbg` command also works in every scope, with column and row
filled in from the scope.

| Scope | Commands |
|-------|----------|
| partition | `reg ...`, `mem ...`, `scan dma\|cores\|switch`, `tile list`, `show ...` |
| tile | `status`, `pc` (source line via the line map), `event`, `core event`, `channels`, `dma <ch>`, `show switch`, `scan switch`, `log` (kernel klog) |
| channel | `dma status`, `bd` (provenance BD chain + live lengths), `event`, `dma counter`, `dma counter setup [finished\|started]` (writes hardware) |

```bash
aiegdb --json-dir aout/worklocal -c "tile 1 3; status; channel s2mm0; bd"
```

## aiedbg-mcp

`aiedbg-mcp` takes no options: it is a stdio MCP server for an LLM client (Claude
Code, Cursor). Configuration and its 22 tools: [mcp.md](mcp.md).

## aiedbg-deploy and aiedbg-setup

```bash
aiedbg-deploy --board vek385-2 --boot-bin BOOT.BIN --customer-elf app.elf \
              --com0-seconds 30 --keep-alive
aiedbg-setup  --board vek385-2          # proxy + debug server, hw_server configured
```

Both accept `--host <ssh host running systest-client>` instead of `--board`.
`--keep-alive` holds the reservation until Enter. Manual alternative:
[deploy/manual-steps.md](deploy/manual-steps.md).
