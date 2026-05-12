---
name: aie-debug-generalized
description: Systematic AIE debugging methodology for AI agents. Provides pattern recognition and root cause analysis for AIE applications using hardware register analysis to map back to specific code issues.
---

# Systematic AIE Hardware Debugging for AI Agents

## Purpose: Transform Hardware Evidence Into Actionable Code Fixes

After AIE deployment fails or hangs, use systematic hardware register analysis to:
1. **Identify failure patterns** in hardware state
2. **Trace root cause** back through runtime execution flow
3. **Provide specific fixes** with file/line number precision
4. **Verify solution** with concrete evidence

**Not a command reference** - this is investigative methodology for complex AIE debugging.

## Prerequisites Setup

Before starting investigation:
```bash
# Environment setup (VEK280 example)
export AIEDBG_PROXY_HOST=muscaria18  # Farm host from setup
export AIEDBG_PROXY_PORT=15555
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10
export AIE_GEN=2

cd /path/to/aiedbg

# Verify proxy connection
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json tile list
# Must see: "Using proxy: muscaria18:15555" before JSON output
```

## Systematic Investigation Protocol

### Phase 1: Hardware State Discovery

**1A: Get device architecture**
```bash
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json tile list
```

Extract and analyze:
- Total tile count and geometry (VEK280: 50x32 = 1600 tiles)
- Tile type distribution (shim/mem/aie per coordinate)
- AIE tile coordinate range (typically rows 3-10 for compute)

**1B: Survey all core states**
```bash
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json scan cores
```

**Critical pattern analysis:**
- Count cores by status: `"disabled"`, `"enabled"`, `"reset"`, `"exception"`
- Identify if failure is **uniform** (all same state) vs **scattered** (mixed states)
- Note any cores with non-zero program counters (indicates active execution)

### Phase 2: Register Pattern Investigation

**2A: Core status deep sampling**
Sample representative cores across different regions:
```bash
# Sample corners and center of AIE array
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 0 3 0x32004   # Top-left AIE
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 49 3 0x32004  # Top-right AIE
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 25 5 0x32004  # Center AIE
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 0 10 0x32004  # Bottom-left AIE
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 49 10 0x32004 # Bottom-right AIE
```

**2B: Extended register investigation**
The tool currently provides generic register read capability. Additional AIE registers can be investigated based on specific failure symptoms, but register addresses must be determined from AIE hardware documentation or runtime analysis.

**2C: Memory state inspection**
Check initial memory words for evidence of initialization:
```bash
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read 0 3 0x0 8    # First 8 words
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read 25 5 0x0 8   # Center tile memory
```

### Phase 3: Pattern Recognition and Root Cause Analysis

**Methodology: Map register combinations to execution flow failures**

#### Pattern Class 1: Pre-Execution Failures
**Signature:** All cores show `0x32004 = 2` (reset state) + `0x340C0 = 0` (no events)

**CRITICAL NOTE:** This pattern is also the healthy post-execution state for successfully completed AIE applications. The cores show `0x32004 = 2` both when they never started AND when they completed successfully and were reset to clean state.

**Investigation path:**
1. Check if graph.run() was called in host application
2. Verify AIE runtime initialization sequence
3. Look for early exit conditions in deployment
4. **Check UART output** - successful execution shows "Test Passed"
5. **Monitor application completion** - failure cases may hang at gr.wait()

**Likely root causes:**
- Missing `graph.run()` call in host application
- Runtime initialization failure before core enable
- XAIE driver initialization problems

**Code locations to investigate:**
- Host application: Look for graph instantiation and run() call
- Check error handling in runtime startup sequence

**Distinguishing from successful completion:**
- **Failed execution**: No UART "Test Passed", application hangs
- **Successful execution**: UART "Test Passed", application completes normally

#### Pattern Class 2: Enable Broadcast Failures
**Signature:** All cores `0x32004 = 2` + `0x340C0 = [non-zero event ID]` + memory initialized

**Investigation path:**
1. Enable event was configured but broadcast failed
2. Check enable event generation and propagation
3. Verify tile enable transaction completion

**Investigation approach:**
1. Verify all cores show identical patterns (systematic failure)
2. Check memory initialization to confirm runtime reached core enable phase
3. Look for specific error patterns in core status bit combinations

**Root cause analysis:**
- Runtime initialization reached enable phase but cores failed to activate
- Possible hardware transaction timeout or configuration error
- Systematic failure across tile array indicates software-level issue

#### Pattern Class 3: Individual Tile Enable Failures
**Signature:** Mixed core states, some `0x32004 = 0` (enabled), others `0x32004 = 2` (reset)

**Investigation methodology:**
1. Identify spatial pattern of failed tiles
2. Check for systematic issues (specific rows/columns)
3. Investigate per-tile enable transaction logs

**Advanced analysis:**
```bash
# Sample systematic pattern - check if specific columns fail
for col in 0 5 10 15 20 25 30 35 40 45; do
  export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read $col 5 0x32004
done
```

#### Pattern Class 4: Runtime Execution Failures
**Signature:** Cores enabled (`0x32004 = 0`) but execution stalled

**Investigation path:**
1. Check program counter values for execution progress
2. Look for memory exceptions or access violations
3. Analyze instruction execution state

**Execution state analysis:**
```bash
# Check core status across array for execution indicators
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 0 3 0x32004
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 25 5 0x32004

# Check program counter to detect infinite loops
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read [stuck_col] [stuck_row] 0x340D0  # Program Counter
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read [stuck_col] [stuck_row] 0x340C0  # Enable events

# Memory pattern analysis for execution evidence
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read [stuck_col] [stuck_row] 0x0 16
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read [stuck_col] [stuck_row] 0x10 16

# Examine core status flags for execution hints
# Use core_status.py decode to identify: Enable, Reset, Memory_Stall, Lock_Stall, etc.
```

### Phase 4: Root Cause Validation and Solution

**4A: Hypothesis testing based on aiedbg evidence**
Form specific hypothesis from hardware register analysis:

Example hypothesis formation from aiedbg patterns:
- **Pattern**: Single core enabled (`0x32004 = 1`), others reset (`0x32004 = 2`)
  - **Hypothesis**: Individual core stuck in execution loop
  - **Test**: Check program counter advancement and memory evidence

- **Pattern**: All cores reset + no enable events (`0x340C0 = 0`)
  - **Hypothesis**: Pre-execution failure (graph never started)
  - **Test**: Check memory initialization and UART output

- **Pattern**: Cores enabled + stall flags (`0x32004 = stall_bits`)
  - **Hypothesis**: Resource contention or memory access violation
  - **Test**: Examine specific stall types and resource usage

**4B: Code investigation methodology**
After aiedbg identifies the failure pattern, systematically examine source code:

```bash
# 1. Identify affected tile coordinates from scan
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json scan cores

# 2. Gather execution evidence for hypothesis
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read [col] [row] 0x32004  # Core status
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read [col] [row] 0x340D0  # Program counter
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read [col] [row] 0x0 16    # Memory patterns

# 3. Map hardware evidence to software location
```

**Code examination priorities based on aiedbg patterns:**

1. **Single core enabled + PC=0 + memory initialized** →
   - **Look for**: Infinite loops in AIE kernel functions
   - **Files**: `*.cc` kernel implementations
   - **Search for**: `while(1)`, `for(;;)`, uncontrolled loop conditions

2. **All cores reset + no memory patterns** →
   - **Look for**: Missing `graph.run()` or initialization failures
   - **Files**: Host application (main.cpp, graph.cpp)
   - **Search for**: Graph instantiation, run() calls, error handling

3. **Mixed core states + spatial patterns** →
   - **Look for**: Resource configuration errors, tile mapping issues
   - **Files**: Graph configuration, runtime initialization
   - **Search for**: Tile allocation, resource binding

**4C: Solution verification protocol**
Always provide concrete verification steps:
```bash
# 1. Re-run systematic scan to confirm pattern change
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json scan cores

# 2. Check specific register values that should change
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read [col] [row] 0x32004

# 3. Validate end-to-end application behavior
# Expected: All cores show core_status_reg: 2 (completed state)
# Expected: Application completes with normal output
```

## Advanced Debugging Techniques

### Spatial Analysis for Systematic Failures
```bash
# Row-wise analysis for systematic patterns
for row in 3 4 5 6 7 8 9 10; do
  echo "=== Row $row ==="
  for col in 0 10 20 30 40; do
    export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read $col $row 0x32004
  done
done
```

### Temporal Analysis for Transient Issues
```bash
# Multiple samples over time to catch transient states
for i in {1..5}; do
  echo "=== Sample $i ==="
  export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 25 5 0x32004
  export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json reg read 25 5 0x340D0  # PC
  sleep 2
done
```

### Memory Pattern Analysis
```bash
# Look for memory initialization patterns that indicate execution stage
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read 25 5 0x0 32    # First 32 words (max 256 per request)
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read 25 5 0x100 32  # Different memory region

# Check for non-zero patterns indicating runtime initialization
export AIEDBG_PROXY_HOST=muscaria18 && export AIEDBG_PROXY_PORT=15555 && python3 -m aiedbg --json mem read 0 3 0x0 16     # Compare across cores
```

## Success Criteria

A complete debugging session must deliver:

1. **Specific failure classification** (pre-execution, enable failure, runtime stall, etc.)
2. **Hardware evidence pattern** linking register states to software execution flow
3. **Actionable fix** with specific file names and line numbers to modify
4. **Verification protocol** to confirm fix effectiveness
5. **Root cause explanation** showing how hardware state maps to software issue

**Example successful output:**
```
DIAGNOSIS: Core enable broadcast failure
PATTERN: All 1600 cores stuck in reset (0x32004=2), enable events configured (0x340C0≠0) but not triggered
ROOT CAUSE: Enable event broadcast was configured but generation failed
FIX LOCATION: aeg_runtime_api.cpp:189 - check broadcast_enable_cores() return status
VERIFICATION: After fix, expect all cores 0x32004=0 and successful graph execution
EVIDENCE: Enable event ID 0x25 configured across all tiles but generator register 0x340B4 shows 0 (not triggered)
```

## Current Tool Capabilities

**Fully Implemented:**
- **Core status analysis** - 0x32004 register with 20+ decoded flags (Enable, Reset, Memory_Stall, Lock_Stall, etc.)
- **Device geometry** - Tile enumeration and type classification (shim/mem/aie)
- **Generic register access** - Read/write any register address via tile coordinates
- **Memory inspection** - Read tile memory (max 256 words per request)
- **VEK280 support** - Verified 11 rows x 38 columns geometry

**Future Planned Features:**
- `scan locks` - Automated lock state analysis across tile array
- `scan dma` - DMA channel status and transfer debugging
- `backtrace` - ELF symbol resolution with source line mapping
- Performance counter configuration and analysis

**Current Focus:** Use existing core status analysis (0x32004) and memory inspection to systematically diagnose AIE runtime failures.

## Implementation Notes

- **Always start with broad survey** (`scan cores`) before detailed register analysis
- **Sample multiple cores** to distinguish systematic vs isolated failures
- **Cross-reference core status bit combinations** rather than interpreting single values
- **Use memory patterns** to validate runtime execution stages
- **Map hardware evidence back to software execution flow** for precise code targeting
- **Provide verification steps** to confirm diagnosis accuracy
- **Use spatial/temporal analysis** for complex failure patterns