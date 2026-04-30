---
name: aie-agent-setup
description: AI agent skill for complete aiedbg debugging setup - configures board environment, proxy connection, and provides baseline knowledge for systematic AIE debugging
---

# AIE Agent Debugging Setup - **AI/Agent Skill**

## Purpose

Complete setup and baseline knowledge for AI agents to debug AIE applications using aiedbg tools. Configures board-specific environment, establishes proxy connections, and provides success patterns for systematic debugging.

## When to Use

- Setting up AI agent for AIE debugging session
- Establishing baseline knowledge before debugging problems
- Configuring board-specific aiedbg environment
- Need reference patterns for successful vs failed applications

## Prerequisites

- Debug server deployed on target board (see PROCESS_CHANGES_AND_TESTING.md §B-§D)
- aiedbg installed with enhanced features: `python3 -m pip install --user ".[attach]"`
- Farm host access for TCP proxy setup

## Automated Setup

For complete automated setup and troubleshooting, use the setup script:

```bash
# Full setup (deploy board + proxy + testing)
./setup_ai_agent_debugging.sh

# Test current connections
./setup_ai_agent_debugging.sh --troubleshoot

# Recover from connection failures
./setup_ai_agent_debugging.sh --recover

# Custom board/farm configuration
./setup_ai_agent_debugging.sh vek280-4 muscaria18
```

**Script capabilities:**
- Complete board deployment with BOOT.BIN + customer ELF
- Persistent tmux proxy setup for reliable connections
- Systematic connection testing and diagnosis
- Automatic recovery from proxy and debug server failures
- Environment configuration for AI agents

---

## Board Configuration

Configure these environment variables for VEK280 debugging:

```bash
export AIEDBG_PROXY_HOST=chanterelle19   # Farm host with VEK280 access
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1               # Critical for AI operations
export BOARD_TYPE=VEK280                 # VEK280 AIE Gen2 board
export BOARD_IP=10.10.70.10              # VEK280 default IP
export AIE_GEN=2                         # AIE Generation 2
```

---

## Core AI Agent Commands

With environment configured, use these verified commands:

### Device Structure Discovery
```bash
cd /scratch/staff/sdas/aiedbg
python3 -m aiedbg --json tile list
```

### Core Status Analysis
```bash
python3 -m aiedbg --json scan cores
```

### Register Debugging
```bash
# Core status register (primary diagnostic)
python3 -m aiedbg --json reg read 0 3 0x32004

# Enable event configuration
python3 -m aiedbg --json reg read 0 3 0x340C0

# Sample multiple tiles for pattern analysis
python3 -m aiedbg --json reg read 1 2 0x32004
python3 -m aiedbg --json reg read 2 4 0x32004
```

### Memory Inspection
```bash
# Tile memory (up to 256 words per request)
python3 -m aiedbg --json mem read 0 3 0x0 16
```

**Success Indicator:** All commands should show `Using proxy: FARM_HOST:15555` in output.

---

## Success Baseline Knowledge

### ✅ Successful Application Pattern (POST-EXECUTION)

**Expected State After Successful Testkernel Completion:**

```bash
# Full device scan - all AIE cores should show same pattern
python3 -m aiedbg --json scan cores
```

**Expected JSON Response Pattern (VEK280 example):**
```json
{
  "command": "scan cores",
  "cores": [
    {"col": 0, "row": 2, "state": "Reset", "core_status_reg": 2},
    {"col": 0, "row": 3, "state": "Reset", "core_status_reg": 2},
    {"col": 0, "row": 4, "state": "Reset", "core_status_reg": 2},
    {"col": 0, "row": 5, "state": "Reset", "core_status_reg": 2},
    {"col": 1, "row": 2, "state": "Reset", "core_status_reg": 2},
    {"col": 1, "row": 3, "state": "Reset", "core_status_reg": 2},
    {"col": 1, "row": 4, "state": "Reset", "core_status_reg": 2},
    {"col": 1, "row": 5, "state": "Reset", "core_status_reg": 2}
  ]
}
```

**Individual Register Verification:**
```bash
python3 -m aiedbg --json reg read 0 3 0x32004  # Returns: {"value": 2}
python3 -m aiedbg --json reg read 0 3 0x340C0  # Returns: {"value": 0}
```

### Register Decode Reference

| Register | Address | Success Value | State | Meaning |
|----------|---------|---------------|-------|---------|
| **Core Status** | 0x32004 | **2** | Reset=1, Enable=0 | **Clean post-execution reset** |
| **Enable Event** | 0x340C0 | **0** | No active events | **Graph properly ended** |
| **UART Output** | - | - | "Test Passed" | **Application succeeded** |

### Success Pattern Recognition

**✅ COMPLETE SUCCESS PATTERN:**
```
core_status_reg: 2 (ALL cores) + "Test Passed" UART output = APPLICATION WORKED
```

---

## AI Debugging Methodology

### 1. Baseline Comparison
- Compare current hardware state against success baseline above
- Look for deviations in core_status_reg values across tiles
- Correlate hardware state with application output (UART/console)

### 2. Active Investigation
- Use `python3 -m aiedbg` commands to investigate any deviations
- Sample multiple tiles to identify patterns vs isolated failures
- Follow systematic debugging in aie-debug-generalized.md skill

### 3. Root Cause Analysis
- Map hardware register states to software flow
- Identify specific code locations causing failures
- Provide actionable fixes with file/line numbers

### 4. Verification
- After implementing fixes, confirm return to clean baseline
- Re-run success pattern verification commands
- Validate both hardware state and application output

---

## Connection Troubleshooting

**If aiedbg commands fail with connection errors:**

See detailed troubleshooting procedures in **aie-debug-generalized.md skill §1.4**.

**Quick Recovery Steps:**
1. Test proxy: `nc -vz $AIEDBG_PROXY_HOST 15555`
2. If proxy fails: Restart tmux proxy session
3. If proxy works but aiedbg fails: Restart debug server with `AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board $BOARD_TYPE-4`

---

## Implementation Notes for AI Agents

- **Always use --json flag** for machine-readable output
- **Verify proxy connection** before long debugging sessions
- **Sample multiple cores** to distinguish patterns from isolated failures
- **Correlate hardware + software** state for complete diagnosis
- **Provide specific fixes** with file/line numbers, not generic advice
- **Use environment variables** for board-specific configuration
- **Reference baseline patterns** for systematic comparison
- **Follow systematic debugging skills** for complex investigations

---

## VEK280 Focus

This skill is focused on VEK280 (AIE Gen2) board debugging:

- VEK280 uses AIE Generation 2 architecture
- Default IP: 10.10.70.10 with chanterelle19 farm host
- Enhanced tile capabilities and register options
- 50x32 tile array configuration (1600 tiles typical)

After configuring environment and establishing baseline knowledge, use **aie-debug-generalized.md** skill for systematic debugging of specific problems.