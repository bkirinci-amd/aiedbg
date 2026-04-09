# AIEdbg CLI Specification (Verified Only)

**Version:** 1.0-verified (April 2026)
**Branch:** verified-tcp-flow
**Scope:** Command-line interface for VERIFIED functionality only - hardware-tested transport layer and basic CLI commands.

**Wire Protocol:** v1.2 (stable) - see [aiedbg-low-level-api.md](aiedbg-low-level-api.md)

## Supported Commands (Hardware Verified)

### Global Options
```bash
aiedbg [--help] [--target TARGET] COMMAND [ARGS...]
```

**Options:**
- `--target TARGET`: Connection target in format `baremetal://HOST[:PORT]` (default port 5555)
- `--help`: Show help information

### Commands

#### 1. tile list
```bash
aiedbg tile list --target baremetal://HOST
```
Lists all tiles in the AIE array with their types (shim, memtile, aie).

#### 2. scan cores
```bash
aiedbg scan cores --target baremetal://HOST
```
Scans all AIE cores and displays status (enabled, disabled, running, done, etc).

#### 3. reg read
```bash
aiedbg reg read COL ROW ADDR --target baremetal://HOST
```
Reads a 32-bit register at tile (COL, ROW) and offset ADDR.

#### 4. reg write
```bash
aiedbg reg write COL ROW ADDR VALUE --target baremetal://HOST
```
Writes VALUE to register at tile (COL, ROW) and offset ADDR.

#### 5. mem read
```bash
aiedbg mem read ADDR LENGTH --target baremetal://HOST
```
Reads LENGTH bytes of memory starting at address ADDR.

## NOT Supported in This Branch

The following commands are available in the `extended-features` branch but NOT in this verified branch:
- `scan locks` - Lock debugging across array
- `scan dma` - DMA channel analysis
- `scan performance` - Performance bottleneck detection
- `--json` flag - JSON output mode
- Python API access

## Wire Protocol

This CLI uses wire protocol v1.2 with 4 opcodes:
- 0x01: device_info
- 0x02: read_reg
- 0x03: write_reg
- 0x04: read_mem

## Example Usage

```bash
# Connect to board and list tiles
aiedbg tile list --target baremetal://10.10.70.10

# Scan core status
aiedbg scan cores --target baremetal://10.10.70.10

# Read core status register of tile (0,3)
aiedbg reg read 0 3 0x32004 --target baremetal://10.10.70.10

# Read memory
aiedbg mem read 0x12345 64 --target baremetal://10.10.70.10
```

**Documentation Version:** verified-cli-v1.0