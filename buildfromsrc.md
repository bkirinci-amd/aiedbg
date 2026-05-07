# Building aiedbg components from source

Use this document when you compile the debug-server ELF or aiebaremetal example images (BOOT, customer ELF, etc.).

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Skip this section if `release/resnet_debug_server_dual_apu.elf` is already in your **aiedbg** `release/` folder.

From the **aiebaremetal** repository root:

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2
```

---

## 2. Example application: testkernel debugging scenarios (VEK280)

**Note:** The original test (commenting out `gr.run(1)`) produces the same hardware state as successful completion, making it useless for aiedbg testing. Use the scenarios below instead for real debugging validation.

**What you'll test:**
- **Scenario 1 (Infinite Loop)**: Cores stuck in "enabled" state during execution
- **Scenario 2 (Memory Error)**: Cores showing "error_halt" state from memory violations
- **AI Agent Validation**: Systematic debugging workflow that distinguishes different failure modes

### 2.0 Normal testkernel (baseline)
Build normal testkernel first to establish baseline:
```bash
cd /scratch/staff/sdas/aiebaremetal/example/testkernel
# Ensure src/graph.cpp has normal gr.run(1) call
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/

ex.
cp /scratch/staff/sdas/aiebaremetal/example/testkernel/vek280.elf ~/
cp /scratch/staff/sdas/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

### 2.1 Debugging Scenario: Infinite Loop (cores stuck "enabled")

**Step 1:** Modify `src/square.cc` in the square() function:
```cpp
void square(input_window_int32 *win, output_window_int32 *out) {
    printf("square log\n");

    // Add infinite loop to simulate stuck computation
    volatile int stuck = 1;
    while (stuck) {
        // Busy wait - cores will show as "enabled" but never complete
    }

    // Original computation never reached
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        // ... rest of original code ...
    }
}
```

**Step 2:** Build the broken version:
```bash
cd /scratch/staff/sdas/aiebaremetal/example/testkernel
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

**Step 3:** Deploy and test:
```bash
cd /scratch/staff/sdas/aiedbg
aiedbg-deploy --board vek280-4 \
    --boot-bin ~/broken_testkernel_infinite_loop.BIN \
    --customer-elf ~/broken_testkernel_infinite_loop.elf \
    --com0-seconds 30 --keep-alive
```

**Step 4:** Debug while application is stuck:
```bash
# Expected: Core at tile (4,1) shows "enabled" state (not reset)
python3 -m aiedbg --json scan cores
python3 -m aiedbg --json reg read 4 1 0x32004  # Should show core_status_reg: 1 (enabled)
```

**Expected aiedbg results:**
- Core at tile (4,1): `state: "enabled"`, `core_status_reg: 1`
- Other cores: `state: "reset"` (not used by this single-kernel graph)
- Application hangs, never prints "Test Passed"

### 2.2 Debugging Scenario: Memory Access Violation (Error_Halt state)

**Step 1:** Modify `src/square.cc` to cause memory exception:
```cpp
void square(input_window_int32 *win, output_window_int32 *out) {
    printf("square log\n");

    // Intentional memory violation - access beyond window bounds
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);

        for (int k = 0; k < WIN_SIZE * 10; k++) {  // 10x bounds violation
            int j = window_readincr(win);  // Will cause memory exception
            window_writeincr(out, j * j);
        }

        window_release(out);
        window_release(win);
    }
    printf("square log end\n");  // Never reached
}
```

## 3. Manual Deployment Flow

(What [README.md section 2](README.md#2-setup-example-application) script automates.)

#### Console 1 — BOOT / ELF (reproduce)
```text
/proj/systest/bin/systest vek280-4
[vek280-4] Systest# power 0
[vek280-4] Systest# power 1
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your_username>/Vek280BOOT.BIN
```


#### Console 2 — Connect Com0 
```text
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

#### Console 3 — customer ELF (first APU)

```text
ssh muscaria18
/opt/systest/common/bin/systest-client
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/vek280.elf
xsdb% con
```

#### Console — Proxy + Debug Server Setup (following ResNet flow a-e)

Manual steps (ResNet pattern - script does a-c, then manual d-e):

**Step a-c: Proxy Setup (like ResNet proxy steps)**
```text
# Step a: Resolve farm host
BOARD_NAME=vek280-4
FARM_HOST=$(/proj/systest/bin/cluster-ping vek280 | grep $BOARD_NAME | awk '{print $2}')

# Step b: Monitor com0 console
ssh $FARM_HOST
/opt/systest/common/bin/systest-client
connect com0 &

# Step c: Build and run proxy (new terminal)
ssh $FARM_HOST
pkill -f aiedbg-tcp-forward 2>/dev/null || true
scp proxy/proxy.c $FARM_HOST:~/aiedbg_proxy.c
gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c
~/aiedbg-tcp-forward 15555 10.10.70.10 5555  # Run in foreground like ResNet
# Proxy runs in foreground showing connection logs
```

**Step d: Deploy Debug Server to tar 7 (like ResNet: device program app)**
```text
# From your laptop (with proxy environment set):
export AIEDBG_PROXY_HOST=$FARM_HOST
export AIEDBG_PROXY_PORT=15555
aiedbg-deploy --board vek280-4

# OR manually via XSDB (what aiedbg-deploy does internally):
ssh $FARM_HOST
/opt/systest/common/bin/systest-client
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 7
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/resnet_debug_server_dual_apu.elf
xsdb% con
```

**Step e: Verify Network Setup and Debug Server**
```text
# Expected com0 console output when debug server starts:
# link speed for phy address 1: 1000
# Board IP: 10.10.70.1
# Netmask : 255.255.255.0
# Gateway : 10.10.70.101
# TCP echo server started @ port 7
# state->file_size = 200704

# Test aiedbg through proxy (from your laptop, no SSH needed):
export AIEDBG_PROXY_HOST=$FARM_HOST
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json tile list

# Continue using aiedbg commands directly:
python3 -m aiedbg --json scan cores
python3 -m aiedbg --json reg read 0 3 0x32004
```

---

## 4. Command Explanation

### What `python3 setup_proxy.py --board vek280-4` does:

**Purpose:** Automates ResNet flow steps a-c for proxy setup

**Actions performed:**
1. **Step a:** Resolves farm host via `cluster-ping vek280`
2. **Step b:** SSH to farm host and monitor com0 console in background
3. **Step c:** SSH to farm host, build proxy, and run in foreground

**Result:** Proxy runs in foreground showing connection logs. Script ends here.

### What `aiedbg-deploy --board vek280-4` does:

**Purpose:** Deploy debug server to target 7 (equivalent to ResNet flow step d)

**Actions performed:**
1. Connect to board via XSDB/JTAG
2. Reset target 7 processor
3. Download debug server ELF (`resnet_debug_server_dual_apu.elf`)
4. Start debug server execution

**Result:** Debug server starts on board, shows network startup on com0 console.

### How to confirm proxy + debug server worked:

**Console verification (com0):**
```text
# You should see this output on com0 console:
link speed for phy address 1: 1000
Board IP: 10.10.70.1          # Board network ready (may vary: .1 or .10)
TCP echo server started @ port 7  # Debug server listening
```

**Note:** Board IP may show `10.10.70.1` or `10.10.70.10` depending on board configuration. The proxy forwards to `10.10.70.10` by default.

**Network verification (laptop):**
```bash
export AIEDBG_PROXY_HOST=muscaria18  # Farm host from setup_proxy.py
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json tile list  # Should return VEK280 device JSON
```