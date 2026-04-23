# Farm TCP proxy — laptop → farm → board `:5555`

Replace **`USER`**, **`FARM_HOST`** (e.g. `muscaria18`), and **`10.10.70.10`** if your board uses another L2 address.

---

## Same idea as the ResNet lab proxy (different port)

| ResNet18 lab (aiebaremetal) | This doc (`aiedbg`) |
|----------------------------|---------------------|
| Second SSH to farm, **`gcc`** **`proxy.c`**, run **`./proxy`** so the host app can talk to the board over the network | Same: a **process on the farm** listens on a port your **laptop** can reach, and **forwards TCP** to the board |
| Your doc uses **COM / classification / other ports** | Here the back-end is always the **baremetal debug server** on **`10.10.70.10:5555`** |

**What “no SSH every time” means:** you **SSH to the farm once** (or use **tmux**) to **start the forwarder** and leave it running. After that, on the **laptop** you only run **`python3 -m aiedbg`** with **`AIEDBG_PROXY_*`** — **no SSH per `aiedbg` command**.  
(Deploying BOOT/ELF is still **XSDB / `aiedbg-deploy`** on the farm or from your usual flow — this file is only the **TCP path** for the debugger.)

---

## Before you start

1. Debug server is up on the board (**`10.10.70.10:5555`** typically).
2. On farm: `nc -vz 10.10.70.10 5555` works.
3. After the forwarder runs: on laptop `nc -vz FARM_HOST 15555` works.

---

## Follow this path (Option 1 — clone on farm)

**1. Farm — build once**

```bash
ssh USER@FARM_HOST
cd ~/aiedbg
git pull
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c
```

If **`proxy/proxy.c`** is missing after **`git pull`**, copy it from your laptop then on farm **`gcc -O2 -Wall -o ~/aiedbg-tcp-forward ~/proxy.c`**:

```bash
# laptop
scp /path/to/aiedbg/proxy/proxy.c USER@FARM_HOST:~/proxy.c
```

**2. Farm — start forwarder and leave it running**

```bash
ssh USER@FARM_HOST
tmux new -s aiedbgproxy
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
```

Detach tmux: **Ctrl+B** then **D**. Reattach later: `tmux attach -t aiedbgproxy`  
Meaning: **listen `15555` on the farm** → **forward to board `10.10.70.10:5555`**.

**3. Laptop — every `aiedbg` session (no SSH for these commands)**

```bash
export AIEDBG_PROXY_HOST=FARM_HOST
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json tile list
```

Do **not** use **`--host 10.10.70.10`** or **`-t baremetal://10.10.70.10:5555`** if you want traffic to go **through** the proxy (those talk straight to the board).

Stop using the proxy: `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT`

---

## Alternatives (only if you prefer not to use the C binary)

- **Python relay (needs `aiedbg` on farm):**  
  `python3 -m aiedbg.tcp_proxy --listen 0.0.0.0:15555 --remote 10.10.70.10:5555`
- **`socat`:**  
  `socat TCP-LISTEN:15555,fork,reuseaddr TCP:10.10.70.10:5555`
- **From clone, no compile:**  
  `cd ~/aiedbg && python3 proxy/simple_proxy.py 0.0.0.0:15555 10.10.70.10:5555`

---

## If it breaks

- **`gcc: proxy/proxy.c: No such file`** → wrong branch / old clone: **`git pull`**, or **`scp`** `proxy.c` to **`~/proxy.c`** and **`gcc … ~/proxy.c`**.
- **`Connection refused`** from laptop → forwarder not running, or listen was **`127.0.0.1`** only → use **`0.0.0.0`** in the alternatives above, or keep the **C** forwarder from step 1.

---

## See also

- [PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md) §G  
- `aiedbg/__main__.py` — `AIEDBG_PROXY_HOST` / `AIEDBG_PROXY_PORT` (default **`15555`**)
