# aiedbg Purpose and Limitations

**Purpose**: Document when aiedbg provides debugging value vs when it cannot distinguish failure scenarios.

## What aiedbg CAN Debug (Real-Time Execution Analysis)

aiedbg is designed for **live debugging** when applications are currently stuck, hanging, or executing incorrectly.

### Scenario 1: Deadlock/Resource Contention During Execution
**When it happens:** Application starts, cores enable, then get stuck waiting for resources
```bash
python3 -m aiedbg --json scan cores
# Shows different stall states across tiles:
# - "stalled" with Lock_Stall_N, Lock_Stall_E flags
# - Memory_Stall_S, Memory_Stall_W flags
# - Stream_Stall_SSO, Stream_Stall_MSO flags
```
**Debugging value:** Identifies which cores are waiting for which resources, spatial patterns of contention

### Scenario 2: Runtime Errors During Execution
**When it happens:** Cores start executing then hit memory violations, illegal instructions, etc.
```bash
python3 -m aiedbg --json scan cores
# Shows error states:
# - "error_halt" (core_status_reg: 8) for memory violations
# - Debug_Halt flags for breakpoint hits
# - ECC_Error_Stall flags for memory corruption
```
**Debugging value:** Pinpoints which cores failed and the specific error type

### Scenario 3: Partial Array Failures
**When it happens:** Some cores initialize and run properly, others fail to start or crash
```bash
python3 -m aiedbg --json scan cores
# Shows mixed states across tile array:
# - Some cores: "enabled" (actively executing)
# - Other cores: "reset" (failed to initialize)
# - Failed cores: "error_halt" (crashed during execution)
```
**Debugging value:** Spatial analysis reveals which parts of the array are problematic

### Scenario 4: Performance Bottlenecks
**When it happens:** Application runs but much slower than expected
```bash
python3 -m aiedbg --json scan cores
# Shows performance-related states:
# - Multiple cores with Memory_Stall flags (memory bandwidth bottleneck)
# - Stream_Stall patterns (data flow congestion)
# - Proc_Bus_Stall flags (internal processing bottlenecks)
```
**Debugging value:** Identifies specific performance bottlenecks and resource conflicts

## What aiedbg CANNOT Debug (Post-Execution Analysis)

### Problem: Reset State Ambiguity

**Both scenarios produce identical hardware states:**

#### Scenario A: Application Never Started
```bash
# graph.run() not called, cores never enabled
python3 -m aiedbg --json scan cores
# Result: All cores show core_status_reg: 2 (Reset state)
```

#### Scenario B: Application Successfully Completed
```bash
# graph ran successfully, then runtime reset cores to clean state
python3 -m aiedbg --json scan cores
# Result: All cores show core_status_reg: 2 (Reset state) - IDENTICAL TO NEVER STARTED
```

### Why This Happens

1. **AIE runtime design:** Cores are reset to clean state after successful graph completion
2. **No execution history registers:** Hardware doesn't retain evidence of past execution
3. **No success/completion flags:** No persistent hardware indication that execution occurred

### Debugging Limitations

aiedbg **cannot distinguish between:**
- Application that never started vs application that completed successfully
- Pre-execution configuration failures vs post-execution clean state
- Software logic errors vs hardware initialization problems

## Proper Usage Patterns

### **Use aiedbg when:**
- Application appears to hang or become unresponsive
- Application produces incorrect results but is still running
- Performance is degraded compared to expectations
- You suspect resource contention or deadlocks
- Need to identify which specific cores/tiles are problematic

### **Don't use aiedbg when:**
- Application completed (successfully or unsuccessfully) and exited
- Trying to determine if an application "ever ran"
- Looking for post-mortem analysis of completed execution
- Diagnosing configuration or deployment issues

## Debugging Workflow

### Effective Pattern:
1. **Deploy application**
2. **Application exhibits problem behavior** (hangs, wrong output, slow performance)
3. **Use aiedbg while problem is occurring** to analyze current execution state
4. **Identify stuck cores, resource conflicts, or error conditions**
5. **Map hardware evidence back to software root cause**

### Ineffective Pattern:
1. ~~Deploy application~~
2. ~~Application completes/fails and exits~~
3. ~~Use aiedbg to see "what happened"~~ ← **This doesn't work**

## Alternative Analysis Methods

For scenarios where aiedbg cannot help:

### Software-Level Analysis
- **UART/console output:** Check for "Test Passed" messages
- **Application completion behavior:** Does ELF exit normally or hang?
- **Return codes:** Check application exit status
- **Timing analysis:** How long did execution take?

### Deployment-Level Analysis
- **XSDB logs:** Check for JTAG communication errors
- **Network connectivity:** Verify debug server accessibility
- **Memory/resource allocation:** Check for initialization failures

### Source Code Analysis
- **Logic flow review:** Trace through graph.run(), graph.wait() calls
- **Configuration validation:** Verify tile mapping, buffer sizes, etc.
- **Error handling:** Check for missing exception handling

## Tool Complement Strategy

aiedbg works best when combined with:
- **Serial/UART monitoring:** For software-level success/failure indication
- **Performance profiling:** For execution timing analysis
- **Static code analysis:** For logic and configuration review
- **Network/deployment tools:** For infrastructure debugging

## Summary

**aiedbg strength:** Real-time visibility into AIE execution state when problems are actively occurring

**aiedbg limitation:** Cannot provide post-mortem analysis of applications that have already completed or failed

**Key insight:** The tool is designed for **"what's happening right now"** analysis, not **"what happened before"** forensics.