# AIE Debug Framework — Testing

Read first: [AIEDebugDesign.md](AIEDebugDesign.md)

---

## Goal

Validate the remote TCP debug channel on VEK280 hardware: x86 host → TCP :5555 → baremetal lwIP → `resnet_debug_server` (binary protocol) → XAie register access.

The deployment follows the same board-farm pattern as the working ResNet18 example (`example/example_ai_model/aeg/res18sw/`): build a BOOT.BIN, program it with `device program`, verify on serial, then connect from the host.

---

## Step 1 — Host-only tests (no board needed)

Confirms Python struct packing matches `binary_protocol.h`.

```bash
cd aiebaremetal
python3 -m pytest tests/test_binary_protocol_layout.py -v
```

Pass: all tests green.

---

## Step 2 — Build the server

Use bash (not tcsh). Requires `libxaienginea72.a` for the aie-rt driver.

```bash
bash -l
source /yourpathtoaiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --bootgen
```

Outputs: `resnet_debug_server.elf` + `Vek280BOOT.BIN`.

Pass: build finishes without errors.

---

## Step 3 — Deploy to VEK280

### A. Copy BOOT.BIN to NFS home

Farm hosts cannot see `/scratch/`. Copy from your workstation:

```bash
cp /yourpathtoaiebaremetal/example/resnet_debug_adapter/Vek280BOOT.BIN ~/resnet_debug_server.bin
```

### B. Reserve the board and power cycle

```bash
/proj/systest/bin/systest vek280-4
```

Inside systest:
```
power 0
power 1
```

If reservation hangs, kill stale jobs: `/proj/systest/bin/lsf-wrapper bkill 0`, then retry.

### C. Program the board (XSDB)

From the systest prompt:

```
xsdb
conn
tar 11
device program /home/sdas/resnet_debug_server.bin
```
The BOOT.BIN bundles the PDI + ELF and starts the application automatically.

### D. Serial console — verify the server started

Open a second terminal. SSH to the systest host for your board:

```bash
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

Watch for:

```
GEM0 clock: divisor=2 (1000Mbps)
link speed for phy address 1: 1000
Board IP: 10.10.70.10
AIE debug handler: initializing...
XAie debug: initializing (AIEML Gen2, 38x11, base 0x20000000000)
XAie debug: ready
AIE debug handler: initialization complete
binary debug: listening on port 5555
ResNet Debug Adapter ready. Binary protocol on port 5555.
```

### E. Connect from x86

Copy the client to the farm host:

```bash
cp /yourpathtoaiebaremetal/clients/resnet_binary_client.py ~/resnet_binary_client.py
```

Then run the client from the systest host:
```bash
ssh muscaria18

# Connectivity check — confirm the board's lwIP stack is up:
ping -c 3 10.10.70.10

# Query device info (array geometry, backend name):
python3 ~/resnet_binary_client.py 10.10.70.10 --info

# Read a single AIE register (tile col=0, row=3, offset=0x32004 = core status):
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004

# Read 16 words of tile data memory starting at address 0x0:
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
```

Pass criteria:
- `ping 10.10.70.10` gets replies
- `--info` returns `status=0x00`, `rows=11`, `cols=38`
- `--read-reg` returns a 32-bit value with `status=0x00`
- `--read-mem` returns `status=0x00` and prints the requested number of words

---

## Step 5 — Silicon verification (read-write-restore test) - WIP as of 3/24/2026

Verify the TCP debug channel is accessing real silicon with a non-destructive read-write-restore sequence on the Enable Events register (`0x32008`). The register is restored to its original value at the end.

Note: Accessing unmapped offsets causes a bus fault that crashes the server.

```bash
ssh muscaria18

# 1. Read the original value (save this — you'll restore it at the end)
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008

# 2. Write a test pattern
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000001

# 3. Read back — should now be 0x00000001
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008

# 4. Restore the original value (use whatever step 1 returned)
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000000

# 5. Confirm the restore — should match step 1
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008
```

**Example output:**
```bash
$ python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008
status=0x00 value=0x00000000          # original value

$ python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000001
status=0x00 value=0x00000001

$ python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008
status=0x00 value=0x00000001          # write took effect

$ python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32008 0x00000000
status=0x00 value=0x00000000          # restored

$ python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32008
status=0x00 value=0x00000000          # back to original
```

**This proves:**
- Register writes reach real silicon (value changes after write)
- Register reads return real hardware state (not cached/stale)
- The register is left unchanged at the end
