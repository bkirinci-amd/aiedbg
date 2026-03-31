# AIE Debug Framework — Design

## What this enables

A TCP channel from an x86 host to a VEK280 board running baremetal, for remotely reading and writing AIE registers and memory. The server runs on the Cortex-A72 APU with lwIP for networking and the Xilinx AIE driver (`XAie_*`) for hardware access.

The networking and deployment pattern is adapted from the working ResNet18 example (`example/example_ai_model/aeg/res18sw/`), which already proves lwIP + TCP on VEK280 via systest/XSDB.

---

## Architecture

### System overview

```
Your workstation                   Farm host (FARM_HOST)             VEK280 board
                                   10.10.70.101                       10.10.70.10
┌───────────────┐                  ┌────────────────────┐             ┌──────────────────────┐
│ Claude Code   │──SSH──────────►  │ resnet_binary_     │──TCP:5555─►│ [1] TRANSPORT        │
│ or human      │                  │ client.py          │  binary    │     main.c (lwIP)    │
│               │                  │                    │  frames    │         │            │
│ aie_debug_    │──systest/XSDB──►│                    │             │ [2] PROTOCOL         │
│ attach.py     │  (deploy only)   │                    │             │     debug_server.c   │
└───────────────┘                  └────────────────────┘             │         │            │
                                                                     │ [3] HANDLER          │
                                                                     │     aie_debug_handler│
                                                                     │         │            │
                                                                     │ [4] BACKEND          │
                                                                     │     xaie_integration │
                                                                     │     XAie_Read32()    │
                                                                     │         │            │
                                                                     │     AIE array        │
                                                                     │     38 cols × 11 rows│
                                                                     └──────────────────────┘
```

### Layer responsibilities

**[1] Transport** — `example/resnet_debug_adapter/main.c`
- Initializes lwIP networking stack with static IP (`10.10.70.10`)
- Fixes GEM clock for 1000 Mbps Ethernet
- ARM timer (`CNTPCT_EL0`) drives TCP tick timers
- Manages TCP connection lifecycle

**[2] Protocol** — `example/resnet_debug_adapter/src/debug_server.c`
- Listens on TCP port 5555
- Parses length-prefixed binary frames
- Dispatches by opcode (0x01–0x04)
- Sends binary responses back to client

**[3] Handler** — `example/aie_lwip_debug_server/src/aie_debug_handler.c`
- Validates tile coordinates (0 ≤ col ≤ 37, 0 ≤ row ≤ 10)
- Enforces safety limits (max 1KB reads)
- Routes validated requests to the backend

**[4] Backend** — `example/aie_lwip_debug_server/src/xaie_integration.c`
- Initializes the aie-rt driver at startup
- Calls `XAie_Read32` / `XAie_Write32` for register access
- Computes physical addresses: `base + (col << 25) | (row << 20) | offset`

### Request flow

1. Python client sends a binary frame over TCP
2. lwIP receives TCP data, calls `tcp_recv_fn()`
3. `debug_server.c` parses the frame, extracts the opcode
4. `aie_debug_handler.c` validates coordinates and routes to backend
5. `xaie_integration.c` calls `XAie_Read32` on silicon
6. Response flows back: pack result → TCP send → client receives

---

## Wire protocol

Little-endian, length-prefixed binary frames. Every message starts with a 5-byte header: `uint32_t length` (total bytes including the length field) + `uint8_t command`.

| Opcode | Command | Request payload | Response |
|--------|---------|-----------------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr (u32 each) | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value (u32 each) | status + echoed value |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words (u32 each) | status + variable-length data[] |

C definitions: `example/resnet_debug_adapter/src/binary_protocol.h`
Python client: `clients/resnet_binary_client.py`

---

## Current capabilities

All four protocol commands are fully implemented in the server and exposed as CLI flags in the Python client.

### What works

**Device info:**
```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --info
# status=0x00 rows=11 cols=38 backend=resnet_binary
```

**Read register** (by tile coordinates or full MMIO address):
```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004
# status=0x00 value=0x00000002

python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004
# 0x00000002
```

**Write register:**
```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000001
# status=0x00 value=0x00000001
```

**Read memory:**
```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
# status=0x00 words=16
```

### MMIO address format

`0x20000000000 + (col << 25) + (row << 20) + offset`

The `--read` / `--write` flags accept full MMIO addresses. The client decomposes them into (col, row, offset) automatically. Use `--read-reg` / `--write-reg` for explicit tile coordinates.

### Not yet implemented

- Core control (halt, step, resume) — requires new protocol opcodes
- Breakpoint set/clear
- Program counter and register file reads
- Event trace and performance counter access
- Multi-tile batch operations

See [AIEDEBUG_NEXT_STEPS.md](../../example/resnet_debug_adapter/AIEDEBUG_NEXT_STEPS.md) for the development roadmap.

---

## Hardware target

The server is configured for VEK280 AIEML (defined in `xaie_hw_config.h`):

| Parameter | Value |
|-----------|-------|
| AIE generation | 2 (AIEML) |
| Base address | `0x20000000000` |
| Array size | 38 columns × 11 rows |
| Shim row | 0 |
| MemTile rows | 1–2 |
| AIE tile rows | 3–10 |
| NPI address | `0xF6D10000` |

### XAie driver integration

The backend (`xaie_integration.c`) initializes the aie-rt driver at startup:

```c
XAie_SetupConfig(ConfigPtr, XAIE_DEV_GEN_AIEML, XAIE_HW_BASE_ADDR, ...);
XAie_CfgInitialize(&aie_device_inst, &ConfigPtr);
XAie_UpdateNpiAddr(&aie_device_inst, XAIE_HW_NPI_ADDR);
XAie_PmRequestTiles(&aie_device_inst, NULL, 0);
```

No explicit `SetIOBackend` call — the default baremetal backend is used.

---

## Networking

The VEK280 board and the systest host sit on the same Ethernet segment in the board farm, on the `10.10.70.0/24` subnet.

| Parameter | Value | Where it's set |
|-----------|-------|----------------|
| Board IP | `10.10.70.10` | `main.c` — `IP4_ADDR(&ipaddr, 10, 10, 70, 10)` |
| Netmask | `255.255.255.0` | `main.c` |
| Gateway | `10.10.70.101` | `main.c` |
| Server port | 5555 | `debug_server.c` — `AIE_DEBUG_PORT` |
| Farm host | `FARM_HOST` (cluster-ping / systest) | Board server SSH target; not `BOARD_IP` |

The farm host can reach `10.10.70.10` directly (same L2 segment). From your workstation, you SSH into the farm host first, then run the client from there.

Two safety-net fixes in `main.c`:
- `fix_gem_clock()` writes the GEM0 reference clock register directly, in case the BSP's physpeed code fails.
- ARM timer (`CNTPCT_EL0`) drives TCP tick timers as a fallback if TTC interrupts don't fire.

---

## Build

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --bootgen
```

Produces `resnet_debug_server.elf` + `Vek280BOOT.BIN` (~2.7 MB). The `--bootgen` flag bundles the PDI (`allgmio.pdi`) and ELF into a single image. The PLM initializes GIC, GEM, and timers before starting the application.

---

## Deployment

### Automated (recommended)

```bash
python3 clients/aie_debug_attach.py \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN \
  --board vek280-4
```

The script handles: cluster-ping discovery → systest reservation → power cycle → XSDB programming via TCL script → target status listing → SSH-based TCP probe.

### Manual (fallback)

```bash
cp Vek280BOOT.BIN ~/resnet_debug_server.bin
/proj/systest/bin/systest vek280-4
# In systest: power 0, power 1, xsdb, conn, tar 11, device program ~/resnet_debug_server.bin
```

**Critical rule:** always deploy as BOOT.BIN via `device program`, not bare ELF via `dow -force`. The bare ELF path skips PLM initialization, leaving GIC/GEM/timers unconfigured — lwIP networking will not work.

Full step-by-step: [AIE_DEBUG_TESTING.md](AIE_DEBUG_TESTING.md)

---

## File map

### Server (firmware on VEK280)

| File | Purpose |
|------|---------|
| `example/resnet_debug_adapter/main.c` | Entry point — lwIP, static IP, GEM clock fix, event loop |
| `example/resnet_debug_adapter/src/debug_server.c` | TCP listener on port 5555, binary frame parser |
| `example/resnet_debug_adapter/src/binary_protocol.h` | Opcode constants and packed C structs |
| `example/resnet_debug_adapter/build.sh` | Build wrapper (`./build.sh 2 --bootgen`) |
| `example/resnet_debug_adapter/vek280_boot_image.bif` | BIF for bootgen (PDI + ELF → BOOT.BIN) |
| `example/resnet_debug_adapter/Makefile` | Compiles server + shared backend into one ELF |

### XAie backend (shared source)

| File | Purpose |
|------|---------|
| `example/aie_lwip_debug_server/src/xaie_integration.c` | XAie driver calls — `XAie_Read32`, `XAie_Write32` |
| `example/aie_lwip_debug_server/src/xaie_hw_config.h` | VEK280 AIEML geometry constants |
| `example/aie_lwip_debug_server/src/aie_debug_handler.c` | Tile bounds validation |

### Client and automation (runs on x86)

| File | Purpose |
|------|---------|
| `clients/resnet_binary_client.py` | Binary protocol client — `--info`, `--read`, `--write`, `--read-reg`, `--write-reg`, `--read-mem` |
| `clients/aie_debug_attach.py` | Automated deploy: systest + XSDB + TCL + TCP probe |

### Tests

| File | Purpose |
|------|---------|
| `tests/test_binary_protocol_layout.py` | Protocol struct layout tests (no hardware needed) |

---

## Validation levels

| Level | Criteria |
|-------|----------|
| Minimum | `ping 10.10.70.10` replies; `--info` returns 38×11 geometry |
| Strong | `--read-reg` value matches XSDB `mrd -force` cross-check |
| Full | 30+ minute stable TCP session with multiple read/write operations |
