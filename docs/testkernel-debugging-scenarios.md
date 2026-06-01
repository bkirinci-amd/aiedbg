# AIE Debugging Scenarios: Testkernel Failure Testing

## Scenario 1: Core Hang - Infinite Loop

**Expected Issue:** Application hang with no "Test Passed" output on com0

### Code Modification
Modify `example/testkernel/aiebaremetal/src/square.cc`:

```cpp
// Around line 45, in case 2:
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

    // INJECT BUG: Infinite loop causing core hang
    volatile int stuck = 1;
    while (stuck) {
        // Core will remain in enabled state forever
    }
    break;
```

### Debugging with aiedbg
```bash
# 1. Start with comprehensive state survey
aiedbg --json scan cores
# Expected pattern: Mixed core states
# - Normal cores: core_status_reg: 2 (Reset flag - completed)
# - Hanging core: core_status_reg: 1 (Enable flag - still running)

# 2. Check program counter for stuck core
aiedbg --json reg read COL ROW 0x340104  # Program counter
# Expected: PC stuck at same value (infinite loop)

# 3. Memory inspection to verify core started
aiedbg --json mem read COL ROW 0x0 16   # Memory inspection
# Expected: Valid data patterns (core started but didn't finish)
```

### Expected Hardware Evidence
- **Spatial pattern**: Single tile stuck enabled while others completed normally
- **PC behavior**: Program counter stuck at constant value indicating infinite loop
- **Memory state**: Valid input data shows core started execution
- **Root cause**: Infinite loop prevents core from reaching completion state

---

## Scenario 2: Memory Access Violation

**Expected Issue:** Immediate crash with partial "Test Passed" output or exception

### Code Modification
Modify `example/testkernel/aiebaremetal/src/square.cc`:

```cpp
// Around line 45, in case 2:
case 2:
    printf("square log\n");
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);
        for (int k = 0; k < WIN_SIZE; k++) {
            int j = window_readincr(win);
            int result = j * j;

            // INJECT BUG: Memory access violation for large inputs
            if (j > 100) {
                volatile int32_t* bad_ptr = (volatile int32_t*)0x80000;
                *bad_ptr = result;  // Causes memory protection fault
            }

            window_writeincr(out, result);
        }
        window_release(out);
        window_release(win);
    }
    printf("square log end\n");
    break;
```

### Debugging with aiedbg
```bash
# 1. Survey core states to find failed tiles
aiedbg --json scan cores
# Expected pattern: Some cores in error_halt state
# - Normal cores: core_status_reg: 2 (completed successfully)
# - Failed cores: core_status_reg: 524289 (Enable + Error_Halt flags)

# 2. Check event status for exceptions
aiedbg --json reg read COL ROW 0x34000   # Event status
# Expected: Active exception events

# 3. Analyze input data to identify trigger
aiedbg --json mem read COL ROW 0x0 16    # Input data analysis
# Expected: Input values that triggered the violation (values > 100)
```

### Expected Hardware Evidence
- **Spatial pattern**: Specific tiles showing error_halt state
- **Data correlation**: Failed tiles process input values > 100
- **Exception status**: Active memory protection events
- **Root cause**: Invalid memory address access triggered by large input values

---

## Scenario 3: DMA Transfer Failure

**Expected Issue:** Data corruption or incomplete transfer

### Code Modification
Modify `example/testkernel/aiebaremetal/src/square.cc`:

```cpp
// Around line 45, in case 2:
case 2:
    printf("square log\n");
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);
        for (int k = 0; k < WIN_SIZE; k++) {
            int j = window_readincr(win);
            int result = j * j;

            // INJECT BUG: Corrupt data randomly to simulate DMA transfer issues
            if ((i + k) % 7 == 0) {
                result = 0xDEADBEEF;  // Corrupt output data pattern
            }

            window_writeincr(out, result);
        }
        window_release(out);
        window_release(win);
    }
    printf("square log end\n");
    break;
```

### Debugging with aiedbg
```bash
# 1. Check DMA channel status across all tiles
aiedbg --json scan dma
# Expected: DMA channels showing error states or stalled transfers

# 2. Inspect memory buffers for data integrity
aiedbg --json mem read COL ROW 0x2000 16  # Output buffer
# Expected: Incomplete or corrupted data patterns

# 3. Compare input vs output data consistency
aiedbg --json mem read COL ROW 0x0 16     # Input buffer
# Compare against output to detect transfer issues
```

### Expected Hardware Evidence
- **DMA status**: Channels showing stalled or error conditions
- **Data patterns**: Incomplete transfers or corruption in memory buffers
- **Cross-tile verification**: Mismatched data between connected tiles

---

## Scenario 4: Early Exit Bug

**Expected Issue:** Partial processing with incomplete output

### Code Modification
Modify `example/testkernel/aiebaremetal/src/square.cc`:

```cpp
// Around line 45, in case 2:
case 2:
    printf("square log\n");
    for (unsigned i = 0; i < DATA_LENGTH / WIN_SIZE; i++) {
        window_acquire(win);
        window_acquire(out);

        // INJECT BUG: Exit early on certain condition
        if (i >= DATA_LENGTH / WIN_SIZE / 2) {
            printf("Early exit at iteration %d\n", i);
            window_release(out);
            window_release(win);
            break;  // Process only half the data
        }

        for (int k = 0; k < WIN_SIZE; k++) {
            int j = window_readincr(win);
            window_writeincr(out, j * j);
        }
        window_release(out);
        window_release(win);
    }
    printf("square log end\n");
    break;
```

### Debugging with aiedbg
```bash
# 1. Check core completion status
aiedbg --json scan cores
# Expected: All cores show reset state (completed) but output is wrong

# 2. Check memory for partial data
aiedbg --json mem read COL ROW 0x0 16      # Input data (full)
aiedbg --json mem read COL ROW 0x2000 16   # Output data (partial)

# 3. Compare data patterns
# Expected: Output buffer only partially filled with correct data
# Rest contains zeros or garbage
```

### Expected Hardware Evidence
- **Core status**: All cores appear to complete normally (core_status_reg: 2)
- **Memory patterns**: Output buffers only partially filled
- **Application behavior**: "Test Passed" may appear but results are incorrect
- **Root cause**: Early exit condition prevents full data processing

---

## Setup and Deployment

### Creating Test Scenario
```bash
# 1. Navigate to testkernel directory
cd example/testkernel/aiebaremetal

# 2. Apply one of the bug scenarios above to src/square.cc
# Edit the file and add the code modification

# 3. Build the modified application
make

# 4. Deploy to board
aiedbg-deploy --board vek280-4 --boot-bin ~/Vek280BOOT.BIN --customer-elf ~/testkernel.elf
# Result: com0 output will NOT show "Test Passed"
```

### Begin Debugging Session
```bash
# Set up connection
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555

# Start systematic analysis
aiedbg --json tile list          # Device geometry
aiedbg --json scan cores         # System-wide core status
aiedbg --json scan dma           # DMA status overview
```

### Code Inspection Process
After hardware analysis, examine the kernel source:
```bash
# Find kernel source files
find . -name "*.cc" -type f | grep -E "(kernel|square)"

# Look for exception sources in code
grep -n "while\|if.*>\|volatile.*\*" src/square.cc

# Match hardware evidence to code behavior
# - PC stuck → find infinite loops
# - Error_halt → find memory violations
# - DMA issues → find data flow problems
```