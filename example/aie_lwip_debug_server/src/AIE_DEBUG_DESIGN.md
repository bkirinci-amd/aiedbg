# AIE Debug Framework — Design

## What this enables

A TCP channel from an x86 host to a VEK280 board running baremetal, for remotely reading and writing AIE registers and memory. The server runs on the Cortex-A72 APU with lwIP for networking and the Xilinx AIE driver (`XAie_*`) for hardware access.

The networking and deployment pattern is adapted from the working ResNet18 example (`example/example_ai_model/aeg/res18sw/`), which already proves lwIP + TCP on VEK280 via systest/XSDB.

---

## Architecture

### High-Level Data Flow

The system implements a **4-layer architecture** where each request flows through distinct layers with clear responsibilities:

```
x86 host                                 VEK280 board (Cortex-A72, baremetal)
┌─────────────────────┐                  ┌──────────────────────────────────┐
│  resnet_binary_     │   TCP :5555      │  [1] TRANSPORT LAYER             │
│  client.py          │◄────────────────►│      main.c                      │
│                     │  length-prefixed │      • lwIP stack (10.10.70.10)  │
│  • Device info      │  binary frames   │      • GEM clock + ARM timer     │
│  • Register R/W     │                  │      • TCP connection setup      │
│  • Memory read      │                  │      └─ start_debug_tcp_server() │
└─────────────────────┘                  │           │                      │
                                         │  [2] PROTOCOL LAYER              │
                                         │      debug_server.c              │
                                         │      • Parse length-prefixed     │
                                         │        binary frames             │
                                         │      • Dispatch by opcode        │
                                         │      • Handle multiple requests  │
                                         │           │                      │
                                         │  [3] HANDLER LAYER               │
                                         │      aie_debug_handler.c         │
                                         │      • Validate tile coords      │
                                         │        (0≤col≤37, 0≤row≤10)      │
                                         │      • Safety checks & limits    │
                                         │      • Route to backend          │
                                         │           │                      │
                                         │  [4] BACKEND LAYER               │
                                         │      xaie_integration.c          │
                                         │      • XAie_Read32/Write32       │
                                         │      • Direct silicon access     │
                                         │      • Hardware error handling   │
                                         │           │                      │
                                         │      AIE array (aie-rt driver)   │
                                         │      38 cols × 11 rows (AIEML)   │
                                         └──────────────────────────────────┘
```
### Layer Responsibilities
1. Transport: `example/resnet_debug_adapter/main.c`, `main()`, `tcp_accept_fn()`
Initialize lwIP networking stack<br>, Configure static IP (10.10.70.10)<br>, Handle TCP connection lifecycle<br>, ARM timer + GEM clock setup

2. Protocol: `example/resnet_debug_adapter/src/debug_server.c`, `tcp_recv_fn()`, `process_binary_frame()`
Parse length-prefixed frames<br>, Validate frame headers<br>, Dispatch by opcode (0x01-0x04)<br>, Send responses back to client

3 Handler: `example/aie_lwip_debug_server/src/aie_debug_handler.c`, `aie_debug_*()` functions
Validate tile coordinates<br>, Enforce safety limits (max 1KB reads)<br>, Convert commands to backend calls<br>, Format response structures

4 BackendL: `example/aie_lwip_debug_server/src/xaie_integration.c`, `XAie_Read32()`, `XAie_Write32()` 
Initialize AIE device instance<br>, Execute raw silicon operations<br>, Handle hardware-level errors<br>, Manage aie-rt driver state |

### Request Processing Flow

1. **Client Request**: Python client sends binary frame (header + payload)
2. **Transport**: lwIP receives TCP data, calls `tcp_recv_fn()`
3. **Protocol**: Parse frame, extract opcode, validate length
4. **Handler**: Validate coordinates, check bounds, enforce limits
5. **Backend**: Call `XAie_Read32`/`XAie_Write32` on silicon
6. **Response**: Flow reverses - pack response and send via TCP

---

## Wire protocol

Little-endian, length-prefixed binary frames. Every message starts with a 5-byte header: `uint32_t length` (total bytes including the length field itself) followed by `uint8_t command`.

| Opcode | Command | Request payload | Response |
|--------|---------|-----------------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | `resp_device_info_t` — status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr (u32 each) | `resp_read_reg_t` — status + value |
| `0x03` | `WRITE_REG` | col, row, addr, value (u32 each) | `resp_read_reg_t` — status + echoed value |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words (u32 each) | `resp_read_mem_t` — status + variable-length data[] |

C definitions: `example/resnet_debug_adapter/src/binary_protocol.h`. Python client: `clients/resnet_binary_client.py`.

---

## Current capabilities

All four protocol commands are fully implemented in the server (`debug_server.c`) and exposed as CLI flags in the Python client.

### What you can do

**Device info** — get array geometry and backend name:

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --info
# status=0x00 rows=11 cols=38 backend=resnet_binary
```

**Read a register** — read a 32-bit MMIO register from any tile:

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004
# status=0x00 value=0x00000002
```

**Write a register** — write a 32-bit value to any tile register:

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000000
# status=0x00 value=0x00000000
```

Note: only write to registers that exist in the AIEML register map. Accessing unmapped offsets can cause a bus fault that crashes the server. Known-valid offsets include `0x32000` (core control), `0x32004` (core status, read-only), and `0x32008` (enable events).

**Read memory** — read a block of words from tile data memory:

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
# status=0x00 words=16
#   [  0] 0x00000000
#   [  1] 0x00000000
#   ...
```

The server validates (col, row) against the array bounds (0..37, 0..10), computes the physical address using `base + (col << 25) | (row << 20) | offset`, and calls the XAie driver. You can cross-check values against XSDB's `mrd -force` to confirm the TCP path reads real silicon.

### Not yet implemented

These are planned features that require new protocol opcodes or server-side work:

- Breakpoint set/clear on AIE cores (requires new opcodes and core control logic)
- Core run/halt/step control
- Program counter and register file reads
- Event trace and performance counter access
- Multi-tile batch operations (read/write across multiple tiles in one request)
- Streaming trace data back to the host


See [NEXT_STEPS.md](NEXT_STEPS.md) for the development roadmap toward a full `aiedb` debugger.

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

This matches the pattern used elsewhere in the codebase (e.g. `testkernel_rtp/src/graph.cpp`). No explicit `SetIOBackend` call — the default baremetal backend is used.

Register and memory addresses are computed as `(col << 25) | (row << 20) | byte_offset`, relative to the device base. `XAie_Read32` / `XAie_Write32` add the base internally.

---

## Build

```bash
cd example/resnet_debug_adapter
./build.sh 2 --bootgen
```

Requires `example/build/libxaienginea72.a` (build with `cd example && make ./build/libxaienginea72.a`).

The `--bootgen` flag runs `bootgen -arch versal` to produce `Vek280BOOT.BIN`, which bundles the PDI (`allgmio.pdi`) and the server ELF into a single image. This is the correct deployment method — the PLM in the PDI initializes the GIC, GEM, and timers before starting the application.

---

## Networking

The VEK280 board and the systest host machine sit on the same Ethernet segment in the Xilinx board farm, on the `10.10.70.0/24` subnet. The board runs a static IP configured in `main.c`; there is no DHCP.

| Parameter | Value | Where it's set |
|-----------|-------|----------------|
| Board IP | `10.10.70.10` | `main.c` — `IP4_ADDR(&ipaddr, 10, 10, 70, 10)` |
| Netmask | `255.255.255.0` | `main.c` |
| Gateway | `10.10.70.101` | `main.c` |
| Server port | 5555 | `debug_server.c` — `AIE_DEBUG_PORT` |
| Systest host | `muscaria18` at `10.10.70.101` | Farm assignment for `vek280-4` |

The systest host (e.g. `muscaria18`) can reach `10.10.70.10` directly because both are on the same L2 segment. From your workstation, you SSH into `muscaria18` first, then run the client from there.

Two safety-net fixes in `main.c` handle BSP edge cases:
- `fix_gem_clock()` writes the GEM0 reference clock register directly, in case the BSP's physpeed code fails due to `xparameters.h` naming mismatches. The serial console may print "Clock Divisors incorrect" — this is a harmless BSP warning; the fix overrides the divider and the link comes up at 1000 Mbps.
- ARM architectural timer (`CNTPCT_EL0`) drives TCP tick timers as a fallback if TTC interrupts don't fire.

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

### XAie backend (shared source in `aie_lwip_debug_server/src/`)

| File | Purpose |
|------|---------|
| `example/aie_lwip_debug_server/src/xaie_integration.c` | XAie driver calls — `XAie_Read32`, `XAie_Write32` |
| `example/aie_lwip_debug_server/src/xaie_hw_config.h` | VEK280 AIEML geometry constants |
| `example/aie_lwip_debug_server/src/aie_debug_handler.c` | Tile bounds validation, routes to `xaie_integration` |

### Client (runs on x86)

| File | Purpose |
|------|---------|
| `clients/resnet_binary_client.py` | Binary protocol client — `--info`, `--read-reg`, `--write-reg`, `--read-mem` |

---

## Deployment

Deploy with a single XSDB command after building:

```
conn
tar 1
device program ~/resnet_debug_server.bin
```

The serial console should show `Board IP: 10.10.70.10` and `ResNet Debug Adapter ready. Binary protocol on port 5555.`

Full step-by-step instructions (board reservation, serial console, client commands, XSDB cross-check): [AIEDebugTesting.md](AIEDebugTesting.md).

---

## Validation

| Level | Criteria |
|-------|----------|
| Minimum | `ping 10.10.70.10` replies; `--info` returns 38×11 geometry over TCP |
| Strong | At least one `--read-reg` matches XSDB `mrd -force` |
| Stretch | 30+ minute stable TCP session |
