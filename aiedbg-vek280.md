---
name: aiedbg-vek280
description: Use when debugging AIE applications that show unexpected behavior, wrong output, hangs, crashes, intermittent failures, performance issues, or complex multi-tile problems. Systematic hardware analysis followed by automated code inspection to find root causes.
---

# AIE Hardware Debugging for VEK280

## Overview

Comprehensive debugging of AIE applications using hardware register inspection and systematic failure analysis **followed by automatic code inspection to identify root causes**. When AIE applications exhibit any form of malfunction, use this structured approach to move from hardware symptoms to software root causes.

**Core principle**: Progress from array-wide overview to system-level analysis to tile-specific diagnosis, then **automatically transition to code inspection** to find the exact root cause in the kernel implementation.

## When to Use

Use when you encounter:
- **Wrong output**: Results don't match expected values or baseline
- **Intermittent failures**: Application works sometimes, fails randomly (race conditions)
- **Multi-tile failures**: Some tiles work, others fail in pipeline/cascade configurations
- **Application hangs**: Host code completes but no UART output or infinite wait
- **Performance degradation**: Application completes but much slower than baseline
- **Memory corruption**: Garbage output values, different wrong results per run
- **Graph topology issues**: Adding/modifying graph connections causes selective failures
- **Stream interface problems**: Data flow stalls between tiles or memory
- **Crash/exception**: Application terminates unexpectedly or with errors
- **Complex debugging**: Simple register reads don't reveal root cause

**Prerequisites**:
- AIE application deployed via `aiedbg-deploy` and debug server accessible via TCP
- Understanding of your graph topology and expected data flow patterns
- Baseline performance/output data for comparison when available

## Connection Setup

**Always use `--json` flag** for machine-readable output suitable for analysis.

### Method 1: TCP Proxy (Preferred - simpler setup)
```bash
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10

# Test connection
aiedbg --json tile list

# Visualization commands with proper alignment
aiedbg show cores                             # Core status grid (5s refresh)
aiedbg show dmaevent                         # DMA event status grid (5s refresh)
aiedbg show dmastatus                        # DMA register status grid (5s refresh)
```

### Method 2: XSDB/JTAG (Alternative when TCP proxy unavailable)
**Use this method when TCP proxy is not available or for systematic debugging.**

```bash
# Environment setup (required for every session)
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh

# Find your specific board's farm host using cluster-ping
/proj/systest/bin/cluster-ping vek280
# Example output shows vek280-4 is on muscaria18

# Set environment variables for the specific board
export AIEDBG_TARGET=xsdb://muscaria18:3121  # Use your board's farm host

# Test connection
aiedbg -d vek280 tile list

# Visualization commands with proper alignment
aiedbg -d vek280 show cores                  # Core status grid (5s refresh)
aiedbg -d vek280 show dmaevent              # DMA event status grid (5s refresh)
aiedbg -d vek280 show dmastatus             # DMA register status grid (5s refresh)
```

**Connection Method Notes:**
- **Method 1 (TCP)** automatically uses the correct board when proxy is configured
- **Method 2 (XSDB)** requires finding the correct farm host for your specific board
- Both methods provide identical functionality and output alignment
- Headers will show connection type: `baremetal://HOST:15555` (TCP) or `xsdb://HOST:3121` (XSDB)

**Troubleshooting Connection Issues:**

*If Method 1 (TCP) fails:*
```bash
# Test proxy connectivity
nc -vz $AIEDBG_PROXY_HOST 15555

# Check if board has debug server running
nc -vz 10.10.70.10 5555

# Fall back to Method 2 (XSDB)
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_TARGET=xsdb://muscaria18:3121
aiedbg -d vek280 tile list
```

*If Method 2 (XSDB) fails:*
```bash
# Verify Vitis settings are sourced
which xsdb  # Should return a path like /proj/.../Vitis/bin/xsdb

# Check board availability and find correct farm host
/proj/systest/bin/cluster-ping vek280

# Use explicit connection flags if environment variables fail
aiedbg -t xsdb://muscaria18:3121 -d vek280 tile list

# If "xsdb not found" error:
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export PATH="/proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/bin:$PATH"
```

## Quick Reference

### Core Commands (Method 2: XSDB)
| Command | Purpose | Example |
|---------|---------|---------|
| `tile list` | Get array geometry and tile types | `aiedbg -t xsdb://muscaria18:3121 -d vek280 --json tile list` |
| `scan cores` | Survey all AIE core states | `aiedbg -t xsdb://muscaria18:3121 -d vek280 --json scan cores` |
| `reg read COL ROW ADDR` | Read tile-relative register | `aiedbg -t xsdb://muscaria18:3121 -d vek280 --json reg read 0 3 0x32004` |
| `reg read-mmio ADDR` | Read via full MMIO address | `aiedbg -t xsdb://muscaria18:3121 -d vek280 --json reg read-mmio 0x20000332004` |
| `mem read COL ROW ADDR N` | Read N words from tile memory | `aiedbg -t xsdb://muscaria18:3121 -d vek280 --json mem read 0 3 0x0 16` |

**Using the wrapper alias (recommended):**
| Command | Purpose | Example |
|---------|---------|---------|
| `tile list` | Get array geometry and tile types | `aiedbg-xsdb --json tile list` |
| `scan cores` | Survey all AIE core states | `aiedbg-xsdb --json scan cores` |
| `reg read COL ROW ADDR` | Read tile-relative register | `aiedbg-xsdb --json reg read 0 3 0x32004` |

### Call Stack Debugging Commands
| Command | Purpose | Example |
|---------|---------|---------|
| `callstack COL ROW` | Enhanced GDB-style callstack | `aiedbg -d vek280 callstack 4 1 --work-dir Work/` |
| `advanced-callstack tiles` | List debug artifacts | `aiedbg -d vek280 advanced-callstack tiles --work-dir Work/` |
| `advanced-callstack layers` | L4→L1 hierarchical analysis | `aiedbg -d vek280 advanced-callstack layers 4 1 --work-dir Work/` |
| `advanced-callstack backtrace` | Stream-aware callstack | `aiedbg -d vek280 advanced-callstack backtrace 4 1 --work-dir Work/` |

### Advanced Commands for Complex Analysis
| Command Type | Purpose | Key Registers | Use Case |
|--------------|---------|---------------|----------|
| Stream debugging | Inter-tile communication analysis | `0x3F000-0x3F004` (memory tiles) | Data flow stalls |
| DMA analysis | Memory transfer status | `0x1D164`, `0x1D264` (memory tiles) | Performance issues |
| Lock debugging | Synchronization analysis | `0x1F000-0x1F07C` | Deadlocks, race conditions |
| Event analysis | Exception/error tracking | `0x34000`, `0x34010` | Crash investigation |
| Performance profiling | Timing analysis | Custom via repeated scans | Bottleneck identification |

## Systematic Debugging Process

### Phase 1: Initial State Assessment

**Start every debugging session with comprehensive array analysis:**

```bash
# Environment setup (required)
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_XSDB_FLAGS="-t xsdb://muscaria18:3121 -d vek280"
alias aiedbg-xsdb='aiedbg $AIEDBG_XSDB_FLAGS'

# 1. Get device geometry (VEK280: 38 cols × 11 rows, AIE in rows 3-10)
aiedbg-xsdb --json tile list

# 2. Survey all AIE core states
aiedbg-xsdb --json scan cores

# 3. Capture baseline state for comparison
aiedbg-xsdb --json scan cores > baseline_cores_$(date +%s).json
```

**Advanced Pattern Analysis**: Count cores by `state` field and look for topology patterns:
- **All reset/disabled** → Host/runtime issue (app never started)
- **Mix of reset/enabled** → Partial initialization (graph topology issue)
- **All enabled but wrong output** → Kernel logic or data flow issue
- **Some error_halt/debug_halt** → Exception in specific tiles
- **Intermittent state changes** → Timing/race condition (run multiple captures)

**Spatial Pattern Recognition**:
- **Uniform across array** = system-wide issue (host, clocks, broadcast enable)
- **Row/column pattern** = interface or routing issue
- **Cascade/pipeline pattern** = data dependency failure propagation
- **Isolated cluster** = local resource contention or kernel bugs
- **Random scatter** = timing-dependent race conditions

**For intermittent failures, capture multiple snapshots:**
```bash
# Capture 5 snapshots over 10 seconds to detect timing patterns
for i in {1..5}; do
  python3 -m aiedbg --json scan cores > cores_snapshot_$i.json
  sleep 2
done
```

### Phase 2: System-Level Analysis

**Before diving into individual tiles, analyze system-level patterns and dependencies:**

#### Multi-Tile Pipeline Analysis
For applications with cascaded or pipeline topologies, analyze data flow systematically:

```bash
# Check stream switch configuration for data routing (memory tiles)
for col in {0..37}; do
  python3 -m aiedbg --json reg read $col 1 0x3F000  # Master config
  python3 -m aiedbg --json reg read $col 1 0x3F004  # Slave config
  python3 -m aiedbg --json reg read $col 2 0x3F000  # Memory tile 2 master
  python3 -m aiedbg --json reg read $col 2 0x3F004  # Memory tile 2 slave
done

# Check DMA status for memory transfers
for col in {0..37}; do
  python3 -m aiedbg --json reg read $col 1 0x1D164  # DMA 0 status
  python3 -m aiedbg --json reg read $col 1 0x1D264  # DMA 1 status
done
```

#### Performance and Timing Analysis
For performance issues or timing-dependent failures:

```bash
# Capture execution state over time to identify bottlenecks
for timestamp in {1..10}; do
  echo "=== Timestamp $timestamp ===" >> execution_timeline.log
  python3 -m aiedbg --json scan cores >> execution_timeline.log

  # Sample key tiles' program counters
  python3 -m aiedbg --json reg read 0 3 0x340104 >> execution_timeline.log
  python3 -m aiedbg --json reg read 1 4 0x340104 >> execution_timeline.log
  python3 -m aiedbg --json reg read 2 5 0x340104 >> execution_timeline.log

  sleep 1
done
```

#### Lock and Synchronization Analysis
For deadlocks or race conditions:

```bash
# Check lock states across multiple tiles for deadlock patterns
for col in {0..5}; do  # Sample key columns
  for row in {3..6}; do  # Sample key rows
    echo "=== Tile ($col,$row) Locks ==="
    # Check first 4 locks (addresses 0x1F000, 0x1F004, 0x1F008, 0x1F00C)
    for lock in {0..3}; do
      addr=$((0x1F000 + lock * 4))
      python3 -m aiedbg --json reg read $col $row $addr
    done
  done
done
```

### Phase 3: Core Execution Analysis

**For representative tiles showing issues, check core execution state:**

| Register | Address | Purpose | Healthy Value |
|----------|---------|---------|---------------|
| Core status | `0x32004` | Enable/reset/done/stall flags | `0x00100002` (enabled post-run) |
| Program counter | `0x340104` | Current instruction address | Advancing or at completion point |
| Stack pointer | `0x340108` | Stack state | Within valid range |
| Core control | `0x32000` | Enable/disable control | `0x00000001` (enabled) |

```bash
# Check execution state for specific tile
python3 -m aiedbg --json reg read [COL] [ROW] 0x32004   # Core status
python3 -m aiedbg --json reg read [COL] [ROW] 0x340104  # Program counter
python3 -m aiedbg --json reg read [COL] [ROW] 0x340108  # Stack pointer
python3 -m aiedbg --json reg read [COL] [ROW] 0x32000   # Core control
```

**Advanced PC Analysis**:
- **PC = 0** → Core hasn't started execution (check initialization)
- **PC stuck at same value** → Infinite loop or hang (check for stall conditions)
- **PC advancing normally** → Core is running (check if in correct execution path)
- **PC jumping erratically** → Possible stack corruption or exception handling
- **PC outside expected range** → Program memory corruption

**For timing analysis, monitor PC progression:**
```bash
# Monitor PC changes over time for specific problematic tile
for i in {1..20}; do
  echo "Sample $i: $(date)"
  python3 -m aiedbg --json reg read [COL] [ROW] 0x340104  # Use coordinates of failing tile
  sleep 0.5
done
```

### Phase 4: Memory and Data Analysis

**Check both program and data memory for evidence of execution and data integrity:**

#### Basic Memory Inspection
```bash
# Data memory (input/output data)
python3 -m aiedbg --json mem read [COL] [ROW] 0x0 16        # Start of data memory
python3 -m aiedbg --json mem read [COL] [ROW] 0x1000 16     # Mid-range data
python3 -m aiedbg --json mem read [COL] [ROW] 0x7F00 16     # End of data memory range

# Program memory (kernel instructions)
python3 -m aiedbg --json mem read [COL] [ROW] 0x20000 16    # Start of program memory
```

#### Advanced Memory Corruption Detection
For garbage output or inconsistent results across runs:

```bash
# Systematic memory integrity check across tile boundaries
for col in {0..3}; do  # Check first 4 columns
  for row in {3..6}; do  # Check AIE rows
    echo "=== Tile ($col,$row) Memory Profile ==="

    # Check data buffer boundaries for overflow
    python3 -m aiedbg --json mem read $col $row 0x0 4     # Start
    python3 -m aiedbg --json mem read $col $row 0x1000 4  # Mid
    python3 -m aiedbg --json mem read $col $row 0x7FF0 4  # Near end

    # Look for corruption patterns (repeated values, obvious garbage)
    # Compare against expected data patterns for your application
  done
done

# Check for memory access violations
python3 -m aiedbg --json reg read [COL] [ROW] 0x34008  # Memory protection status
python3 -m aiedbg --json reg read [COL] [ROW] 0x3400C  # Access violation address
```

#### Cross-Tile Data Consistency
For multi-tile applications, verify data integrity across tile boundaries:

```bash
# Compare output data between connected tiles to detect propagation failures
echo "=== Data Consistency Check ==="

# Tile A output buffer
python3 -m aiedbg --json mem read [COL_A] [ROW_A] 0x2000 16 > tile_A_output.json

# Tile B input buffer (should match tile A output for pipeline)
python3 -m aiedbg --json mem read [COL_B] [ROW_B] 0x0 16 > tile_B_input.json

# Manual comparison or script to verify data matches expected flow
```

**Advanced Data Pattern Analysis**:
- **All zeros in data memory** → Input data never loaded
- **Input data present, output zeros** → Kernel didn't run/complete
- **Partial output data** → Kernel ran but stopped early or crashed
- **Garbage in program memory** → Kernel binary wasn't loaded properly
- **Different garbage per run** → Memory corruption, race condition, or uninitialized data
- **Pattern corruption** → Buffer overflow, incorrect indexing, or address calculation errors
- **Cross-tile data mismatch** → Stream interface problems or routing errors

### Phase 5: Exception Analysis

```bash
# Event status (error events, completion events)
python3 -m aiedbg --json reg read [COL] [ROW] 0x34000      # Event status
python3 -m aiedbg --json reg read [COL] [ROW] 0x34010      # Interrupt status

# Check for specific exception types
python3 -m aiedbg --json reg read [COL] [ROW] 0x34018      # Exception mask
python3 -m aiedbg --json reg read [COL] [ROW] 0x34020      # Exception pending
```

### Phase 6: AUTOMATIC CODE INSPECTION TRANSITION

**CRITICAL: After completing hardware analysis (Phases 1-5), automatically proceed to code inspection to find the root cause. Do NOT stop at hardware findings.**

```dot
digraph automatic_transition {
    "Hardware Analysis Complete" [shape=doublecircle];
    "Identify Failing Tiles" [shape=box];
    "Find Kernel Source" [shape=box];
    "Analyze Input Data Patterns" [shape=box];
    "Inspect Code Logic" [shape=box];
    "Match Hardware Evidence to Code" [shape=box];
    "Identify Root Cause" [shape=box];

    "Hardware Analysis Complete" -> "Identify Failing Tiles";
    "Identify Failing Tiles" -> "Find Kernel Source";
    "Find Kernel Source" -> "Analyze Input Data Patterns";
    "Analyze Input Data Patterns" -> "Inspect Code Logic";
    "Inspect Code Logic" -> "Match Hardware Evidence to Code";
    "Match Hardware Evidence to Code" -> "Identify Root Cause";
}
```

#### Step 1: Identify Specific Failing Tiles
From hardware analysis, determine which tile(s) are experiencing issues:
- **error_halt tiles**: PC=1 or low values indicate immediate crash
- **enabled but not progressing**: PC stuck indicates hang/infinite loop
- **wrong output tiles**: Completed but produced incorrect results

#### Step 2: Find and Examine Kernel Source Code
**ALWAYS examine the actual kernel implementation**:

```bash
# Find kernel source files in the project
find . -name "*.cc" -o -name "*.cpp" -type f | grep -E "(kernel|testkernel)"
```

**Read the kernel source for failing tiles** to understand:
- What operations happen at the beginning of execution
- Conditional code paths that might be triggered
- Memory access patterns
- Input data dependencies
- Potential exception sources

#### Step 3: Analyze Input Data Patterns
**Match hardware memory findings to expected input**:
- Check what input values are being processed by failing tiles
- Compare input patterns between working and failing tiles
- Identify if certain input values trigger specific code paths

#### Step 4: Match Hardware Evidence to Code Logic
**Correlate hardware findings with code behavior**:

| Hardware Evidence | Code Investigation |
|------------------|-------------------|
| PC = 1, exception status active | Look for immediate memory violations, division by zero, array access |
| PC stuck at same value | Look for infinite loops, blocked I/O, condition never met |
| Memory corruption patterns | Look for buffer overflows, incorrect indexing, pointer arithmetic |
| Cross-tile data mismatch | Look for stream interface code, data formatting issues |
| Specific tiles failing | Look for tile-specific initialization, data distribution logic |

#### Step 5: Inspect Code for Common Exception Sources
**Systematically check for typical causes**:

```bash
# Look for memory access violations
grep -n "volatile.*\*" *.cc *.cpp
grep -n "0x[0-9a-fA-F]" *.cc *.cpp  # Look for hardcoded addresses

# Look for array indexing
grep -n "\[.*\]" *.cc *.cpp

# Look for arithmetic operations that could cause exceptions
grep -n "/ \|%\|/=" *.cc *.cpp

# Look for conditional logic that might be triggered
grep -n "if.*>" *.cc *.cpp
grep -n "if.*<" *.cc *.cpp
```

#### Step 6: Connect Input Data to Code Paths
**For tiles processing specific input ranges**:
- Determine what input values each tile processes
- Check if failing tiles process input values that trigger problematic code paths
- Look for boundary conditions, special cases, or value-dependent logic

#### Step 7: Verify Root Cause
**Confirm the connection between hardware symptoms and code**:
- Verify the code path that would cause the observed hardware behavior
- Check if the input data would trigger the problematic code
- Ensure the timing matches (immediate crash vs progressive failure)


## Code Inspection Checklist

**After hardware analysis, ALWAYS complete these code inspection steps:**

- [ ] **Identify failing tiles** from hardware scan results
- [ ] **Find kernel source files** using find/grep commands
- [ ] **Read kernel implementation** for failing tiles
- [ ] **Check input data patterns** that failing tiles process
- [ ] **Look for exception sources** (memory violations, divisions, array access)
- [ ] **Match hardware symptoms to code behavior** using evidence table
- [ ] **Verify root cause** by confirming code path matches hardware evidence
- [ ] **Document complete chain** from symptoms → hardware → code → root cause

## Comprehensive Reporting Template

**Always structure debugging reports with this format:**

1. **Symptoms** — What behavior was observed
2. **System context** — Graph topology, input data, recent changes
3. **Analysis performed** — Which phases executed (1-5 + code inspection)
4. **Commands run** — Exact `aiedbg` commands with key outputs
5. **Pattern analysis** — Spatial/temporal patterns observed
6. **Key findings** — Register values, memory patterns, timing observations
7. **Code inspection results** — Source files examined, problematic code paths identified
8. **Root cause** — Complete chain from hardware evidence to software cause
9. **Verification plan** — How to confirm fix works
10. **Next actions** — Code changes needed

### Complete Example Report

> **Symptoms**: [Describe observed behavior - hang, crash, wrong output, etc.]
> **System context**: [Application type, platform, recent changes, input characteristics]
> **Analysis performed**: [List phases executed - Phase 1 (state survey), Phase 3 (core analysis), etc., plus code inspection]
> **Commands run**:
> - `scan cores` shows [pattern description - mixed states, isolated failures, etc.]
> - `reg read [COL] [ROW] [ADDR]` shows [key register findings]
> - `mem read [COL] [ROW] [ADDR] [N]` shows [memory pattern evidence]
> **Pattern analysis**: [Spatial/temporal pattern classification - isolated failure, cascade, timing-dependent]
> **Key findings**: [Specific hardware evidence - PC behavior, register states, memory patterns]
> **Code inspection results**:
> - Found [kernel source files and relevant functions]
> - [Specific code construct or logic that causes the issue]
> - [Input data patterns or conditions that trigger the problematic code path]
> - [Mechanism by which code behavior manifests in hardware state]
> **Root cause**: [Complete chain from symptoms to software cause - what code construct causes what hardware behavior]
> **Verification plan**: [How to confirm the fix resolves the issue - testing approach, baseline comparison]
> **Next actions**: [Specific code changes needed to resolve the root cause]

## Red Flags - STOP and Complete Code Inspection

- "Hardware analysis shows the issue..."
- "Found the failing tile, that's enough..."
- "The hardware evidence is clear..."
- "No need to look at code, it's obviously..."
- "The registers tell the whole story..."

**All of these indicate stopping before code inspection. Hardware analysis identifies WHERE the problem is, but code inspection finds WHY it happened.**

## VEK280-Specific Register Reference

**Critical AIE-ML addresses for VEK280:**
- `0x32000`: Core control register
- `0x32004`: Core status register (primary diagnostic)
- `0x32008`: Core stall status (performance analysis)
- `0x3200C`: Core debug status
- `0x340104`: Program counter (AIE-ML specific)
- `0x340108`: Stack pointer
- `0x34000`: Event status register
- `0x34010`: Interrupt status
- `0x34018`: Exception mask
- `0x34020`: Exception pending
- `0x34008`: Memory protection status
- `0x3400C`: Access violation address
- `0x1F000-0x1F07C`: Lock acquire/release values (locks 0-31)
- `0x3F000-0x3F004`: Stream switch master/slave config (memory tiles)
- `0x3F010`: Stream status (memory tiles)
- `0x3F014`: Stream error status (memory tiles)
- `0x1D164`, `0x1D264`: DMA 0/1 status registers (memory tiles)
- `0x1D168`, `0x1D268`: DMA 0/1 current address (memory tiles)
- `0x1D16C`, `0x1D26C`: DMA 0/1 remaining count (memory tiles)
- `0x1D180`, `0x1D280`: DMA 0/1 buffer levels (memory tiles)