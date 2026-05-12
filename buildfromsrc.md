# Building aiedbg components

 

## 2. Test Applications

Build testkernel for debugging scenarios:

```bash
cd /scratch/staff/sdas/aiebaremetal/example/testkernel
source ./build.sh 2 -bootgen
cp vek280.elf ~/
cp build/Vek280BOOT.BIN ~/
```

## 3. Manual Setup Commands

**BOOT.BIN deployment:**
```bash
/proj/systest/bin/systest vek280-4
[vek280-4] Systest# power 0; power 1; xsdb
xsdb% conn; tar 11; device program ~/Vek280BOOT.BIN
```

**Customer ELF deployment:**
```bash
xsdb% tar 6; rst -proc; dow -force ~/vek280.elf; con
```

**Proxy setup:**
```bash
# Monitor the board's console output
ssh muscaria18
/opt/systest/common/bin/systest-client
connect com0   # Watch for debug server startup messages

# Build TCP proxy on farm computer
scp proxy/proxy.c muscaria18:~/aiedbg_proxy.c           # Copy source code
ssh muscaria18 "gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c"    # Compile proxy
ssh muscaria18 "~/aiedbg-tcp-forward 15555 10.10.70.10 5555 &"   # Start proxy in background
# This creates tunnel: laptop:15555 → farm:muscaria18 → board:10.10.70.10:5555
```

**Debug server deployment:**
```bash
# Set environment variables for proxy tunnel
export AIEDBG_PROXY_HOST=farmhost
export AIEDBG_PROXY_PORT=15555

# Deploy debug server firmware to board's second CPU core
aiedbg-deploy --board vek280-4

# Manual commands that aiedbg-deploy automates:
/opt/systest/common/bin/systest-client     # Start board control software
xsdb                                        # Start Xilinx System Debugger
conn                                        # Connect to JTAG hardware server
tar 7                                       # Select target 7 (second APU core)
rst -proc                                   # Reset the processor core
dow -force /path/to/resnet_debug_server_dual_apu.elf  # Download debug server ELF to board
con                                         # Start execution (debug server begins running)
```

**Verify setup:**
```bash
# Test end-to-end (laptop → proxy → board → AIE chip)
python3 -m aiedbg --json tile list     # Get AIE chip dimensions
python3 -m aiedbg --json scan cores    # Check all core states
# Console shows: "binary debug: connection accepted" when working
```
