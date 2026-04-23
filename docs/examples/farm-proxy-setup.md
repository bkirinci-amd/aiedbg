# Farm TCP proxy — laptop → farm → board `:5555`

Replace **`USER`**, **`FARM_HOST`**, and **`10.10.70.10`** if your lab differs.

**Prereq:** Board already runs the **debug server on `10.10.70.10:5555`** (e.g. after [PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md) **§B** or **§D** — BOOT + customer + debug ELF).

---

## Why tmux is mentioned (optional; same role as “leave `./proxy` running”)

**tmux** keeps a **shell session on the farm** (and any program you started inside it) **running after you disconnect SSH**.

| Without tmux | With tmux |
|--------------|-----------|
| You run **`~/aiedbg-tcp-forward …`** in plain SSH. **Closing SSH usually kills the forwarder.** | You run the forwarder **inside tmux**, then **detach**. **Closing SSH does not kill the forwarder.** |
| Same idea as ResNet: you **leave the SSH window open** while you use the client elsewhere. | Same forwarder process; you can **log out of the farm** and use the **laptop** freely. |

**Reattach** (`tmux attach -t aiedbgproxy`) when you SSH to the farm again to **see output** or **Ctrl+C** to stop the relay.

**You do not have to use tmux.** If you are fine leaving one SSH window open for the whole debug session, use **path A** below.

---

## Steps (do in order)

### 1 — Farm: build the forwarder

```bash
ssh USER@FARM_HOST
muscaria18
cd ~/aiedbg
git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c
```

### 2 — Farm: run the relay (pick **A** or **B**)

The relay is this process (same idea as ResNet **`./proxy`** — it must **stay running** while you use **`aiedbg` on the laptop**):

```bash
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```

| Argument | Meaning |
|----------|--------|
| `15555` | Farm **listens** here (laptop uses this port). |
| `10.10.70.10` | Board **L2 IP** to forward **to**. |
| `5555` | **Debug server** port on the board. |

**A — No tmux (simplest; like leaving `./proxy` in an open terminal)**

1. `ssh USER@FARM_HOST`
2. Run: `~/aiedbg-tcp-forward 15555 10.10.70.10 5555`
3. **Leave this SSH session open** until you are done debugging from the laptop.
4. Go to **step 3**.

**B — tmux (use if you want to close SSH and keep the relay running)**

1. `ssh USER@FARM_HOST`
2. `tmux new -s aiedbgproxy`
3. Run: `~/aiedbg-tcp-forward 15555 10.10.70.10 5555`
4. When it is running: **Ctrl+B**, then **D** (detach). `exit` SSH if you want — relay stays up.
5. Go to **step 3**.
6. Later: `ssh USER@FARM_HOST` → `tmux attach -t aiedbgproxy` → **Ctrl+C** to stop the relay when finished.

### 3 — Laptop: use `aiedbg` through the farm

Run **after** step **2** is running.

```bash
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json tile list
```

**omit** `--host 10.10.70.10` and **`-t baremetal://10.10.70.10:5555`** when using the proxy (they bypass it).  
Stop using proxy: `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT`

---

## Using `aiedbg` with the proxy (after step 3)

Keep **`AIEDBG_PROXY_HOST`** / **`AIEDBG_PROXY_PORT`** set in the **same laptop shell** for every command below. Traffic is **laptop → farm relay → board :5555**; **`aiedbg`** prints **`Using proxy: FARM_HOST:15555`** on **stdout** (same stream as normal `print` output — not stderr) when those env vars are used.

**Do not** pass **`--host 10.10.70.10`**, **`-t baremetal://10.10.70.10:5555`**, or **`AIEDBG_TARGET`** to the board if you intend to use the relay — those force a **direct** TCP path from the laptop.

| What | Example (proxy env set) |
|------|-------------------------|
| Help | `python3 -m aiedbg --help` |
| Tiles | `python3 -m aiedbg --json tile list` |
| Core scan | `python3 -m aiedbg --json scan cores` |
| Reg (tile) | `python3 -m aiedbg --json reg read COL ROW ADDR` |
| Reg (MMIO) | `python3 -m aiedbg --json reg read-mmio FULLADDR` |
| Mem | `python3 -m aiedbg --json mem read COL ROW ADDR NWORDS` |

**`--json`** is only output format; you can drop it for human-readable text. **`--host` / `--port`** on subcommands go **before** `read` / `write` (see [aiedbg-cli-spec.md](../aie-debug-framework/aiedbg-cli-spec.md)). To talk to the **farm listener** explicitly instead of env: e.g. `python3 -m aiedbg tile list --host FARM_HOST --port 15555`.

**Direct board** (laptop routes to L2, no relay): `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT` then e.g. `python3 -m aiedbg --json tile list --host 10.10.70.10`.

---

## Check (after step 2 is running)

**A — On farm:** `nc -vz 10.10.70.10 5555` → must succeed.  
**B — On laptop:** `nc -vz FARM_HOST 15555` → must succeed.  
**C — On laptop:** step **3** prints JSON.

---

## Alternatives (no `gcc`)

- `python3 -m aiedbg.tcp_proxy --listen 0.0.0.0:15555 --remote 10.10.70.10:5555`  
- `socat TCP-LISTEN:15555,fork,reuseaddr TCP:10.10.70.10:5555`  
- `cd ~/aiedbg && python3 proxy/simple_proxy.py 0.0.0.0:15555 10.10.70.10:5555`

---

## If it breaks

- **`gcc: proxy/proxy.c: No such file`** → **`git pull`** (branch with **`proxy/`**) or **`scp`** + **`gcc ~/proxy.c`**.  
- **Laptop `Connection refused`** → relay not running, wrong port, or listen **`127.0.0.1`** only → use **`0.0.0.0`** in Alternatives.  
- **Laptop `Connection reset by peer` / errno 104** while the farm prints **`New connection`** → relay was exiting before finishing the TCP copy (fixed in current **`proxy/proxy.c`**): **`git pull`**, re-run **`gcc …`**, restart **`~/aiedbg-tcp-forward`** on the farm.

---

## See also

- [PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md) §F (farm relay setup) · §G (`aiedbg` on laptop via proxy)  
- `aiedbg/__main__.py` — `AIEDBG_PROXY_HOST` / `AIEDBG_PROXY_PORT` (default **`15555`**)  
- ResNet lab (other ports / COM0): aiebaremetal `example/example_ai_model/aeg/res18sw/README.MD`
