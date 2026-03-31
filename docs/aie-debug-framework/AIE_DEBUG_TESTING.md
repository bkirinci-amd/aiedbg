# AIE Debug Framework — Testing

Read first: [AIE_DEBUG_DESIGN.md](AIE_DEBUG_DESIGN.md) · Overview: [AIEDEBUG_DESIGN_OVERVIEW.md](AIEDEBUG_DESIGN_OVERVIEW.md)

---

## Goal

Validate the remote TCP debug channel on VEK280 hardware and demonstrate how Claude Code (or any AI agent) uses it to debug AIE applications.

**Terms:** `FARM_HOST` is the SSH hostname of the board farm server (same value as `aie_debug_attach.py --farm-host`). `BOARD_IP` is the VEK280’s address on the lab network (often `10.10.70.10` in the default image).

---

## Step 1 — Host-only tests (no board needed)

Confirms Python struct packing matches `binary_protocol.h`.

```bash
cd aiebaremetal
python3 -m pytest tests/test_binary_protocol_layout.py -v
```

Pass: all tests green.

---

## Step 2 — Build the debug server

Use bash (not tcsh). Requires `libxaienginea72.a` for the aie-rt driver.

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --bootgen
```

Outputs: `resnet_debug_server.elf` + `Vek280BOOT.BIN` (~2.7 MB).

Pass: build finishes without errors, BOOT.BIN is > 2 MB.

---

## Step 3 — Deploy to VEK280

### Option A: Automated deploy (recommended)

One command handles everything — board discovery, power cycling, programming, and TCP verification:

```bash
cd /scratch/staff/sdas/aiebaremetal

python3 clients/aie_debug_attach.py \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN \
  --board vek280-4
```

What the script does:
1. Runs `cluster-ping vek280` to find the farm host (`FARM_HOST`) for the board
2. Runs `systest vek280-4` via pexpect to reserve the board
3. Power cycles the board (`power 0`, `power 1`)
4. Opens XSDB, generates a TCL script (`~/aie_debug_deploy.tcl`), and sources it
5. The TCL script runs: `conn` → `tar 11` → `device program ~/debug_test_boot.bin` → write `targets` output to a file
6. Parses the targets file to list all CPU cores and their states
7. SSHes to `FARM_HOST` and runs `resnet_binary_client.py --info` to confirm TCP :5555 is responding

Expected output:
```
[Step 3] Board status:
  tar   6  Cortex-A72 #0 (Running) <<<
  tar   7  Cortex-A72 #1 (Power On Reset)
  ...
  [PASS] APU running: tar 6

[Step 4] Probing debug server at 10.10.70.10:5555...
  [PASS] status=0x00 rows=11 cols=38 backend=resnet_binary

Debug channel ready.

Claude commands:
  ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
  ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read MMIO_ADDR"
```

### Option B: Manual deploy (fallback)

If the automation script has issues:

```bash
# Copy BOOT.BIN to NFS home (farm hosts can't see /scratch/):
cp example/resnet_debug_adapter/Vek280BOOT.BIN ~/resnet_debug_server.bin

# Terminal 1: reserve and program
/proj/systest/bin/systest vek280-4
power 0
power 1
xsdb
conn
tar 11
device program ~/resnet_debug_server.bin

# Terminal 2: serial console (verify server started)
ssh USER@FARM_HOST
/opt/systest/common/bin/systest-client
connect com0
# Should see: "Board IP: 10.10.70.10" and "binary debug: listening on port 5555"

# Terminal 3: test the TCP channel
ssh USER@FARM_HOST
python3 ~/resnet_binary_client.py BOARD_IP --info
```

---

## Step 4 — Verify register access

After the debug server is up (via either option above):

```bash
# Copy client to NFS home (one-time, automated deploy does this automatically):
cp clients/resnet_binary_client.py ~/resnet_binary_client.py

# Device info — confirm connection:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
# Expected: status=0x00 rows=11 cols=38 backend=resnet_binary

# Read a register — tile (0,3) core status:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004"
# Expected: status=0x00 value=0x00000002

# Read by full MMIO address (same register):
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
# Expected: 0x00000002

# Read tile data memory:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
# Expected: status=0x00 words=16
```

Pass criteria:
- `--info` returns `status=0x00`, `rows=11`, `cols=38`
- `--read-reg` returns a 32-bit value with `status=0x00`
- `--read-mem` returns the requested number of words

---

## Step 5 — Quick status check (no power cycle)

Check if the debug server is already running without deploying anything:

```bash
# Quick TCP probe:
python3 clients/aie_debug_attach.py --check-only --farm-host FARM_HOST

# Status check (connects via systest, lists targets, probes TCP):
python3 clients/aie_debug_attach.py --board vek280-4
```

---

## Step 6 — Claude Code integration

This is how Claude Code uses the debug channel to diagnose a stuck AIE application.

### How Claude accesses registers

Claude does not interact with systest or XSDB directly. After the debug server is deployed (by the user or the attach script), Claude reads/writes registers by running shell commands:

```bash
# Read a register:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"

# Write a register:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --write 0x20000332004 0x00000001"

# Get device info:
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
```

The output is a single hex value (e.g., `0x00000002`), which is token-efficient and easy for an AI agent to parse.

### Example debugging session

A user has an AIE application that's stuck. Claude can:

1. **Deploy the debug server** (if not already up):
   ```bash
   python3 clients/aie_debug_attach.py \
     --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN \
     --board vek280-4
   ```

2. **Check core status** for tile (0,3):
   ```bash
   ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
   # 0x00000000 → core is disabled, graph was never started
   ```

3. **Check lock values** to find stuck locks:
   ```bash
   ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x2000031F000"
   ```

4. **Read tile memory** to inspect data buffers:
   ```bash
   ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
   ```

### Useful AIE register offsets (AIEML)

| Offset | Register | Description |
|--------|----------|-------------|
| `0x32000` | Core control | Enable, reset, single-step |
| `0x32004` | Core status | Running state, halted, done |
| `0x32008` | Enable events | Event enables for the core |
| `0x1F000`–`0x1F03C` | Lock values | 16 locks per AIE/Shim tile |
| `0x1DE00` | DMA S2MM status | DMA channel status |
| `0x1DE10` | DMA MM2S status | DMA channel status |

MMIO address = `0x20000000000 + (col << 25) + (row << 20) + offset`

Example: tile (0, 3) core status → `0x20000000000 + (0 << 25) + (3 << 20) + 0x32004` = `0x20000332004`

---

## Step 7 — Silicon verification (read-write-restore)

Non-destructive test to confirm writes reach real silicon:

```bash
ssh USER@FARM_HOST

# 1. Read original value:
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32008
# status=0x00 value=0x00000000

# 2. Write a test pattern:
python3 ~/resnet_binary_client.py BOARD_IP --write-reg 0 3 0x32008 0x00000001

# 3. Read back — should be 0x00000001:
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32008

# 4. Restore original value:
python3 ~/resnet_binary_client.py BOARD_IP --write-reg 0 3 0x32008 0x00000000

# 5. Confirm restore:
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32008
```

This proves: register writes reach real silicon, reads return hardware state (not cached), and the register is left unchanged.

Note: only write to valid AIEML register offsets. Accessing unmapped offsets can cause a bus fault that crashes the server.
