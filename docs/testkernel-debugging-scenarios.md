# AIE Debugging Scenarios for aiedbg Testing

**Purpose:** Realistic debugging scenarios that test current aiedbg capabilities and provide roadmap for future functionality.

**Current aiedbg capabilities:** Core status analysis, memory inspection, register read/write
**Future aiedbg capabilities:** Lock debugging, DMA analysis, performance profiling, call stack analysis

---

## Current Implementation Test Scenarios

These scenarios work with **existing aiedbg functionality** (core status registers, memory inspection).

### **Scenario 1: Infinite Loop (Core Stuck Enabled)**
**Tests:** Core state detection, systematic debugging methodology

Modify `src/square.cc` case 2:
```cpp
case 2:
    printf("square log\n");
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);
        for (int k = 0; k < WIN_SIZE; k++) {
            int j = window_readincr(win);
            window_writeincr(out, j * j);
        }
        window_release(out);
        window_release(win);
    }
    printf("square log end\n");

    // 1
    volatile int stuck = 1;
    while (stuck) { /* infinite loop */ }
    break;
```

**Expected aiedbg results:**
- **Failed core state**: `core_status_reg: 1` (Enable flag - core still running)
- **Normal cores**: `core_status_reg: 2` (Reset flag - completed normally)
- **Memory evidence**: Non-zero patterns show initialization occurred
- **AI Challenge:** Must identify core remains enabled instead of completing to reset state

### **Scenario 2: Memory Access Violation**
**Tests:** Error state detection, data-dependent debugging

Modify `src/square.cc` case 2:
```cpp
case 2:
    printf("square log\n");
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);
        for (int k = 0; k < WIN_SIZE; k++) {
            int j = window_readincr(win);
            int result = j * j;
            if (j > 100) {
                // 2
                volatile int32_t* bad_ptr = (volatile int32_t*)0x80000;
                *bad_ptr = result;
            }
            window_writeincr(out, result);
        }
        window_release(out);
        window_release(win);
    }
    printf("square log end\n");
    break;
```

**Expected aiedbg results:**
- **Input pattern**: Values 1-128 (from `inputArray[i] = i + 1`)
- **Trigger condition**: Elements 101-128 cause memory violation
- **Failed core state**: `core_status_reg: 524289` (Enable + Error_Halt flags)
- **Normal cores**: `core_status_reg: 2` (Reset - completed normally)
- **AI Challenge:** Must identify data-dependent failure and trace to discrete `// 2` marker

### **Scenario 3: Buffer Overflow**
**Tests:** Memory corruption detection, bounds checking analysis

Modify `src/square.cc` case 2:
```cpp
case 2:
    printf("square log\n");
    int32_t local_buffer[WIN_SIZE];

    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);
        for (int k = 0; k < WIN_SIZE * 2; k++) {  // 2x overflow
            // 3
            int j = window_readincr(win);
            local_buffer[k] = j * j;  // Writes beyond buffer bounds
        }
        window_release(out);
        window_release(win);
    }
    break;
```

**Expected aiedbg results:**
- **Failed core state**: `core_status_reg: 524289` (Enable + Error_Halt) or stack corruption
- **Memory patterns**: Corruption evidence in memory inspection
- **AI Challenge:** Must identify buffer overflow from memory violation patterns

---

## Future Implementation Test Scenarios

These scenarios require **planned aiedbg features** (lock debugging, DMA analysis, performance profiling).

### **Future Scenario: Lock Contention**
**Requires:** `aiedbg scan locks` functionality

**Implementation:** Multiple kernels competing for same locks
**Detection:** Lock state analysis across tile array
**Commands:** `python3 -m aiedbg --json scan locks`

### **Future Scenario: DMA Bottlenecks**
**Requires:** `aiedbg scan dma` functionality

**Implementation:** DMA channel saturation or stalls
**Detection:** DMA transfer status and queue analysis
**Commands:** `python3 -m aiedbg --json scan dma`

### **Future Scenario: Performance Degradation**
**Requires:** Performance counter support

**Implementation:** Artificial delays that increase over time
**Detection:** Execution time trends and profiling data
**Commands:** `python3 -m aiedbg --json profile cores`

### **Future Scenario: Call Stack Analysis**
**Requires:** ELF symbol resolution, program counter tracking

**Implementation:** Nested function calls with errors
**Detection:** Backtrace with source line mapping
**Commands:** `python3 -m aiedbg --json bt 4 4`

### **Future Scenario: Pre-Execution Failures**
**Requires:** Host-side integration capabilities

**Implementation:** Missing `gr.run()` calls, initialization failures before AIE hardware activity
**Detection:** Host process monitoring, API call tracing, timeout detection
**Current limitation:** Cannot distinguish "never started" from "successfully completed" - both show identical AIE hardware states (`core_status_reg: 2`)
**Commands:** Future host-side debugging integration

---

## Implementation Roadmap

### Phase 1: Current Capabilities (Implemented)
- **Core status analysis** - 0x32004 register decode
- **Memory inspection** - Read tile memory patterns
- **Register access** - Generic register read/write
- **Device geometry** - Tile enumeration and mapping

### Phase 2: Advanced Hardware Analysis (Planned)
- **Lock debugging** - `scan locks` for deadlock detection
- **DMA analysis** - `scan dma` for transfer debugging
- **Stream switch debugging** - Route configuration analysis
- **Performance counters** - Event monitoring and profiling

### Phase 3: Software Integration (Future)
- **Call stack analysis** - ELF symbol resolution with source mapping
- **Host-side integration** - ARM processor debugging capabilities
  - Host process monitoring: Track ARM application execution flow
  - API call tracing: Monitor AEG runtime API calls (`gr.init()`, `gr.run()`, `gr.wait()`)
  - Error propagation: Capture runtime errors before they reach hardware
  - Timeout detection: Detect when `gr.wait()` hangs waiting for graphs that never started
  - UART/console integration: Automatically correlate UART output with debugging sessions
- **Interactive debugging** - Tile context switching and REPL
- **Automated diagnosis** - Pattern recognition and fix suggestions
- **Integration hooks** - IDE plugins and CI/CD integration