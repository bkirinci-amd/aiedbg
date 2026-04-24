# Farm TCP proxy: 
Establish connection with farm with proxy to use aiedbg tool without needing to ssh for every command

## Steps (do in order)

### 1. Build the forwarder

```bash
ssh USER@muscaria18
cd ~/aiedbg
git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
```

### 2 — Farm: run the relay
```bash
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```
**Leave this SSH session open** until you are done debugging from the laptop.

Or if you want to close SSH and keep the relay running:
**Option B: Use tmux**

**tmux** is a terminal multiplexer: it keeps a shell (and your forwarder) running **on the farm** in a background **session**, so you can disconnect SSH or **detach** without killing the relay.

1. `ssh USER@FARM_HOST`
2. `tmux new -s aiedbgproxy`
3. Run: `~/aiedbg-tcp-forward 15555 10.10.70.10 5555`
4. Press **Ctrl+b**, then press **d**. You can now `exit` SSH, the relay will stay up.
5. Go to **step 3**.
6. Later: `ssh USER@FARM_HOST` → `tmux attach -t aiedbgproxy` → **Ctrl+C** to stop the relay when finished.

### 3 — Laptop: use `aiedbg` through the farm

Run **after** step **2** is running (relay stays on the farm; **no** SSH to the farm for each `aiedbg` command).

In **the same shell** where you (or an AI agent in Cursor) will run **`aiedbg`** — your **laptop / workspace** must reach **`FARM_HOST:15555`** (not the board IP directly):

```bash
export AIEDBG_PROXY_HOST=muscaria18   # or your farm hostname
export AIEDBG_PROXY_PORT=15555
nc -vz muscaria18 15555               # must succeed before aiedbg

cd /path/to/aiedbg
python3 -m aiedbg --json tile list   # expect "Using proxy:" then JSON
```

**AI / Cursor:** any terminal the agent uses needs **`export AIEDBG_PROXY_*`** (or **`python3 -m aiedbg -t baremetal://FARM_HOST:15555 …`**) in **that** session. The agent does **not** need SSH to the farm for each command — only the relay process must stay up on the farm. **Do not** pass **`--host 10.10.70.10`** while **`AIEDBG_PROXY_HOST`** is set (it bypasses the relay). More detail: [aie-debug-vek280.md](../../aie-debug-vek280.md).
