# Farm TCP proxy (laptop → farm host → board :5555)

When your laptop cannot reach the board’s L2 (**`10.10.70.10:5555`**) directly, run a TCP forwarder on a farm machine (for example **muscaria18**) and point **`aiedbg`** at that listener with **`AIEDBG_PROXY_*`**.

## 1. Build the C proxy on the farm

**`proxy/proxy.c`** ships with the **aiedbg** repo (and with recent wheels under **`site-packages/proxy/`**). From a clone that contains **`proxy/proxy.c`**:

```bash
cd /path/to/aiedbg
gcc -o proxy proxy/proxy.c
```

You may prefer **`gcc -o ~/proxy proxy/proxy.c`** and run **`~/proxy`** instead.

**Arguments (three):** **`./proxy <listen_port> <board_ip_or_host> <remote_port>`**

Example — listen on **15555** on all interfaces, forward to the board debug server:

```bash
./proxy 15555 10.10.70.10 5555
```

If **`proxy/proxy.c`** is missing, **`git pull`** in the clone, **`scp`** the file from your dev tree, or locate the wheel copy:

```bash
python3 -c "import aiedbg, pathlib; print(pathlib.Path(aiedbg.__file__).parent.parent / 'proxy' / 'proxy.c')"
```

## 2. Python alternatives (same topology)

```bash
python3 /path/to/aiedbg/proxy/simple_proxy.py 0.0.0.0:15555 10.10.70.10:5555
```

```bash
python3 -m aiedbg.tcp_proxy --listen 0.0.0.0:15555 --remote 10.10.70.10:5555
```

## 3. Laptop: env vars for **`aiedbg`**

```bash
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
```

Then run **`aiedbg`** / **`python3 -m aiedbg`** **without** **`--host`** targeting the board — traffic goes to **`$AIEDBG_PROXY_HOST:$AIEDBG_PROXY_PORT`**, which relays to **`:5555`** on the board.

**Override:** explicit **`--host`** / **`--target`** wins over **`AIEDBG_PROXY_*`** (direct TCP to that host).

## 4. References

- **[PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md)** — section **G** (farm proxy + laptop).
- **`aiedbg/__main__.py`** help epilog points here; there is **no** **`aiedbg proxy`** subcommand.
