# aiedbg

Python tooling for AMD AIE hardware debugging on Versal platforms. Uses a TCP debug server on the board and the `aiedbg` CLI for inspecting tiles, cores, and registers.

This standalone repository tracks the debugger package developed in AIEHLC's
`tool/aiegdb/` directory. The repository is
[bkirinci-amd/aiedbg](https://github.com/bkirinci-amd/aiedbg).

## Install

From this repository root:

```bash
python3 -m pip install -e .
```

Or with no install, put the per-command wrappers on `PATH` (runtime dependencies
must already be installed):

```bash
export PATH="$PWD/bin:$PATH"
```

One package covers everything — CLI, deploy, debug UI, and MCP servers. To open
the debug UI on a real AIEHLC or aiebaremetal app, follow
[docs/tutorial.md](docs/tutorial.md).

## Repository layout
```
bin/                 uninstalled wrappers, one per [project.scripts] command
src/aiedbg/          the installable package
  device/            geometry, tile map, named registers + the register JSON
  transport/         the two backends: baremetal TCP, XSDB/JTAG
  decode/            register/event interpretation (no I/O)
  api.py             stable programmatic surface
  cli/               the aiedbg and aieshow commands
  deploy/            board deploy, farm/systest orchestration, TCP proxy
  callstack/         GDB-style callstack reconstruction
  mcp/               MCP server over the CLI surface
  debugui/           schedule debug UI: daemon, browser app, live diagnostics
  skills/            agent skills, in a shared and an embedded tier
docs/                see docs/README.md for the index
firmware/            board-side C for the debug server, plus a prebuilt ELF
tests/               one tree, mirroring the package
tools/               dev/lab scripts; not packaged
```

## Commands
```bash
aiedbg-deploy --help               # Board deployment: BOOT.BIN + customer ELF
aiedbg-setup --help                # Debug setup: proxy + debug server + network verification
aiedbg --help                      # Complete reference: all commands, advanced features, and examples
aiedbg-ui --help                   # Schedule debug UI daemon (browser)
```

**The main `aiedbg --help` includes comprehensive documentation for:**
- **Core Commands**: tile list, scan cores/dma/switch, register/memory access
- **Show Visualization**: Real-time live status grids with color-coded indicators
- **Callstack Analysis**: Enhanced GDB-style debugging with L4→L1 hierarchical analysis
- **Lock Analysis**: Deadlock detection, contention analysis, and synchronization debugging [WIP]
- **Routing Analysis**: JSON metadata parsing and data flow mapping with compile-time provenance [WIP]
- **Debug Orchestrator**: Cross-domain correlation combining all analysis capabilities [WIP]

## Building Debug Components
To build debug server ELF files or example custom applications, see [docs/deploy/build-from-source.md](docs/deploy/build-from-source.md).

**Note**: Skip section 1 — a prebuilt debugger ELF is already in `firmware/prebuilt/`, and `aiedbg-deploy` picks it up by default.

## Deploy Application (skip if application already on board)

```bash
# VEK280, reccomend using vek280-4 with aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```
**Keep-alive: on (script will wait for Ctrl+C in terminal before exiting systest)**

## Debug Setup

### Method 1: TCP Debug Server (for vek280)
```bash
# Debug server and proxy setup
aiedbg-setup --board vek280-4  # By board name, reccomend using vek280-4 with aiedebug
# Keep terminal open

# To use commands manually, open a new terminal and:
aiedbg -d vek280 scan cores                   # Core status survey
aiedbg -d vek280 scan dma                     # DMA status survey
aiedbg -d vek280 scan switch                  # Stream-switch config on every tile
aiedbg -d vek280 tile list                    # Device geometry
aiedbg -d vek280 reg read 0 3 0x32004         # Read register
aiedbg -d vek280 show cores                   # Live core status grid (5s refresh)
aiedbg -d vek280 show dmaevent                # Live DMA event status grid (5s refresh)
aiedbg -d vek280 show dmastatus               # Live DMA status grid (5s refresh)

# Callstack commands, Must have compilation artifacts in aiedbg/Work/ directory
aiedbg -d vek280 callstack show 4 1 --work-dir Work/               # Enhanced GDB-style callstack for AIE tile (4,1)
aiedbg -d vek280 callstack host --work-dir Work/                   # Host ARM CPU callstack and process debugging
aiedbg -d vek280 callstack tiles --work-dir Work/                  # List available tiles with debug artifacts

# WIP Commands (Work In Progress)
aiedbg -d vek280 lock status                                       # Show current state of all locks across AIE array [WIP]
aiedbg -d vek280 lock deadlock                                     # Detect circular dependencies and deadlocks [WIP]
aiedbg -d vek280 lock contention                                   # Analyze lock contention patterns and performance impact [WIP]
aiedbg -d vek280 lock dependency                                   # Show lock dependency graph visualization data [WIP]

aiedbg -d vek280 debug analyze                                     # Live hardware comprehensive analysis [WIP]
aiedbg -d vek280 debug comprehensive metadata.json                 # Run all analyses with correlation using compilation metadata [WIP]
aiedbg -d vek280 debug correlate                                   # Cross-domain issue correlation analysis [WIP]
aiedbg -d vek280 debug report results.json                         # Generate human-readable debug report [WIP]

aiedbg routing parse metadata.json                                 # Parse compilation metadata (offline) [WIP]
aiedbg routing flows metadata.json                                 # Show data flow paths (offline) [WIP]
aiedbg routing kernels metadata.json                               # Show kernel placement mapping (offline) [WIP]
aiedbg routing provenance metadata.json 4 1                        # Show provenance for tile (4,1) (offline) [WIP]
aiedbg routing efficiency metadata.json                            # Analyze routing efficiency (offline) [WIP]
```

### Method 2: XSDB/JTAG (use for VEK385, or if Method 1 aiedbg has deployment timeout issues)
Direct JTAG access via hw_server. No debug server ELF needed.

If setting up board manually, Instead of conn, hw_server must be set up like:
```bash
#console 1 xsdb
exec hw_server -stcp:0.0.0.0:3121
# console 2 xsdb
connect -url TCP:<remote ip>:3121
# Done automatically with aiedbg-deploy
```

### Setup local environment in new terminal
```bash
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_TARGET=xsdb://muscaria18:3121
 # export AIEDBG_TARGET=xsdb://10.23.224.213:3121 ??
```

#### CLI
```bash
# Basic operations (works with both TCP and XSDB)
aiedbg -d vek385 tile list                    # Device geometry (38x7)
aiedbg -d vek385 scan cores                   # Core status survey
aiedbg -d vek385 scan dma                     # DMA status survey
aiedbg -d vek385 scan switch                  # Stream-switch config on every tile
aiedbg -d vek385 reg read 0 3 0x38004         # Register read by tile coordinates

# vek385/Pal Named register support (2000+ registers with event decoding)
aiedbg -d vek385 reg read 0 3 eventstatus0    # Core event status with bit decoding
aiedbg -d vek385 reg read 0 3 coremem         # Core memory status with events
aiedbg -d vek385 reg read 0 3 corecontrol     # Core control register

# Real-time visualization (works with both TCP and XSDB)
aiedbg -d vek385 show cores              # Live core status grid (5s refresh)
aiedbg -d vek385 show dmaevent           # Live DMA event grid (5s refresh)
aiedbg -d vek385 show dmastatus          # Live DMA status grid (5s refresh)
aiedbg -d vek385 show cores -i 10        # Custom refresh interval (10 seconds)

# MMIO and memory access
aiedbg -d vek385 reg read-mmio 0x20000338004  # Register read by full MMIO address
aiedbg -d vek385 mem read 25 5 0x0 16         # Memory read (up to 256 words)

# Callstack debugging (works with both backends)
aiedbg -d vek385 callstack tiles --work-dir Work/              # List available debug tiles
aiedbg -d vek385 callstack show 4 1 --work-dir Work/           # GDB-style callstack for tile (4,1)
aiedbg -d vek385 callstack host --work-dir Work/               # ARM CPU host debugging
```

### Method 3: Simulator (`sim://`)

```bash
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 tile list        # Device geometry
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 scan cores       # Core status survey
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 scan dma         # DMA status survey
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 scan switch      # Stream-switch config
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 reg read 0 3 corestatus     # Named/numeric register read
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 reg read-mmio 0x20000338004 # Full MMIO address read
aiedbg -t sim://<example>/dbg/sim.sock.dbg -d vek385 mem read 25 5 0x0 16        # Tile memory read
```

## XSDB Compatibility Notes

**Fast with XSDB (1-10 seconds):**
- Core commands: tile list, scan cores/dma/switch, reg read/write, mem read
- Live monitoring: show cores/dmaevent/dmastatus
- Callstack debugging: callstack show/tiles/host

**Slow with XSDB (2-5 minutes):**
- Lock analysis: lock status/deadlock/contention (reads 4,864 registers)

**Requires stable connection:**
- Advanced analysis: debug analyze

**Offline (no hardware connection):**
- Routing analysis: routing parse/flows/kernels/provenance/efficiency

## Getting Started with Advanced Features

All functionality is documented in the main help - run `aiedbg --help` to see:

```bash
aiedbg --help                      # Complete command reference with all advanced features
```

## Schedule debug UI

A browser UI over the same stack: schedule view, live DMA/core/event overlays, an
aiegdb console, and an embedded assistant. See
[src/aiedbg/debugui/README.md](src/aiedbg/debugui/README.md) for the user guide
and [docs/debug-ui/](docs/debug-ui/) for running it from a checkout.

## Further reading

[docs/README.md](docs/README.md) indexes the longer-form documentation:
architecture, the CLI specification, the board binary protocol, deployment, and
the MCP server. Agent skills live in
[src/aiedbg/skills/](src/aiedbg/skills/README.md).

## Three ways to run everything

Every entry point works installed or straight out of the checkout (paths below
are from this repository root):

```bash
# 1. Installed (python3 -m pip install -e .) — console scripts, or the -m module form
aiedbg scan cores
aiedbg-ui --app-root ../aiebaremetal/example --open
python3 -m aiedbg.debugui.schedule_debug_server --app-root ... --open

# 2. bin/ wrappers — same command names, no install
export PATH="$PWD/bin:$PATH"
aiedbg-ui --app-root ../aiebaremetal/example --open

# 3. A plain script path, no PYTHONPATH needed
python3 src/aiedbg/cli/main.py scan cores
python3 src/aiedbg/debugui/schedule_debug_server.py \
    --app-root ../aiebaremetal/example --open
```

`bin/aiedbg-entry` reads `[project.scripts]` from `pyproject.toml`, so the wrappers
always match the installed commands (`tests/test_bin_wrappers.py`). Script mode
works because each entry point imports the `_bootstrap` shim beside it, which walks
up to find the package root and puts it on `sys.path` ahead of anything installed.
`tests/test_script_mode.py` exercises both forms for every entry point.

## Development

```bash
python3 -m pip install --user -e ".[dev]"   # adds pytest/black/mypy/flake8
python3 -m pytest                           # tests import from src/ without installing
PYTHONPATH=src python3 tools/check_skills.py
```
