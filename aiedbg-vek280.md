---
name: aiedbg-vek280
description: Use when AIE applications fail, hang, or show unexpected behavior on VEK280 hardware - transforms register patterns into specific code fixes
---

# AIE Hardware Debugging with aiedbg

## Overview

Transform hardware register evidence into actionable code fixes for failed AIE applications.

**Core principle:** Map hardware state patterns to software execution flow failures for precise diagnosis.

## Quick Reference

### Setup
```bash
cd /path/to/aiedbg && python3 -m pip install --user .
python3 -m aiedbg --json tile list  # Verify connection
```

### Core Commands
| Command | Purpose |
|---------|---------|
| `python3 -m aiedbg --json scan cores` | Survey all core states (start here) |
| `python3 -m aiedbg --json reg read <col> <row> 0x32004` | Core status register |
| `python3 -m aiedbg --json reg read <col> <row> 0x340D0` | Program counter |
| `python3 -m aiedbg --json mem read <col> <row> 0x0 16` | Memory inspection |

## Investigation Workflow

### Step 1: Core State Survey
```bash
python3 -m aiedbg --json scan cores
```

**Analyze patterns:**
- Count by status: `disabled`, `enabled`, `reset`, `exception`
- Uniform failure (all same) vs scattered (mixed states)
- Non-zero program counters = active execution

### Step 2: Sample Key Registers
```bash
# Sample array corners/center for status patterns
python3 -m aiedbg --json reg read 0 3 0x32004    # Top-left
python3 -m aiedbg --json reg read 25 5 0x32004   # Center
python3 -m aiedbg --json reg read 49 10 0x32004  # Bottom-right

# Check memory initialization
python3 -m aiedbg --json mem read 25 5 0x0 8
```

### Step 3: Hardware State Analysis

**Systematic interpretation of register patterns:**

| Core Status (0x32004) | Enable Events (0x340C0) | Memory State | Execution Stage |
|------------------------|--------------------------|--------------|-----------------|
| `= 2` (reset) | `= 0` | Uninitialized | Pre-execution or post-completion |
| `= 2` (reset) | `≠ 0` | Initialized | Enable phase failure |
| `= 0` (enabled) | `≠ 0` | Initialized | Runtime execution |
| Mixed values | Any | Any | Spatial/temporal failure |

**Deterministic analysis questions:**

1. **State uniformity:** All cores identical pattern vs mixed states?
2. **Memory evidence:** Are tile memories initialized (non-zero patterns)?
3. **Execution evidence:** UART output present? Application completion status?
4. **Spatial pattern:** Failure concentrated in specific rows/columns/regions?
5. **Program counter:** Static (stuck) vs advancing (active execution)?

**CRITICAL:** Always correlate hardware state with external evidence:
- UART output: "Test Passed" indicates successful completion
- Application behavior: Normal exit vs hang at `gr.wait()`
- Memory patterns: Non-zero indicates runtime reached tile initialization

### Step 4: Detailed Investigation

**For runtime stalls (cores enabled but stuck):**
```bash
# Check program counter for infinite loops
python3 -m aiedbg --json reg read $col $row 0x340D0
python3 -m aiedbg --json reg read $col $row 0x340C0

# Memory pattern analysis
python3 -m aiedbg --json mem read $col $row 0x0 16
```

**For spatial analysis (mixed states):**
```bash
# Check if specific columns/rows fail systematically
for col in 0 10 20 30 40; do
  python3 -m aiedbg --json reg read $col 5 0x32004
done
```

## Code Investigation

**Systematic mapping from hardware evidence to code analysis:**

```dot
digraph investigation_flow {
    "Hardware State" [shape=doublecircle];
    "Execution Stage?" [shape=diamond];
    "State Distribution?" [shape=diamond];
    "Memory Patterns?" [shape=diamond];
    "Check Host App" [shape=box];
    "Check Runtime Init" [shape=box];
    "Check AIE Kernels" [shape=box];
    "Check Graph Config" [shape=box];

    "Hardware State" -> "Execution Stage?";
    "Execution Stage?" -> "Memory Patterns?" [label="pre-execution\n(0x32004=2, 0x340C0=0)"];
    "Execution Stage?" -> "Check Runtime Init" [label="enable phase\n(0x32004=2, 0x340C0≠0)"];
    "Execution Stage?" -> "Check AIE Kernels" [label="runtime\n(0x32004=0)"];
    "Execution Stage?" -> "State Distribution?" [label="mixed states"];

    "Memory Patterns?" -> "Check Host App" [label="uninitialized"];
    "Memory Patterns?" -> "Check Runtime Init" [label="initialized"];
    "State Distribution?" -> "Check Graph Config" [label="spatial pattern"];
}
```

**Investigation targets by execution stage:**

| Execution Stage | Memory Evidence | Investigation Target | Files to Examine |
|----------------|-----------------|---------------------|------------------|
| Pre-execution | Uninitialized | Host application | `main.cpp`, `graph.cpp` - look for `graph.run()` calls |
| Pre-execution | Initialized | Runtime failure | Check error handling after initialization |
| Enable phase | Initialized | Enable broadcast | Runtime API - `broadcast_enable_cores()` |
| Runtime | Any | Kernel execution | `*.cc` files - infinite loops, memory access |
| Mixed states | Any | Configuration | Graph definition - tile allocation |

## Verification Protocol

```bash
# 1. Confirm pattern change after fix
python3 -m aiedbg --json scan cores

# 2. Check specific registers
python3 -m aiedbg --json reg read $col $row 0x32004

# 3. Expected: All cores `core_status_reg: 2` + normal app completion
```

## Advanced Techniques

**Spatial analysis (systematic failures):**
```bash
for row in 3 4 5 6 7; do
  for col in 0 10 20 30 40; do
    python3 -m aiedbg --json reg read $col $row 0x32004
  done
done
```

**Temporal analysis (transient issues):**
```bash
# Sample over time to catch transient states
for i in {1..3}; do
  python3 -m aiedbg --json reg read 25 5 0x32004
  sleep 2
done
```

## Success Criteria

Complete debugging session delivers:
1. Specific failure pattern classification
2. Hardware evidence linking registers to software execution
3. **Actionable fix** with file:line precision
4. Verification protocol
5. Root cause explanation

**Example output:**
```
DIAGNOSIS: Core enable broadcast failure
PATTERN: All cores reset (0x32004=2), events configured (0x340C0≠0) but not triggered
FIX: aeg_runtime_api.cpp:189 - check broadcast_enable_cores() return status
VERIFY: Expect all cores 0x32004=0 after fix
```

## Tool Capabilities

**Available now:**
- Core status analysis (0x32004 register with 20+ flags)
- Device geometry and tile enumeration
- Generic register/memory access
- VEK280 support (11x38 geometry)

**Future features:** `scan locks`, `scan dma`, `backtrace` with ELF symbols

## Common Mistakes

- Skipping broad `scan cores` survey before detailed analysis
- Interpreting single register values instead of patterns across cores
- Missing UART output distinction between failed and successful execution
- Not providing concrete verification steps after proposed fixes