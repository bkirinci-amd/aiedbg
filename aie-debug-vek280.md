---
name: aie-debug-vek280
description: Debug AIE applications stuck after configuration using systematic register analysis to identify exact software root cause down to specific code lines. Uses the aiedbg CLI methodology (see docs/aie-debug-framework/aiedbg-cli-spec.md).
---

# AIE Debug: Stuck After Configuration

## Purposerrig
Systematically debug AIE applications that are stuck after configuration (`con` command) by reading hardware registers via aiedbg and mapping values to specific software failures. Follows the CLI workflow in docs/aie-debug-framework/aiedbg-cli-spec.md to reach TCP :5555 on the board, read AIE/tile state, then map registers to code to discover root cause.

## When to Use
- AIE application completed configuration but appears hung/stuck after "con"
- Debug server reachable on port 5555 (baremetal TCP AIE debug)
- Need exact root cause and code location for fix

## Example Scenario
**VEK280-4 Debug Case:** AIE app on vek280-4 stuck after con. Debug server reachable at 10.10.70.10:5555 from farm. Farm host is muscaria18. Use python3 -m aiedbg to read AIE state and infer root cause from registers.

## Prerequisites
- Target board with debug server on port 5555
- aiedbg tool on farm host (typically `~/aiedbg`)
- SSH access to farm host
- Understanding of aiedbg syntax: `--json` and `-t`/`--target` go before subcommand, `--host` goes after subcommand

## Systematic Debugging Protocol

### Phase 0: Setup and Path Discovery

**Step 0.1: Discover aiedbg repository path on farm**
```bash
ssh FARM_HOST "test -d ~/aiedbg && echo ~/aiedbg || ls -d ~/*/aiedbg 2>/dev/null | head -1"
```
Use the printed directory as `REPO` in all subsequent commands. Do not assume laptop paths exist on farm.

**Step 0.2: Test connectivity**
```bash
ssh FARM_HOST "echo ok"
ssh FARM_HOST "ping -c 2 BOARD_IP"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --help"
```

### Phase 1: Hardware State Analysis

**Step 1: Basic connectivity and device scan**
```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP"
```

**Critical syntax note:** `--json` goes BEFORE subcommand, `--host` goes AFTER subcommand. Wrong order causes parser failures.

**Expected outputs:**
- Device structure (rows/cols, tile types)
- Core states: `"disabled"`, `"enabled"`, `"reset"`, etc.
- Core status register values

**Step 2: Analyze core scan pattern**
Look for:
- **All cores disabled**: `"state": "disabled"`, `"core_status_reg": 2`, `"flags": ["Reset"]`
- **Mixed states**: Some enabled, some disabled
- **All cores enabled**: `"state": "enabled"` (not the stuck case)

### Phase 2: Register Deep Dive

**Step 3: Core status register analysis (0x32004)**
Sample multiple cores across the array:
```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 6 3 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 25 5 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 4 4 0x32004"
```

**Register decode (based on aiedbg/core_status.py):**
- `value: 0` = Normal enabled state (Enable=1, Reset=0)
- `value: 2` = Stuck in reset (Enable=0, Reset=1)
- `value: 1` = Enabled but abnormal (Enable=1, Reset=0)

**Step 4: Check enable mechanism state**
```bash
# Core enable event configuration
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x340C0"
# Shim broadcast event generation
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 0 0x340B4"
# Program counter (should be 0 if never started)
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x340D0"
```

**Step 5: Memory content check**
```bash
# Check if program was loaded into core memory
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json mem --host BOARD_IP read 0 3 0x0 4"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json mem --host BOARD_IP read 4 4 0x0 4"
```

### Phase 3: Map Hardware to Software Root Cause

**Diagnostic Matrix:**

| Core Status Pattern | Enable Events | Memory Content | Root Cause | Code Location |
|-------------------|---------------|----------------|------------|---------------|
| All `status=2` (Reset) | All `0x340C0=0` | `mem[0]=0` | **`run()` never called** | Host app missing `graph.run()` |
| All `status=2` (Reset) | `0x340C0≠0` configured | `mem[0]≠0` | **Broadcast enable failed** | `aeg_runtime_api.cpp:149` |
| All `status=2` (Reset) | `0x340C0=0` | `mem[0]≠0` | **Direct enable failed** | `aeg_runtime_api.cpp:170` |
| Mixed status values | Varies | Varies | **Partial enable failure** | Transaction/driver issue |

### Phase 4: Systematic Root Cause Analysis

**Analysis Framework:** Use evidence to trace backward through software execution flow. Do not just pattern match - analyze what the hardware state tells you about the software execution path.

#### Step 4.1: Decode Hardware State
For each register/memory value, determine:
1. **What this value means** (use `aiedbg/core_status.py` and AIE documentation)
2. **What software actions would produce this state**
3. **What software actions would produce a DIFFERENT state**

#### Step 4.2: Map Hardware to Software Flow
Ask these questions systematically:

**Core Status Register Analysis:**
- `core_status_reg = 2` (Reset bit set): Core never left reset state
  - **Trace backward**: What should clear this? → `XAie_CoreEnable()` calls
  - **Where in code**: Look for enable calls in `aeg_runtime_api.cpp`
  - **Evidence needed**: Were enable calls attempted? Check enable event config

- `core_status_reg = 0` (Normal): Core was properly enabled
  - **Trace backward**: Enable sequence completed successfully
  - **Look for**: Why only some cores? Partial failure? Resource limits?

**Enable Event Configuration Analysis:**
- `0x340C0 = 0`: No enable events configured
  - **Implies**: Broadcast enable path not taken OR enable calls never reached
  - **Check**: Was `s_broadcast_enable_core` flag set? Direct enable path used?

- `0x340C0 ≠ 0`: Enable events configured
  - **Implies**: Broadcast enable attempted but failed at event generation
  - **Check**: Event generation register `0x340B4`, broadcast column config

**Memory Content Analysis:**
- `mem[0] = 0`: No program loaded
  - **Implies**: Configuration phase incomplete or program load failed
  - **Trace**: Configuration happens before enable - earlier failure point

- `mem[0] ≠ 0`: Program loaded successfully
  - **Implies**: Configuration completed, failure in enable phase
  - **Focus**: Enable mechanism investigation

#### Step 4.3: Hypothesis Formation
Based on evidence combination, form hypotheses about execution flow:

**Example Analysis Process:**
```
Evidence: All cores status=2, enable events=0, memory=0
Analysis:
- Cores never left reset (status=2)
- No broadcast enable setup (events=0)
- No program loaded (memory=0)
Hypothesis: Configuration phase failed early OR run() never called
Next: Check if device initialization succeeded, look for configuration errors
```

**Evidence: All cores status=2, enable events=0, memory≠0**
```
Analysis:
- Program loaded successfully (memory≠0) → configuration phase worked
- Cores stuck in reset (status=2) → enable phase failed
- No enable events (events=0) → broadcast path not attempted
Hypothesis: run() never called OR direct enable path failed
Next: Check if run() was called, examine XAie_CoreEnable() return codes
```

#### Step 4.4: Common Patterns (Examples, Not Exhaustive)
These are examples to guide analysis, but the actual issue could be different:

**Pattern: Configuration complete, run never called**
- **Evidence**: All cores `status=2`, enable events=0, memory=0
- **Location**: Missing call in host app after configuration

**Pattern: Broadcast enable failure**
- **Evidence**: Cores `status=2`, enable events configured, broadcast gen failed
- **Location**: `aeg_runtime_api.cpp:149-150` broadcast event generation

**Pattern: Direct core enable failure**
- **Evidence**: Cores `status=2`, no broadcast config, memory loaded
- **Location**: `aeg_runtime_api.cpp:170` `XAie_CoreEnable()` calls

**Pattern: Novel/Unknown failure**
- **Evidence**: Does not match known patterns
- **Approach**: Trace execution flow systematically from evidence, identify where actual vs expected behavior diverges

### Phase 5: Verification and Reporting

**Step 6: Confirm diagnosis**
Re-scan to verify pattern consistency:
```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP | python3 -c \"
import sys, json
data = json.load(sys.stdin)
states = [core['state'] for core in data['cores']]
regs = [core['core_status_reg'] for core in data['cores']]
print(f'States: {set(states)}')
print(f'Status regs: {set(regs)}')
print(f'Pattern: {len([s for s in states if s==\"disabled\"])}/{len(states)} disabled cores')
\""
```

**Step 7: Structured report**
1. **Hardware State**: Exact register values and patterns found
2. **Root Cause**: Specific software failure point identified
3. **Code Location**: File, function, and line numbers
4. **Recommended Fix**: Specific code changes or config adjustments
5. **Verification**: How to confirm the fix worked

## Key Register Reference

| Address | Name | Purpose | Normal Value |
|---------|------|---------|--------------|
| `0x32004` | Core Status | Primary diagnostic register | 0 (enabled) |
| `0x32000` | Core Control | Core enable control | Varies |
| `0x340C0` | Enable Event Config | Broadcast enable setup | 0 or event ID |
| `0x340B4` | Event Generate | Broadcast trigger | 0 |
| `0x340D0` | Program Counter | Execution state | >0 if running |

## Success Criteria
This skill identifies:
1. **Exact failure location** down to specific code lines
2. **Actionable fix** (not general "check logs" advice)
3. **Hardware evidence** supporting the diagnosis
4. **Verification method** to confirm resolution

## Implementation Notes
- Always use `--json` for machine-readable output
- Sample multiple cores to distinguish patterns from isolated failures
- Cross-reference hardware state with software flow in `aeg_runtime_api.cpp`
- Provide specific line numbers and function names for fixes
- Include verification steps to confirm the diagnosis
- **Critical**: After every hardware read, you must connect observation to software - registers and memory are symptoms, not the final answer
- Use aiedbg/core_status.py for decoding, then map to actual code locations
- Do not stop at "check logs" - provide exact file and line numbers where the issue originates