# AIE Debug Framework — Remote TCP on VEK280

A baremetal TCP server on the VEK280's Cortex-A72 uses the XAie driver to access AIE registers and memory, and serves them over TCP via lwIP. A Python client on x86 connects to it. READ_REG and READ_MEMORY are validated on hardware; WRITE_REG is still in development.

## Architecture

```
x86 host                                 VEK280 board (Cortex-A72, baremetal)
┌─────────────────────┐                  ┌──────────────────────────────────┐
│  resnet_binary_     │   TCP :5555      │  [1] TRANSPORT — main.c          │
│  client.py          │◄────────────────►│      lwIP stack, static IP,      │
│                     │  length-prefixed │      GEM clock + ARM timer       │
│  --info             │  binary frames   │           │                      │
│  --read-reg         │                  │  [2] PROTOCOL — debug_server.c   │
│  --write-reg        │                  │      Parse frames, dispatch by   │
│  --read-mem         │                  │      opcode (0x01–0x04)          │
└─────────────────────┘                  │           │                      │
                                         │  [3] HANDLER — aie_debug_handler │
                                         │      Validate tile coords        │
                                         │      (0≤col≤37, 0≤row≤10)        │
                                         │           │                      │
                                         │  [4] BACKEND — xaie_integration  │
                                         │      XAie_Read32 / Write32       │
                                         │      Direct silicon access       │
                                         │           │                      │
                                         │      AIE array (aie-rt driver)   │
                                         │      38 cols × 11 rows (AIEML)   │
                                         └──────────────────────────────────┘
```

## Binary Protocol

Little-endian, length-prefixed frames. 5-byte header: `uint32_t length` + `uint8_t command`.

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value | status + echoed value |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words | status + data[] |

C definitions: `src/binary_protocol.h`. Python client: `clients/resnet_binary_client.py`.

## Quick Start

### 1. Build

```bash
bash -l
source /yourpathtoaiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --bootgen
```

Output: `resnet_debug_server.elf` + `Vek280BOOT.BIN`. The BOOT.BIN bundles the PDI and ELF into one image — the PLM initializes all peripherals and starts the application automatically.

### 2. Deploy to VEK280

Copy BOOT.BIN to your NFS home (farm hosts cannot see `/scratch/`):

```bash
cp /yourpathtoaiebaremetal/example/resnet_debug_adapter/Vek280BOOT.BIN ~/resnet_debug_server.bin
```

Reserve the board and power cycle:

```bash
/proj/systest/bin/systest vek280-4
```
```
power 0
power 1
```

Program the board from the systest prompt:

```
xsdb
conn
tar 11
device program ~/resnet_debug_server.bin
```

### 3. Verify on serial console

Open a second terminal:

```bash
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

You should see:

```
Board IP: 10.10.70.10
XAie debug: initializing (AIEML Gen2, 38x11, base 0x20000000000)
XAie debug: ready
ResNet Debug Adapter ready. Binary protocol on port 5555.
```

### 4. Connect from x86

Copy the client and run from the systest host:

```bash
cp /yourpathtoaiebaremetal/clients/resnet_binary_client.py ~/resnet_binary_client.py
ssh muscaria18

ping -c 3 10.10.70.10

python3 ~/resnet_binary_client.py 10.10.70.10 --info
# status=0x00 rows=11 cols=38 backend=resnet_binary

python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004
# status=0x00 value=0x00000002

python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
# status=0x00 words=16
```

## File Map

- `main.c` — entry point: lwIP, static IP, GEM clock fix, event loop
- `src/debug_server.c` — TCP listener on port 5555, binary frame parser
- `src/binary_protocol.h` — opcode constants and packed C structs
- `build.sh` — build wrapper (`./build.sh 2 --bootgen`)
- `vek280_boot_image.bif` — BIF for bootgen (PDI + ELF → BOOT.BIN)
- `Makefile` — compiles server + shared backend into one ELF
- `../aie_lwip_debug_server/src/xaie_integration.c` — XAie driver calls
- `../aie_lwip_debug_server/src/aie_debug_handler.c` — tile bounds validation
- `../aie_lwip_debug_server/src/xaie_hw_config.h` — VEK280 AIEML geometry constants
- `../../clients/resnet_binary_client.py` — Python client
- `../../tests/test_binary_protocol_layout.py` — protocol struct layout tests (no hardware needed)

## Networking

- Board IP: `10.10.70.10` (set in `main.c`)
- Netmask: `255.255.255.0` (set in `main.c`)
- Gateway: `10.10.70.101` (set in `main.c`)
- Server port: `5555` (set in `debug_server.c`)
- Systest host: `muscaria18` at `10.10.70.101` (farm assignment for `vek280-4`)
