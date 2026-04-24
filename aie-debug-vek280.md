---
name: aie-debug-vek280
description: AI/agent skill — VEK280 AIE debug via aiedbg. Preferred path is farm TCP relay + AIEDBG_PROXY_* on the workspace; agent runs python3 -m aiedbg locally (no SSH per command). Confirm Using proxy on stdout before long sessions. Implemented in aiedbg/__main__.py. Fallback SSH-to-farm + --host.
---

# AIE debug (VEK280): stuck after `con` — **AI / agent skill**

## What `aiedbg` is (for the AI)

**`python3 -m aiedbg`** is the supported CLI to the board’s **binary TCP debug server** (default **`BOARD_IP:5555`**, lab default **`10.10.70.10:5555`**). It speaks the same framing/opcodes as **`clients/resnet_binary_client.py`**. The agent uses it to **read** (and rarely **write**) tile registers and memory, then **interpret JSON** to narrow software root cause after **`con`**.

Invocation shape:

```text
python3 -m aiedbg [--json] SUBCOMMAND …
```

- **`--json`** — one JSON object on stdout per run (use for parsing).
- **Endpoint** — resolution matches **`aiedbg/__main__.py`**: **`-t` / `AIEDBG_TARGET`** → subcommand **`--host`** / **`--port`** (if set, **overrides** proxy) → **`AIEDBG_PROXY_HOST`** (+ **`AIEDBG_PROXY_PORT`**, default **15555**) → default direct **`10.10.70.10:5555`**. Normative: [aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md).

---

## Primary path: **AI uses `aiedbg` without SSH to the farm** (yes — implemented)

**Goal:** The coding agent runs in the **user’s workspace** (laptop / Cursor). For every **`tile list`**, **`scan cores`**, **`reg read`**, **`mem read`**, … it must run **`python3 -m aiedbg`** as a **local** shell command — **not** `ssh USER@FARM 'python3 -m aiedbg …'`. SSH to the farm is only for **starting or fixing the relay** (human / one-off), not for routine debug reads.

**How it works:** A **TCP relay** runs on a **farm host** that can open **`BOARD_IP:5555`**. It listens on **`FARM_HOST:15555`** (typical). The workspace sets **`AIEDBG_PROXY_*`**; **`aiedbg`** then opens TCP to **`FARM_HOST:15555`**. The relay forwards bytes to the board — same protocol as a direct socket to **:5555**.

```bash
export AIEDBG_PROXY_HOST=FARM_HOST   # e.g. muscaria18 — must match relay listener
export AIEDBG_PROXY_PORT=15555       # must match relay listen port
cd /path/to/aiedbg
python3 -m aiedbg --json tile list
```

**Implementation:** [`aiedbg/__main__.py`](aiedbg/__main__.py) **`_resolve_endpoint`** (~81–86): if **`AIEDBG_PROXY_HOST`** is set (and no higher-priority **`--host` / `-t` / `AIEDBG_TARGET`**), TCP goes to **`FARM:PORT`** and **`aiedbg`** prints **`Using proxy: HOST:PORT`** on stdout before JSON. **No repo code change is required** — the agent only needs the env vars in **the same shell** it uses for tools.

---

### How the AI **knows** the proxy is in use (required check)

Before any long debug sequence, run **`tile list`** once and **read the first lines of stdout**:

| What you see | Meaning |
|----------------|---------|
| **`Using proxy: muscaria18:15555`** (example) | **Correct** — TCP went to the farm relay; safe to run all further **`aiedbg`** commands **locally** without **`ssh`**. |
| **No `Using proxy:`** line | **Proxy path is not active.** Common causes: **`AIEDBG_PROXY_HOST`** unset in **this** shell; typo in export; agent opened a **new** terminal without re-exporting; or you passed **`--host BOARD_IP`**, **`-t baremetal://BOARD_IP:5555`**, or **`AIEDBG_TARGET`** which **overrides** the proxy. **Fix before continuing** — otherwise you may be hitting **`10.10.70.10`** from the workspace (often wrong / unroutable). |
| **`Connection refused`** / **`timed out`** | Relay not running, wrong **`FARM_HOST`**, firewall, or workspace cannot reach **`:15555`**. User must fix relay / network; do **not** “fix” by wrapping every command in **`ssh`**. |

**Quick env check (optional):** `echo "$AIEDBG_PROXY_HOST" "$AIEDBG_PROXY_PORT"` — both must be non-empty before **`aiedbg`**.

**Cursor / multi-terminal:** If the user exported vars in a **different** tab than the agent uses, the agent must **`export`** again in **its** shell (or the user sets env in Cursor so all agent terminals inherit it).

---

### Agent rules (primary path — no SSH for `aiedbg`)

1. **`export AIEDBG_PROXY_HOST`** and **`export AIEDBG_PROXY_PORT`** in the shell, then **`cd`** to the **`aiedbg`** clone.
2. Run **`python3 -m aiedbg --json …`** only — **never** prefix routine reads with **`ssh … aiedbg`** when the proxy is the chosen path.
3. **Always** confirm **`Using proxy:`** on the first **`aiedbg`** invocation in that shell.
4. While **`AIEDBG_PROXY_HOST`** is set: **do not** pass **`--host BOARD_IP`** or **`-t baremetal://BOARD_IP:5555`** (bypasses relay). **Do not** set **`AIEDBG_TARGET`** to the board unless intentionally going direct.
5. If the user says the relay is up but you still see no **`Using proxy:`** line, re-**`export`** and retry **`tile list`**; if still broken, ask the user to verify **`nc -vz FARM_HOST 15555`** from the workspace — only then fall back to **Fallback path** (SSH + **`--host`**).

**Division of labor**

| Who | What |
|-----|------|
| **Human / lab** | Start relay on farm: **`~/aiedbg-tcp-forward 15555 BOARD_IP 5555`** (optional **tmux**). **`nc -vz BOARD_IP 5555`** on farm; **`nc -vz FARM_HOST 15555`** from workspace. Recipe: [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md). |
| **AI / agent** | In workspace shell: **`export AIEDBG_PROXY_*`**, **`cd`** clone, run **`python3 -m aiedbg --json …`**; confirm **`Using proxy:`**; **no SSH** per command. |

Full lab order (install → deploy → attach): [PROCESS_CHANGES_AND_TESTING.md](PROCESS_CHANGES_AND_TESTING.md).

---

## Fallback path: SSH to farm + `--host`

Use when there is **no** relay, or the agent **cannot** set **`AIEDBG_PROXY_*`** in its shell. Then run **`aiedbg`** **on the farm** via **`ssh FARM 'cd REPO && python3 -m aiedbg --json … --host BOARD_IP'`** — see **Part 2** and the SSH branches in the protocol below.

---

## `aiedbg` commands the AI should use

Assume **`cd`** to the **`aiedbg`** repo. With **proxy env**, omit **`--host`** / board **`-t`**. **`--host` before `read`/`write`** on **`reg`** / **`mem`** when using **SSH + `--host`**.

| Command | Role |
|---------|------|
| **`tile list`** | Geometry: rows/cols, **tile kind** per (col, row). Run first. |
| **`scan cores`** | Every AIE tile: **0x32004** core status → summarized state. |
| **`reg read COL ROW ADDR`** | Tile-relative register (**ADDR** hex). **0x32004** = core status. |
| **`reg write COL ROW ADDR VALUE`** | Writes hardware — only if intentional. |
| **`reg read-mmio FULLADDR`** / **`write-mmio`** | Full MMIO address path; writes need same caution. |
| **`mem read COL ROW START NWORDS`** | Tile memory, ≤ **256** words/request, **START** = word offset. |

**Copy-paste examples (laptop + proxy — no SSH per command):**

```bash
python3 -m aiedbg --json tile list
python3 -m aiedbg --json scan cores
python3 -m aiedbg --json reg read 0 3 0x32004
python3 -m aiedbg --json reg read-mmio 0x20000332004
python3 -m aiedbg --json mem read 0 3 0x0 16
```

**Stop proxy routing:** `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT`

---

## Attach this skill (Cursor / Copilot)

- User attaches **`@aie-debug-vek280.md`** (skill **`aie-debug-vek280`**). Prefer this file over long excerpts from **PROCESS** — that doc is the human checklist; this file is the **agent** spec.
- Default endpoint: **`10.10.70.10:5555`** unless the user gives another **BOARD_IP** / port.

## Purpose

After **`con`**, use **`aiedbg`** to read hardware state, map registers to the enable / config / **run** path, and name **actionable** code locations (not generic “check logs”).

## When to use

- Stuck / hung after **`con`**; debug server on **TCP 5555**.
- You need evidence-backed root cause.

## Prerequisites

- Debug server up (**[PROCESS §B–§D](PROCESS_CHANGES_AND_TESTING.md)** or equivalent).
- Local **`aiedbg`** clone: **`python3 -m pip install --user ".[attach]"`** from repo root.
- **Preferred:** relay on farm + workspace can **`nc -vz FARM_HOST 15555`** and **`AIEDBG_PROXY_*`** set for the agent shell. **Or:** farm **`REPO`** + SSH for **Part 2**.

---

## Part 1 — Farm relay (human) + laptop `aiedbg` (AI)

Same as **Primary path** above: relay on farm; agent uses **local** `python3 -m aiedbg` + **`AIEDBG_PROXY_*`**. The steps below are the **repeatable** farm-side build/run and sanity checks.

### 1.1 Start or refresh the relay on the farm

Run on the **farm** (replace **`USER`**, **`FARM_HOST`** as needed). **Stop** an old listener on **15555** before rebuilding so you do not keep a stale binary or hit **`bind: Address already in use`**.

```bash
ssh USER@FARM_HOST
pkill -f 'aiedbg-tcp-forward.*15555' 2>/dev/null || true
cd ~/aiedbg && git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
```

If **`proxy/proxy.c`** is missing on the farm, from the laptop:  
`scp /path/to/aiedbg/proxy/proxy.c USER@FARM_HOST:~/proxy.c` then on the farm:  
`gcc -O2 -Wall -o ~/aiedbg-tcp-forward ~/proxy.c -pthread`

**Run the relay** (leave this process running; use **tmux** if you want it to survive closing SSH — see [farm-proxy-setup.md](docs/examples/farm-proxy-setup.md)):

```bash
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```

Meaning of arguments: **`15555`** = listen port on the farm; **`10.10.70.10`** = board L2; **`5555`** = debug server port.

**Sanity on the farm** (relay host must reach the board):

```bash
nc -vz 10.10.70.10 5555
```

**Sanity on the laptop** (must reach the farm listener):

```bash
nc -vz FARM_HOST 15555
```

### 1.2 Laptop: environment (every new shell)

```bash
cd /path/to/aiedbg
export AIEDBG_PROXY_HOST=FARM_HOST
export AIEDBG_PROXY_PORT=15555
```

Use the real farm DNS name (e.g. **`muscaria18`**) for **`FARM_HOST`**.

### 1.3 Same rules as **Primary path** above

Confirm **`Using proxy:`** on stdout; **no SSH** per **`aiedbg`** command; **no** board **`--host` / `-t`** while **`AIEDBG_PROXY_*`** is set. Full checklist: **§ How the AI knows the proxy is in use** and **§ Agent rules (primary path)**.

**Stop using the relay** in this shell:

```bash
unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT
```

**Direct to board L2** from the laptop (only when the laptop **has** a route to **`10.10.70.10`**):

```bash
unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT
python3 -m aiedbg --json tile list --host 10.10.70.10
```

### 1.4 If the relay path fails

| Symptom | What to do |
|---------|----------------|
| **`Connection refused`** from laptop | Relay not running, wrong **`FARM_HOST`** / port, or firewall. On farm: confirm **`~/aiedbg-tcp-forward`** is running; **`nc -vz FARM_HOST 15555`** from laptop. |
| **`Connection reset by peer`** | Stale **`~/aiedbg-tcp-forward`**, or farm cannot hold the TCP session. **`pkill`**, **`git pull`**, **`gcc … -pthread`**, restart forwarder. |
| **`connect to remote failed`** on farm terminal | Farm cannot reach **`10.10.70.10:5555`** — board IP, routing, or debug server not up. |
| **`bind: Address already in use`** | **`pkill`** old relay or change listen port and set **`AIEDBG_PROXY_PORT`** to match. |

Recovery on the farm (not “run aiedbg via ssh” for debugging):

```bash
pkill -f 'aiedbg-tcp-forward.*15555' 2>/dev/null || true
cd ~/aiedbg && git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```

---

## Part 2 — Fallback: SSH to farm + `--host BOARD_IP`

Use when **no** **`AIEDBG_PROXY_*`** on the workspace (same as **Fallback path** above). Run **`aiedbg`** on a host that reaches **`BOARD_IP:5555`**, usually via **`ssh FARM_HOST "cd REPO && …"`**. Replace **`FARM_HOST`**, **`REPO`**, **`BOARD_IP`**.

```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
```

**`--host`** and **`--port`** attach to the **subcommand** parser — see [aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md) (**`reg`**: **`--host` before `read`**).

## Systematic Debugging Protocol

### Phase 0: Setup and path discovery

**0A — Workspace + farm relay (preferred for AI)**  
Skip farm **`REPO`** discovery for routine debugging. Use the user’s **local** `aiedbg` clone. Confirm **`AIEDBG_PROXY_HOST`** / **`AIEDBG_PROXY_PORT`** are set, then:

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json tile list
```

Stdout must include **`Using proxy: …`**. If not, proxy env is missing or **`--host` / board `-t`** is overriding — fix before Phase 1.

**0B — SSH-to-farm path only**  
When every `aiedbg` invocation goes through **`ssh FARM_HOST`**, discover **`REPO`** and connectivity:

**Step 0.1: Discover `aiedbg` path on farm**

```bash
ssh FARM_HOST "test -d ~/aiedbg && echo ~/aiedbg || ls -d ~/*/aiedbg 2>/dev/null | head -1"
```

Use the printed path as **`REPO`**.

**Step 0.2: Test connectivity**

```bash
ssh FARM_HOST "echo ok"
ssh FARM_HOST "ping -c 2 BOARD_IP"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --help"
```

### Phase 1: Hardware State Analysis

**Step 1: Basic connectivity and device scan**

With **`AIEDBG_PROXY_*`** on the **workspace** (**Primary path** / **Part 1**):

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json tile list
cd /path/to/aiedbg && python3 -m aiedbg --json scan cores
```

With **SSH to farm** and direct board IP (no proxy):

```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP"
```

**Critical syntax note:** `--json` goes BEFORE subcommand. **`--host`** goes AFTER the subcommand name (`tile list`, `scan cores`, …). Wrong order causes parser failures. **With proxy env set, omit `--host` / `-t baremetal://…`** so traffic stays on the relay.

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
Sample multiple cores across the array.

Farm SSH + **`--host`** (direct to board from farm):

```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 6 3 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 25 5 0x32004"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 4 4 0x32004"
```

Laptop + **`AIEDBG_PROXY_*`** (same opcodes; **omit** **`--host`**):

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 0 3 0x32004
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 6 3 0x32004
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 25 5 0x32004
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 4 4 0x32004
```

**Register decode (based on aiedbg/core_status.py):**
- `value: 0` = Normal enabled state (Enable=1, Reset=0)
- `value: 2` = Stuck in reset (Enable=0, Reset=1)
- `value: 1` = Enabled but abnormal (Enable=1, Reset=0)

**Step 4: Check enable mechanism state**

Laptop + **`AIEDBG_PROXY_*`**:

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 0 3 0x340C0
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 0 0 0x340B4
cd /path/to/aiedbg && python3 -m aiedbg --json reg read 0 3 0x340D0
```

Farm SSH + **`--host BOARD_IP`**:

```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x340C0"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 0 0x340B4"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x340D0"
```

**Step 5: Memory content check**

Laptop + proxy:

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json mem read 0 3 0x0 4
cd /path/to/aiedbg && python3 -m aiedbg --json mem read 4 4 0x0 4
```

Farm SSH + **`--host`**:

```bash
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
Re-scan to verify pattern consistency.

Laptop + proxy:

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json scan cores | python3 -c "
import sys, json
data = json.load(sys.stdin)
states = [core['state'] for core in data['cores']]
regs = [core['core_status_reg'] for core in data['cores']]
print(f'States: {set(states)}')
print(f'Status regs: {set(regs)}')
print(f'Pattern: {len([s for s in states if s==\"disabled\"])}/{len(states)} disabled cores')
"
```

Farm SSH + **`--host`**:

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

## Implementation notes (AI)

- **Proxy visibility:** every **`aiedbg`** run with **`AIEDBG_PROXY_HOST`** set must print **`Using proxy: …`** before JSON — if missing, stop and fix env / overrides (**§ How the AI knows the proxy is in use**).
- **No SSH per debug command** when **`AIEDBG_PROXY_*`** is set: **`aiedbg/__main__.py`** routes TCP to **`FARM:PORT`** — already shipped; relay + exports in the **same** shell as the agent’s terminal.
- With relay up, follow **Primary path** / **Part 1**; **never** bypass with **`--host BOARD_IP`** or **`-t baremetal://BOARD_IP:5555`** unless intentionally going direct.
- Always use **`--json`** for machine-readable output
- Sample multiple cores to distinguish patterns from isolated failures
- Cross-reference hardware state with software flow in `aeg_runtime_api.cpp`
- Provide specific line numbers and function names for fixes
- Include verification steps to confirm the diagnosis
- **Critical**: After every hardware read, you must connect observation to software - registers and memory are symptoms, not the final answer
- Use aiedbg/core_status.py for decoding, then map to actual code locations
- Do not stop at "check logs" - provide exact file and line numbers where the issue originates