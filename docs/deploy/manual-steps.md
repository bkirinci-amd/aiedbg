# VEK280 Manual Deployment Commands

## Find and Connect to Board
```bash
/proj/systest/bin/cluster-ping vek280
ssh muscaria18
/opt/systest/common/bin/systest-client
```

## Power and Setup
```bash
power 0
power 1
xsdb
hw_server -stcp:0.0.0.0:3121 &
# Wait 3 seconds for hw_server to start
connect -url TCP:127.0.0.1:3121
targets
```

## Program BOOT.BIN
```bash
tar 11
device program /home/sdas/Vek280BOOT.BIN
```

## Load Customer Application
```bash
tar 6
rst -proc
dow -force /home/sdas/vek280.elf
con
targets
```

## Optional: Debug Server (after customer app)
```bash
# Connects to existing hw_server (no hw_server start)
connect -url TCP:127.0.0.1:3121
tar 7
rst -proc
dow -force /path/to/debug_server.elf
con
```

## Optional: COM0 Monitoring (separate session)
```bash
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

## Verification Commands
```bash
mrd 0x20000332004 1
mrd 0x20000340104 1
```

## Complete Working Sequence (Verified)
```bash
/proj/systest/bin/cluster-ping vek280
ssh muscaria18
/opt/systest/common/bin/systest-client
power 0
power 1
xsdb
hw_server -stcp:0.0.0.0:3121 &
# Wait for hw_server to start
connect -url TCP:127.0.0.1:3121
targets
tar 11
device program /home/sdas/Vek280BOOT.BIN
tar 6
rst -proc
dow -force /home/sdas/vek280.elf
con
targets
```

## Sequential Console Architecture

The deployment uses **3 consoles in sequential execution** to eliminate race conditions:

### Console 1: BOOT.BIN Programming (runs first, completes fully)
```bash
# Console 1 ONLY starts hw_server
power 0
power 1
xsdb
hw_server -stcp:0.0.0.0:3121 &
# Wait 3 seconds for hw_server startup
connect -url TCP:127.0.0.1:3121  # Auto-retries 3x with 2s delays
tar 11
device program /home/sdas/Vek280BOOT.BIN
# ✓ Console 1 complete - hw_server ready for Console 3
```

### Console 2: UART Monitoring (parallel with Console 1)
```bash
# Separate SSH session for COM0 monitoring
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

### Console 3: Customer Application Loading (starts after Console 1 completes)
```bash
# Connects to Console 1's existing hw_server (NO hw_server start)
ssh muscaria18
/opt/systest/common/bin/systest-client
xsdb
connect -url TCP:127.0.0.1:3121  # Auto-retries 3x with 2s delays
tar 6
rst -proc
dow -force /home/sdas/vek280.elf
con
```

### Console 4: Debug Server (Optional - uses Console 1's session)
```bash
# Uses Console 1's existing XSDB session and hw_server
tar 7
rst -proc
dow -force /path/to/debug_server.elf
con
```

## Working Deployment Commands

### Option 1: Customer Application Deployment (`aiedbg-deploy` without `--elf`)
```bash
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

**Sequential Execution Flow:**
1. **Console 1**: Power cycle → XSDB → `hw_server -stcp:0.0.0.0:3121 &` → Connect → BOOT.BIN programming ✓
2. **Console 3**: (waits for Console 1) → Connect to existing hw_server → Customer app deployment ✓
3. **Result**: Customer app running on A72 #0, hw_server ready for aiedbg connections

### Option 2: Customer + Debug Server (`aiedbg-setup` after deployment)
```bash
# Step 1: Deploy customer application
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive

# Step 2: Add debug server (separate terminal)
aiedbg-setup --board vek280-4
```

**Results:**
1. **Customer app**: Running on A72 #0 with "Test Passed" output
2. **Debug server**: Running on A72 #1 with TCP proxy at muscaria18:15555
3. **aiedbg ready**: `aiedbg -d vek280 scan cores` works via proxy

## Verified Success Indicators

### Deployment Success
- ✅ **Application Output**: "Test Passed" appears in COM0 console
- ✅ **A72 Cores Running**: `Cortex-A72 #0 (Running)` in XSDB targets
- ✅ **No Connection Errors**: Clean hw_server startup and connections
- ✅ **Sequential Timing**: Console 3 waits for Console 1 completion

### Debug Server Success
- ✅ **Network Ready**: "Board IP: 10.10.70.10" and "ResNet Debug Adapter ready"
- ✅ **TCP Connections**: "binary debug: connection accepted"
- ✅ **Both A72s Running**: `tar 6` (customer) and `tar 7` (debug server)
- ✅ **aiedbg Working**: `aiedbg -d vek280 tile list` returns device geometry

### Environment Setup
```bash
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
aiedbg -d vek280 scan cores
aiedbg -d vek280 tile list
```

## Key Technical Fixes Applied

### 1. Sequential Execution (Eliminates Race Conditions)
- **Before**: Console 1 and Console 3 started simultaneously → race condition
- **After**: Console 3 waits for Console 1's hw_server setup to complete

### 2. Correct hw_server Syntax
- **Before**: `exec hw_server` (caused warnings and timing issues)
- **After**: `hw_server -stcp:0.0.0.0:3121 &` (direct command with proper binding)

### 3. Connection Retry Logic
- **Console 1**: Waits 3s after hw_server start, then retries connection 3x
- **Console 3**: Retries connection to existing hw_server 3x with 2s delays

### 4. Clean Terminology
- **Before**: "reproduce-only" deployment
- **After**: "customer application deployment"

### 5. Device Type Support
- **aiedbg-setup**: Now includes `-d vek280` in connection tests
- **Auto-detection**: Extracts device type from board name (vek280-4 → vek280)

## Final Status: ✅ WORKING
All deployment and debugging functionality is now operational with proper sequential timing and reliable hw_server connections.