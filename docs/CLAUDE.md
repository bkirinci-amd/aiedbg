# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**aiedbg** is a Python-based debugging toolkit for AMD AIE (AI Engine) hardware on Versal ACAP platforms. It provides comprehensive debugging capabilities for AIE applications running on baremetal systems.

### Core Architecture
**aiedbg** uses a two-phase debugging approach:

1. **Deploy Phase**: Use `aiedbg-deploy` with JTAG/XSDB to load firmware and debug server onto target board
2. **Debug Phase**: Use `python3 -m aiedbg` with TCP connection to inspect live AIE hardware state

### Supported Hardware
- **VCK190** (AIE Gen1) - Original AIE architecture with 400 tiles
- **VEK280** (AIE Gen2) - Enhanced AIE architecture with improved performance
- **VEK385** (AIE Gen2) - High-end variant with expanded AIE array

### Key Capabilities
- **Real-time hardware inspection**: Read AIE core registers, memory, and status during execution
- **Systematic debugging**: Structured commands for analyzing tile states across the entire AIE array
- **AI agent integration**: JSON output format and timeout handling optimized for automated debugging
- **Network debugging**: TCP proxy support for remote debugging through farm infrastructure

## Key Architecture Components

### Core Debugging Flow
1. **Deploy Phase**: Use `aiedbg-deploy` with JTAG/XSDB to load firmware and debug server
2. **Debug Phase**: Use `python3 -m aiedbg` with TCP connection to inspect AIE state

### Main Python Package Structure
- **`aiedbg/__main__.py`** - Main CLI entry point for `python3 -m aiedbg` commands
- **`aiedbg/baremetal.py`** - TCP client implementing binary protocol v1.2 for board communication
- **`aiedbg/unified_deploy.py`** - Board deployment orchestration and JTAG automation
- **`aiedbg/tile_map.py`** - AIE device geometry and tile type mapping
- **`aiedbg/core_status.py`** - Core register decoding and status interpretation

### Support Infrastructure
- **`scripts/`** - Lab deployment automation (`lab_deploy_cli.py`, `deploy_customer_lab.py`)
- **`clients/`** - Debug client tools (`aie_debug_attach.py`, `resnet_binary_client.py`)
- **`proxy/`** - TCP proxy for farm host forwarding
- **`example/`** - On-board debug server firmware source

## Common Development Commands

### Environment Setup
```bash
# Install with enhanced features for board deployment
python3 -m pip install --user ".[attach]"

# Verify installation
aiedbg --help
aiedbg-deploy --help
```

### Testing Commands
```bash
# Run unit tests
python3 -m pytest tests/

# Run specific test file
python3 -m pytest tests/test_aiedbg_core_status.py

# Run with verbose output
python3 -m pytest -v tests/
```

### Board Deployment (VEK280 Focus)
```bash
# Complete deployment with BOOT.BIN and customer ELF
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25 \
  --keep-alive

# Attach debug server only (after board is already running)
aiedbg-deploy --board vek280-4
```

### Core Debugging Commands

#### Device Discovery
```bash
# List all available tiles and their types (compute, memory, shim)
python3 -m aiedbg --json tile list

# Scan all cores for status overview
python3 -m aiedbg --json scan cores
```

#### Register Analysis (Primary Diagnostic Tool)
```bash
# Core status register - shows enable/reset/exception states
python3 -m aiedbg --json reg read COL ROW 0x32004

# Enable event register - shows active events (0 = clean)
python3 -m aiedbg --json reg read COL ROW 0x340C0

# Example for tile at column 0, row 3:
python3 -m aiedbg --json reg read 0 3 0x32004
```

#### Memory Inspection
```bash
# Read tile memory (up to 256 words per command)
python3 -m aiedbg --json mem read COL ROW ADDRESS WORD_COUNT

# Example: Read 16 words from address 0 of tile (0,3)
python3 -m aiedbg --json mem read 0 3 0x0 16
```

#### Command Options
- **`--json`**: Output in JSON format (required for AI agents)
- **`--host IP`**: Direct connection to board IP (when not using proxy)
- **`--timeout SECONDS`**: Override default command timeout

## Development Patterns

### Binary Protocol Implementation
The codebase implements a binary protocol (v1.2) over TCP port 5555:
- **Opcode 0x01**: Device/tile geometry enumeration
- **Opcode 0x02**: Register/MMIO read operations
- **Opcode 0x03**: Register/MMIO write operations
- **Opcode 0x04**: Tile memory read (≤256 words per request)

### AI Agent Integration
The project includes specific support for AI-driven debugging:
- **Enhanced timeout handling**: `AIEDBG_NO_TIMEOUT=1` prevents timeouts during AI operations
- **Persistent proxy setup**: tmux-based TCP forwarding survives SSH disconnects
- **JSON output format**: All commands support `--json` for machine-readable output
- **Systematic debugging workflows**: See `aie-agent-setup.md` and `aiedbg-vek280.md`

### Board-Specific Configuration
Target boards use specific network configurations:
- **VEK280/VEK385**: Default IP `10.10.70.10` (AIE Gen2)
- **VCK190**: Variable IP assignment (AIE Gen1)
- **Farm hosts**: Usually `muscaria17`, `muscaria18`, `chanterelle19`

### Debug Server Firmware
On-board debug server built from:
- **`example/resnet_debug_adapter/`**: Main application with lwIP networking
- **`example/aie_lwip_debug_server/src/`**: Shared AIE integration handlers
- **Build output**: `resnet_debug_server_dual_apu.elf` loaded via XSDB

## Testing Strategy

### Unit Tests Structure
- **`test_aiedbg_baremetal_parse.py`**: Protocol parsing and binary framing
- **`test_aiedbg_core_status.py`**: Core register decoding logic
- **`test_aiedbg_tile_map.py`**: Device geometry mapping
- **`test_binary_protocol_layout.py`**: Wire protocol validation

### Integration Testing
- **Board deployment flows** via `setup_proxy.py` (ResNet flow pattern)
- **End-to-end debugging** using testkernel application
- **Connection validation** through proxy and direct TCP

## Key Register Addresses

### Core Diagnostics (Primary)
- **0x32004**: Core status register (0=Enable|1=Reset|3=Reset|8=Memory exception)
- **0x340C0**: Enable event register (0=clean, >0=active events)

### Success Baselines
**Healthy post-execution state:**
- All AIE cores: `core_status_reg: 2` (Reset=1, Enable=0)
- Enable events: `0x340C0 = 0` (no active events)
- UART output: "Test Passed"

**CRITICAL NOTE**: Both working and broken testkernel applications show identical core register patterns (`core_status_reg: 2`). The difference is in UART output and application completion behavior, not hardware register states. See `docs/testkernel-validation-patterns.md` for complete validation methodology.

**FOR AI AGENT TESTING**: Use `docs/testkernel-debugging-scenarios.md` for creating real debugging scenarios with different core states (enabled, stalled, error_halt) that demonstrate aiedbg's actual debugging value.

## Important Build Dependencies

### Python Requirements
- **Python 3.8+** with `pexpect>=4.8` for JTAG automation
- **Development tools**: `pytest>=7.0`, `black`, `mypy`, `flake8`

### External Dependencies
- **Vitis/XSDB**: Required for board deployment and JTAG operations
- **Systest infrastructure**: Lab board access and management
- **AIE baremetal repository**: Source for debug server firmware and test applications

### License Configuration
```bash
# Set before building firmware components
export LM_LICENSE_FILE=1757@xsjlicsrvip
```

## Troubleshooting Patterns

### Connection Issues
1. **Proxy validation**: `nc -vz $AIEDBG_PROXY_HOST 15555`
2. **Debug server recovery**: Use `--recover` flag with setup script
3. **Board redeployment**: Full JTAG reload if debug server becomes unresponsive
4. **Shell compatibility**: Use bash instead of tcsh for script execution on farm hosts

### Register Analysis
- **Compare against baseline**: Healthy cores show consistent `core_status_reg: 2`
- **Pattern recognition**: Sample multiple tiles to distinguish isolated vs systemic failures
- **Sequential investigation**: Start with core status, then expand to enable events and memory

### AI Agent Debugging
- **Always use `--json` flag** for machine-readable output
- **Environment variables**: Configure `AIEDBG_*` settings for board-specific operation
- **Systematic approach**: Follow established debugging skills in `aie-agent-setup.md`
- **Persistent connections**: Use TCP proxy to eliminate SSH overhead and connection timeouts