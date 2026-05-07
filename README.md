# aiedbg — Enhanced VEK280 Flow (install → deploy → attach → farm relay → `aiedbg` on laptop)

**aiedbg** is host-side Python tooling for AMD AIE (AI Engine) hardware on Versal. A baremetal TCP **:5555** debug server on the board and the `aiedbg` CLI you run from a farm host to inspect tiles, core status, and registers.

Supports VEK280 with enhanced console logging, proxy framework, and AI agent integration through a host command interface: deterministic register I/O and hardware state decoding, for humans and agents.

---
### A. Install aiedbg for VEK280

**Full Setup:**
```bash
# Clone repository
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg

# Install with enhanced features
python3 -m pip install --user ".[attach]"

# Verify installation
aiedbg --help
aiedbg-deploy --help
```

### B. Build and deploy

**Build:** See [buildfromsrc.md](buildfromsrc.md) for complete testkernel building instructions.

**Deploy:**
```bash

# Deploy to board
cd /scratch/staff/sdas/aiedbg
aiedbg-deploy --board BOARD_NAME \
  --boot-bin ~/BOARD_TYPE_BOOT.BIN \
  --customer-elf ~/BOARD_TYPE.elf \
  --com0-seconds 30 \
  --keep-alive
```

**Example for VEK280:**
```bash
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive

# Power off board (when you're done): Press Ctrl+C in the same terminal
```

**Working VEK280 Boards:**
- **Engineering boards**: vek280-1, vek280-3, vek280-4, vek280-5 (working)
- **vek280-2**: Ethernet PHY issue (avoid)

### C. Proxy + Debug Server Setup (RECOMMENDED)

**Step 1: Proxy Setup (Automated)**
```bash
# Proxy setup script (exactly like ResNet flow)
python3 setup_proxy.py --board vek280-4

# Script does ResNet flow steps a-c only:
# a. Resolves farm host (cluster-ping)
# b. Monitors com0 console
# c. Builds and runs proxy in foreground (like ResNet: ./proxy)
# Script stops here - proxy runs in foreground showing connection logs
```

**Step 2: Deploy Debug Server**
```bash
# In another terminal (while proxy runs):
export AIEDBG_PROXY_HOST=muscaria18  # Use farm host from step 1
export AIEDBG_PROXY_PORT=15555
aiedbg-deploy --board vek280-4
# This is equivalent to ResNet: device program res18server.bin
```

**Step 3: Test Debug Connection**
```bash
# Test aiedbg through proxy
python3 -m aiedbg --json tile list
python3 -m aiedbg --json scan cores
# Should show: "Using proxy: muscaria18:15555" followed by VEK280 device JSON
```

**Manual Setup Alternative:**
For step-by-step manual commands, see [buildfromsrc.md](buildfromsrc.md)

---

## D. AI Agent Integration

### AI Agent Reliability Features

The enhanced proxy implementation includes specific features to prevent AI agent timeouts:
- **Event-driven architecture** - No blocking operations that cause timeouts
- **Robust connection handling** - Automatic reconnection without client errors
- **No misleading error messages** - Clean logs that don't confuse AI agents
- **Persistent connections** - Maintains board connection across multiple commands
- **Buffer optimization** - 8192 bytes optimized for aiedbg binary protocol
- **Transparent error recovery** - Client-side failures handled gracefully

### Troubleshooting AI Agent Timeouts

If you experience AI agent timeouts or board disconnections:

1. **Verify proxy is running**: `ssh user@$FARM_HOST 'tmux capture-pane -t aiedbgproxy -p'`
2. **Check timeout setting**: Ensure `AIEDBG_NO_TIMEOUT=1` is exported
3. **Test basic connectivity**: `nc -vz $FARM_HOST 15555` should succeed
4. **Verify proxy logs show connections**: Look for "aiedbg connection X from YOUR_IP"
5. **Restart proxy if needed**: Re-run the heredoc setup command

**Signs of timeout issues (now prevented):**
- Board exits during AI agent systematic debugging
- "Connection reset by peer" during multi-command workflows
- AI agent stops mid-investigation due to connectivity loss

**With proper proxy setup (should not occur):**
- AI agents complete full systematic debugging workflows
- Multiple aiedbg commands execute reliably in sequence
- Board maintains connection throughout investigation

---

## E. Using AI Agent to Debug AIE Applications with aiedbg Tool

**Prompt the AI agent:**
```
"Use aie-debug-generalized skill to systematically debug my AIE application.
Analyze the hardware state with aiedbg commands and determine the root cause
of why my application is not working after deployment."
```

**What the skill provides:**
- Systematic methodology for using aiedbg commands (`tile list`, `scan cores`, `reg read`, `mem read`)
- Hardware register analysis and pattern recognition
- Mapping from hardware state to specific code issues with file/line numbers
- VEK280-specific tile coordinate understanding
- Root cause diagnosis
---