# aiedbg — Enhanced VEK280 Flow (install → deploy → attach → farm relay → `aiedbg` on laptop)

Supports VEK280 with enhanced console logging, proxy framework, and AI agent integration.

Replace **`board-name`**, **`/path/to/aiedbg`**, **`/path/to/aiebaremetal`**, and **`USER@FARM_HOST`** as needed for your VEK280 setup.

---

## A. Install Enhanced aiedbg for VEK280

**Standard Installation:**
```bash
cd /scratch/staff/sdas/aiedbg && python3 -m pip install --user ".[attach]"
```

**Full Setup (if starting fresh):**
```bash
# Clone repository
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg

# Switch to enhanced branch
git checkout aiedbgProxy

# Install with enhanced features
python3 -m pip install --user ".[attach]"

# Verify installation
aiedbg --help
aiedbg-deploy --help
```
---

## B. testkernel: build (aiebaremetal) and deploy

**Build**

```bash
cd /path/to/aiebaremetal/example/testkernel
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

**Deploy** (enhanced board-specific auto-detection with 3-console workflow)

```bash
# Enhanced deployment with board-specific auto-detection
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
```
---

## C. Hang lab

1. In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`.
2. Repeat **B** build and deploy.
3. At keep-alive: script runs indefinitely, board stays up for debugging

---

## D. Attach debug server (board already has BOOT + customer)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

---

## E. TCP Proxy Setup for Direct Debugging (No SSH per Command)

**Goal:** Set up proxy once, then use `python3 -m aiedbg` commands directly from your laptop without SSH for each command.

### Step 1: Build the Proxy on Farm Host

```bash
# SSH into your farm host (use your actual farm host)
ssh $USER@muscaria18

# Build the TCP proxy forwarder
cd ~/aiedbg
git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
```

### Step 2: Start Persistent Background Proxy (REQUIRED for AI Agents)

**Automated tmux setup (recommended):**
```bash
ssh sdas@muscaria18
pkill -f aiedbg-tcp-forward || true
tmux kill-session -t aiedbgproxy || true
tmux new-session -d -s aiedbgproxy
tmux send-keys -t aiedbgproxy "~/aiedbg-tcp-forward 15555 10.10.70.10 5555" Enter

# Verify proxy started
sleep 2 && nc -vz muscaria18 15555
# Should show: "Connection to muscaria18 15555 port [tcp/*] succeeded!"
```

**Manual method (if automated fails):**
```bash
# 1. SSH to farm host
ssh sdas@muscaria18

# 2. Start tmux session
tmux new -s aiedbgproxy

# 3. Run proxy (will show "Simple proxy listening...")
~/aiedbg-tcp-forward 15555 10.10.70.10 5555

# 4. Detach from tmux: Ctrl+b, then d
# 5. Exit SSH - proxy keeps running

# Management commands:
# Check status: ssh muscaria18 'tmux capture-pane -t aiedbgproxy -p'
# Stop proxy: ssh muscaria18 'tmux kill-session -t aiedbgproxy'
```

### Step 3: Configure Your Laptop/Workspace

```bash
# Set proxy environment (in your local terminal)
export AIEDBG_PROXY_HOST=muscaria18    # your actual farm host
export AIEDBG_PROXY_PORT=15555

# Test connection works
nc -vz muscaria18 15555

# Should show: Connection to muscaria18 15555 port [tcp/*] succeeded!
```

### Step 4: Use aiedbg Commands Locally

```bash
cd /scratch/staff/sdas/aiedbg

# These commands now work directly from your laptop (no SSH per command)
python3 -m aiedbg --json tile list
python3 -m aiedbg --json scan cores
python3 -m aiedbg --json reg read 0 3 0x32004
python3 -m aiedbg --json mem read 0 3 0x0 16
# Tile register write — only when you intend to change HW
# python3 -m aiedbg --json reg write COL ROW ADDR VALUE

# MMIO read — replace FULLADDR (example)
python3 -m aiedbg --json reg read-mmio 0x20000332004

# MMIO write — only when you intend to change HW
# python3 -m aiedbg --json reg write-mmio FULLADDR VALUE

# Tile memory read — replace COL ROW START NWORDS (≤256 words/request; START = word offset)
python3 -m aiedbg --json mem read 0 3 0x0 16
```
**Success Indicator:** You should see `Using proxy: muscaria18:15555` in the output, followed by JSON results.


### Step 5: Connection Recovery

**Quick recovery:** Test proxy with `nc -vz muscaria18 15555`, restart proxy if needed, if that fails then then restart debug server with `AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board vek280-4` if proxy works but aiedbg still fails.


## G. AI Agent Debugging Setup

### **Two Options for Setup:**

#### **Option 1: Automated Setup (Recommended)**
```bash
cd /scratch/staff/sdas/aiedbg
./setup_ai_agent_debugging.sh
```

**This script does EVERYTHING:**
- Board deployment (same as manual `aiedbg-deploy` command)
- Persistent tmux proxy setup
- Connection testing and verification
- Environment configuration output
- **Does NOT invoke AI skills** - just prepares infrastructure

#### **Option 2: Manual Setup Process**
Follow sections A-E above for manual board deployment and proxy setup:
- A: Install aiedbg
- B: Build and deploy testkernel
- C: Optional hang lab setup
- D: Attach debug server
- E: TCP proxy setup

### **After Setup - AI Agent Workflow:**

**1. Infrastructure Ready** (setup script completed)

**2. AI Agent Invokes Setup Skill** (when starting debugging session):
```
Use aie-agent-setup.md skill
```

**3. AI Agent Invokes Debug Skill** (when investigating specific problems):
```
Use aie-debug-generalized.md skill for systematic debugging
```

### **VEK280 Environment (Output from Setup Script):**
```bash
export AIEDBG_PROXY_HOST=chanterelle19
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10
export AIE_GEN=2
```

**Test Command:**
```bash
python3 -m aiedbg --json tile list
```

### **Skills Reference:**

**aie-agent-setup.md** skill provides:
- VEK280 environment configuration
- Complete success baseline patterns for comparison
- Core debugging commands with expected outputs
- Connection troubleshooting procedures

**aie-debug-generalized.md** skill provides:
- Systematic debugging methodology
- Register analysis and interpretation
- Phase-by-phase problem investigation
- Root cause mapping to code locations

---