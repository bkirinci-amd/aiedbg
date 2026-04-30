---
name: aie-debug-generalized
description: AI/agent skill — Multi-board AIE debug via aiedbg. Supports VCK190, VEK280, VEK385 with configurable board IP and AIE generation. Preferred path is farm TCP relay + AIEDBG_PROXY_* on the workspace; agent runs python3 -m aiedbg locally (no SSH per command). Confirm Using proxy on stdout before long sessions. Implemented in aiedbg/__main__.py. Fallback SSH-to-farm + --host.
---

# AIE debug (Multi-board): stuck after `con` — **AI / agent skill**

## What `aiedbg` is (for the AI)

**`python3 -m aiedbg`** is the supported CLI to the board's **binary TCP debug server** (default **`BOARD_IP:5555`**). It speaks the same framing/opcodes as **`clients/resnet_binary_client.py`**. The agent uses it to **read** (and rarely **write**) tile registers and memory, then **interpret JSON** to narrow software root cause after **`con`**.

Invocation shape:

```text
python3 -m aiedbg [--json] SUBCOMMAND …
```

- **`--json`** — one JSON object on stdout per run (use for parsing).
- **Endpoint** — resolution matches **`aiedbg/__main__.py`**: **`-t` / `AIEDBG_TARGET`** → subcommand **`--host`** / **`--port`** (if set, **overrides** proxy) → **`AIEDBG_PROXY_HOST`** (+ **`AIEDBG_PROXY_PORT`**, default **15555**) → default direct **`BOARD_IP:5555`**. Normative: [aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md).
 
## Board Configuration

This skill supports VEK280 (AIE Gen2) boards:

| Board Type | Default IP | AIE Generation | Notes |
|------------|------------|----------------|-------|
| **VEK280** | 10.10.70.10 | AIE Gen2 | ES1 (APU), B-revB03,S-prod (RPU) |

**Configuration Variables:**
- **`BOARD_IP`**: Board IP address (default: 10.10.70.10)
- **`AIE_GEN`**: Set to 2 for VEK280

---

## Primary path: **AI uses `aiedbg` without SSH to the farm** (yes — implemented)

**Goal:** The coding agent runs in the **user's workspace** (laptop / Cursor). For every **`tile list`**, **`scan cores`**, **`reg read`**, **`mem read`**, … it must run **`python3 -m aiedbg`** as a **local** shell command — **not** `ssh USER@FARM 'python3 -m aiedbg …'`. SSH to the farm is only for **starting or fixing the relay** (human / one-off), not for routine debug reads.

**How it works:** A **TCP relay** runs on a **farm host** that can open **`BOARD_IP:5555`**. It listens on **`FARM_HOST:15555`** (typical). The workspace sets **`AIEDBG_PROXY_*`**; **`aiedbg`** then opens TCP to **`FARM_HOST:15555`**. The relay forwards bytes to the board — same protocol as a direct socket to **:5555**.

```bash
export AIEDBG_PROXY_HOST=FARM_HOST   # e.g. chanterelle19 — must match relay listener
export AIEDBG_PROXY_PORT=15555       # must match relay listen port
export BOARD_TYPE=VEK280             # VEK280 board type
export BOARD_IP=10.10.70.10          # VEK280 default IP
cd /path/to/aiedbg
python3 -m aiedbg --json tile list
```

**VEK280 Configuration:**
- **Default IP**: `10.10.70.10` (AIE Gen2)
- **Default Farm Host**: `chanterelle19`

**Implementation:** [`aiedbg/__main__.py`](aiedbg/__main__.py) **`_resolve_endpoint`** (~81–86): if **`AIEDBG_PROXY_HOST`** is set (and no higher-priority **`--host` / `-t` / `AIEDBG_TARGET`**), TCP goes to **`FARM:PORT`** and **`aiedbg`** prints **`Using proxy: HOST:PORT`** on stdout before JSON. **No repo code change is required** — the agent only needs the env vars in **the same shell** it uses for tools.

---

### How the AI **knows** the proxy is in use (required check)

Before any long debug sequence, run **`tile list`** once and **read the first lines of stdout**:

| What you see | Meaning |
|----------------|---------|
| **`Using proxy: muscaria18:15555`** (example) | **Correct** — TCP went to the farm relay; safe to run all further **`aiedbg`** commands **locally** without **`ssh`**. |
| **No `Using proxy:`** line | **Proxy path is not active.** Common causes: **`AIEDBG_PROXY_HOST`** unset in **this** shell; typo in export; agent opened a **new** terminal without re-exporting; or you passed **`--host BOARD_IP`**, **`-t baremetal://BOARD_IP:5555`**, or **`AIEDBG_TARGET`** which **overrides** the proxy. **Fix before continuing** — otherwise you may be hitting **`BOARD_IP`** from the workspace (often wrong / unroutable). |
| **`Connection refused`** / **`timed out`** | Relay not running, wrong **`FARM_HOST`**, firewall, or workspace cannot reach **`:15555`**. User must fix relay / network; do **not** "fix" by wrapping every command in **`ssh`**. |

**Quick env check (optional):** `echo "$AIEDBG_PROXY_HOST" "$AIEDBG_PROXY_PORT" "$BOARD_TYPE" "$BOARD_IP"` — all should be non-empty before **`aiedbg`**.

## Connection Recovery Protocol

**When aiedbg commands fail with "connection closed" or "connection refused":**

1. **Test proxy connectivity:**
   ```bash
   nc -vz $AIEDBG_PROXY_HOST 15555
   ```

2. **If proxy test fails, restart it:**
   ```bash
   ssh $USER@$AIEDBG_PROXY_HOST 'tmux kill-session -t aiedbgproxy || true'
   ssh $USER@$AIEDBG_PROXY_HOST 'tmux new-session -d -s aiedbgproxy'
   ssh $USER@$AIEDBG_PROXY_HOST 'tmux send-keys -t aiedbgproxy "~/aiedbg-tcp-forward 15555 $BOARD_IP 5555" Enter'
   sleep 2 && nc -vz $AIEDBG_PROXY_HOST 15555
   ```

3. **Resume aiedbg operations**

**If proxy works but aiedbg fails with "connection reset by peer":**
The debug server process crashed while board stayed allocated.

```bash
# Test if debug server responding
ssh $USER@$AIEDBG_PROXY_HOST 'nc -vz $BOARD_IP 5555'

# If fails, restart debug server with fallback
cd /scratch/staff/sdas/aiedbg
AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board vek280-4

# Alternative: Force specific core
aiedbg-deploy --board vek280-4 --apu-core 1
```

**Connection drops are expected during:** board resets, long inactivity, farm maintenance, debug server crashes

**Working Configuration Example (VEK280):**
```bash
export AIEDBG_PROXY_HOST=chanterelle19
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10
export AIE_GEN=2
```

**Timeout Configuration:**
- **`AIEDBG_NO_TIMEOUT=1`** — **CRITICAL for AI operations**: Provides 24-hour timeout (effectively unlimited) preventing timeouts during extensive AI tile analysis
- Without this setting, operations timeout after 2 minutes for large AI arrays
- **Always set this for AI agent debugging sessions**

---

### Agent rules (primary path — no SSH for `aiedbg`)

1. **`export AIEDBG_PROXY_HOST`**, **`export AIEDBG_PROXY_PORT`**, **`export AIEDBG_NO_TIMEOUT=1`**, **`export BOARD_TYPE`**, and optionally **`export BOARD_IP`** in the shell, then **`cd`** to the **`aiedbg`** clone.
2. Run **`python3 -m aiedbg --json …`** only — **never** prefix routine reads with **`ssh … aiedbg`** when the proxy is the chosen path.
3. **Always** confirm **`Using proxy:`** on the first **`aiedbg`** invocation in that shell.
4. While **`AIEDBG_PROXY_HOST`** is set: **do not** pass **`--host BOARD_IP`** or **`-t baremetal://BOARD_IP:5555`** (bypasses relay). **Do not** set **`AIEDBG_TARGET`** to the board unless intentionally going direct.
5. If the user says the relay is up but you still see no **`Using proxy:`** line, re-**`export`** and retry **`tile list`**; if still broken, ask the user to verify **`nc -vz FARM_HOST 15555`** from the workspace — only then fall back to **Fallback path** (SSH + **`--host`**).

**✅ Verified Working Commands (through AI agent proxy):**
- `python3 -m aiedbg --json tile list`
- `python3 -m aiedbg --json scan cores`
- `python3 -m aiedbg --json reg read 0 3 0x32004`
- `python3 -m aiedbg --json mem read 0 3 0x0 16`
- `python3 -m aiedbg --json reg read-mmio 0x20000332004`

**Division of labor**

| Who | What |
|-----|------|
| **Human / lab** | Start relay on farm: **`~/aiedbg-tcp-forward 15555 BOARD_IP 5555`** (optional **tmux**). **`nc -vz BOARD_IP 5555`** on farm; **`nc -vz FARM_HOST 15555`** from workspace. Recipe: [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md). |
| **AI / agent** | In workspace shell: **`export AIEDBG_PROXY_*`**, **`export BOARD_TYPE`**, **`cd`** clone, run **`python3 -m aiedbg --json …`**; confirm **`Using proxy:`**; **no SSH** per command. |

---

## VEK280 Setup

```bash
export AIEDBG_PROXY_HOST=chanterelle19
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1        # Critical for AI operations
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10      # VEK280 default IP
export AIE_GEN=2
cd /path/to/aiedbg
python3 -m aiedbg --json tile list
```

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

**Stop proxy routing:** `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT BOARD_TYPE BOARD_IP AIE_GEN`

---

## Attach this skill (Cursor / Copilot)

- User attaches **`@aie-debug-generalized.md`** (skill **`aie-debug-generalized`**). Prefer this file over long excerpts from **PROCESS** — that doc is the human checklist; this file is the **agent** spec.
- Configure for specific board: Set **`BOARD_TYPE`** (VCK190/VEK280/VEK385) and optionally override **`BOARD_IP`**.

## Purpose

After **`con`**, use **`aiedbg`** to read hardware state, map registers to the enable / config / **run** path, and name **actionable** code locations (not generic "check logs").

## When to use

- Stuck / hung after **`con`**; debug server on **TCP 5555**.
- You need evidence-backed root cause.
- Working with any supported board type (VCK190, VEK280, VEK385).

## Prerequisites

- Debug server up (**[PROCESS §B–§D](PROCESS_CHANGES_AND_TESTING.md)** or equivalent).
- Local **`aiedbg`** clone: **`python3 -m pip install --user ".[attach]"`** from repo root.
- **Preferred:** relay on farm + workspace can **`nc -vz FARM_HOST 15555`** and **`AIEDBG_PROXY_*`** + board config set for the agent shell. **Or:** farm **`REPO`** + SSH for **Part 2**.

---

## Part 1 — Farm relay (human) + laptop `aiedbg` (AI)

Same as **Primary path** above: relay on farm; agent uses **local** `python3 -m aiedbg` + **`AIEDBG_PROXY_*`** + board config. The steps below are the **repeatable** farm-side build/run and sanity checks.

### 1.1 Start or refresh the relay on the farm

Run on the **farm** (replace **`USER`**, **`FARM_HOST`**, **`BOARD_IP`** as needed). **Stop** an old listener on **15555** before rebuilding so you do not keep a stale binary or hit **`bind: Address already in use`**.

```bash
ssh USER@FARM_HOST
pkill -f 'aiedbg-tcp-forward.*15555' 2>/dev/null || true
cd ~/aiedbg && git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
```

**Run the relay** (leave this process running; use **tmux** if you want it to survive closing SSH):

**For VEK280:**
```bash
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```

Meaning of arguments: **`15555`** = listen port on the farm; **`10.10.70.10`** = VEK280 board IP; **`5555`** = debug server port.

**Sanity on the farm** (relay host must reach the board):

```bash
nc -vz 10.10.70.10 5555  # VEK280 board IP
```

**Sanity on the laptop** (must reach the farm listener):

```bash
nc -vz FARM_HOST 15555
```

### 1.2 Laptop: environment (every new shell)

```bash
cd /path/to/aiedbg
export AIEDBG_PROXY_HOST=chanterelle19  # VEK280 farm host
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1         # Critical for AI operations - prevents timeouts

# VEK280 configuration
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10        # VEK280 default IP
export AIE_GEN=2                   # AIE Gen2 for VEK280
```

### 1.3 Same rules as **Primary path** above

Confirm **`Using proxy:`** on stdout; **no SSH** per **`aiedbg`** command; **no** board **`--host` / `-t`** while **`AIEDBG_PROXY_*`** is set.

### 1.4 Connection Recovery (When aiedbg Commands Fail)

**If you see "connection closed" or "connection refused" errors:**

```bash
# 1. Test proxy connectivity first
nc -vz $AIEDBG_PROXY_HOST 15555

# 2. If proxy fails, restart it
ssh $USER@$AIEDBG_PROXY_HOST 'pkill -f aiedbg-tcp-forward || true'
ssh $USER@$AIEDBG_PROXY_HOST 'tmux kill-session -t aiedbgproxy || true'
ssh $USER@$AIEDBG_PROXY_HOST 'tmux new-session -d -s aiedbgproxy'
ssh $USER@$AIEDBG_PROXY_HOST 'tmux send-keys -t aiedbgproxy "~/aiedbg-tcp-forward 15555 $BOARD_IP 5555" Enter'

# 3. Verify recovery
sleep 2 && nc -vz $AIEDBG_PROXY_HOST 15555

# 4. Resume aiedbg commands
python3 -m aiedbg --json tile list
```

**Connection drops are normal during:**
- Long periods of inactivity
- Board resets or power cycles
- Farm host maintenance

**If proxy works but aiedbg still fails with "connection reset by peer":**
This means the debug server process crashed while the board stayed allocated.

```bash
# Check if debug server is responding
ssh $USER@$AIEDBG_PROXY_HOST 'nc -vz $BOARD_IP 5555'

# If "No route to host" or "Connection refused", restart debug server
cd /scratch/staff/sdas/aiedbg
AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board $BOARD_TYPE-4

# Alternative: Force onto specific A72 core
cd /scratch/staff/sdas/aiedbg
aiedbg-deploy --board $BOARD_TYPE-4 --apu-core 1
```

**Connection Troubleshooting Flowchart:**
```
aiedbg command fails
         ↓
1. nc -vz $AIEDBG_PROXY_HOST 15555
   ↓ FAIL → restart proxy (steps above)
   ↓ SUCCESS
2. ssh $USER@$AIEDBG_PROXY_HOST 'nc -vz $BOARD_IP 5555'
   ↓ FAIL → restart debug server (AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy)
   ↓ SUCCESS
3. Connection chain works → check aiedbg command syntax
```

**Always test with `nc -vz` before running extended aiedbg sessions.**

---

## Systematic Debugging Protocol

### Phase 0: Setup and path discovery

**0A — Workspace + farm relay (preferred for AI)**
Skip farm **`REPO`** discovery for routine debugging. Use the user's **local** `aiedbg` clone. Confirm **`AIEDBG_PROXY_HOST`** / **`AIEDBG_PROXY_PORT`** and board config are set, then:

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json tile list
```

Stdout must include **`Using proxy: …`**. If not, proxy env is missing or **`--host` / board `-t`** is overriding — fix before Phase 1.

### Phase 1: Hardware State Analysis

**Step 1: Basic connectivity and device scan**

With **`AIEDBG_PROXY_*`** + board config on the **workspace** (**Primary path** / **Part 1**):

```bash
cd /path/to/aiedbg && python3 -m aiedbg --json tile list
cd /path/to/aiedbg && python3 -m aiedbg --json scan cores
```

With **SSH to farm** and direct board IP (no proxy):

```bash
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
ssh FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP"
```

**Expected outputs:**
- Device structure (rows/cols, tile types)
- Core states: `"disabled"`, `"enabled"`, `"reset"`, etc.
- Core status register values

**VEK280 (AIE Gen2) Characteristics:**
- Typically 1600 tiles in 50x32 configuration
- Enhanced tile enable with more register options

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

Laptop + **`AIEDBG_PROXY_*`** + board config (same opcodes; **omit** **`--host`**):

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

### Phase 3: Map Hardware to Software Root Cause

**Diagnostic Matrix:**

| Core Status Pattern | Enable Events | Memory Content | Root Cause | Code Location |
|-------------------|---------------|----------------|------------|---------------|
| All `status=2` (Reset) | All `0x340C0=0` | `mem[0]=0` | **`run()` never called** | Host app missing `graph.run()` |
| All `status=2` (Reset) | `0x340C0≠0` configured | `mem[0]≠0` | **Broadcast enable failed** | `aeg_runtime_api.cpp:149` |
| All `status=2` (Reset) | `0x340C0=0` | `mem[0]≠0` | **Direct enable failed** | `aeg_runtime_api.cpp:170` |
| Mixed status values | Varies | Varies | **Partial enable failure** | Transaction/driver issue |

**VEK280 Considerations:**
- Enhanced tile enable with more register options
- Core diagnostic patterns consistent across tile array

## Key Register Reference

| Address | Name | Purpose | Normal Value | AIE Gen |
|---------|------|---------|--------------|---------|
| `0x32004` | Core Status | Primary diagnostic register | 0 (enabled) | All |
| `0x32000` | Core Control | Core enable control | Varies | All |
| `0x340C0` | Enable Event Config | Broadcast enable setup | 0 or event ID | All |
| `0x340B4` | Event Generate | Broadcast trigger | 0 | All |
| `0x340D0` | Program Counter | Execution state | >0 if running | All |

## Success Criteria
This skill identifies:
1. **Exact failure location** down to specific code lines
2. **Actionable fix** (not general "check logs" advice)
3. **Hardware evidence** supporting the diagnosis
4. **Verification method** to confirm resolution
5. **Board-specific context** for multi-platform debugging

## Implementation notes (AI)

- **VEK280 configuration:** Set **`BOARD_TYPE=VEK280`**, **`BOARD_IP=10.10.70.10`**, and **`AIE_GEN=2`** environment variables along with proxy configuration
- **Proxy visibility:** every **`aiedbg`** run with **`AIEDBG_PROXY_HOST`** set must print **`Using proxy: …`** before JSON — if missing, stop and fix env / overrides
- **No SSH per debug command** when **`AIEDBG_PROXY_*`** is set and board config is provided
- With relay up, follow **Primary path** / **Part 1**; **never** bypass with **`--host BOARD_IP`** or **`-t baremetal://BOARD_IP:5555`** unless intentionally going direct
- Always use **`--json`** for machine-readable output
- Sample multiple cores to distinguish patterns from isolated failures
- Cross-reference hardware state with software flow in `aeg_runtime_api.cpp`
- Provide specific line numbers and function names for fixes
- Include verification steps to confirm the diagnosis
- **VEK280 awareness:** AIE Gen2 debugging approach with enhanced tile capabilities
- Use aiedbg/core_status.py for decoding, then map to actual code locations
- Do not stop at "check logs" - provide exact file and line numbers where the issue originates

## AI Baseline Knowledge Reference

For complete success/failure baseline patterns and debugging methodology, see **aie-agent-setup.md** skill which provides:
- Complete success baseline patterns with expected JSON outputs
- Board-specific environment configuration
- Systematic debugging methodology
- Connection troubleshooting and recovery procedures

This skill focuses on the systematic debugging protocol and register analysis for investigating specific hardware states.