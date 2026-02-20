# aiedbg

A GDB-like interactive debug tool for AMD AIE (AI Engine) hardware.

Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults -- with a unified command interface that works against both real hardware (via xsdb) and simulation (via QEMU).

**Pure software, for humans and AI agents alike.** aiedbg is a deterministic software tool with no AI or agent features internally. It reads registers, decodes hardware state, and produces structured output. Human engineers use it interactively (like GDB). AI agents (Cursor, Claude Code, Copilot) use it via MCP server, JSON mode, or Python API for automated debugging. Same core tool, different interfaces.

## Features

- **Tile-based navigation** -- `tile 0,3` to switch context, then inspect core, locks, DMA, stream switch
- **Lock debugging** -- scan all tiles for stuck locks, inspect individual lock values
- **DMA inspection** -- view channel status, BD chains, transfer progress, stall reasons
- **Stream switch analysis** -- decode circuit-switched and packet-switched routes per tile
- **Call stack** -- `bt` to get a full backtrace with ELF symbol and DWARF source line resolution
- **Dual backend** -- same commands work against xsdb (real HW) or QEMU (simulated)
- **Global scans** -- `scan locks`, `scan dma`, `scan cores` across the entire AIE array

## AI/Agent Integration

aiedbg exposes three access modes for AI agents:

| Mode | Use case | Example |
|------|----------|---------|
| **MCP Server** | Cursor, Claude Code -- agent calls tools natively | `python -m aiedbg.mcp_server` |
| **CLI --json** | Shell-based agents, scripts, CI/CD | `aiedbg --json scan locks` |
| **Python API** | Python agent frameworks, custom toolchains | `from aiedbg.api import AieDebugger` |

**Quick MCP setup (Cursor):** Add to `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "aiedbg": {
      "command": "python",
      "args": ["-m", "aiedbg.mcp_server"],
      "env": {"AIEDBG_BACKEND": "qemu", "AIEDBG_HOST": "localhost", "AIEDBG_PORT": "5555"}
    }
  }
}
```

Then the AI agent can call `aiedbg_scan_locks`, `aiedbg_core_status`, `aiedbg_backtrace`, etc. as native MCP tools with structured JSON input/output.

## Architecture

See [architecture.md](architecture.md) for the full design document.

## Status

Under active development. See [architecture.md](architecture.md) for the design.
