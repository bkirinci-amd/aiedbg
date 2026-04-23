# aiedbg — VEK280 flow (install → deploy → attach → farm relay → `aiedbg` on laptop)

Replace **`vek280-4`**, **`/path/to/aiedbg`**, **`/path/to/aiebaremetal`**, and **`USER@FARM_HOST`** as needed.

---

## A. Install

```bash
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
python3 -m pip install --user ".[attach]"
aiedbg --help
aiedbg-deploy --help
```

---

## B. testkernel: build (aiebaremetal) and deploy

**Build**

```bash
cd /path/to/aiebaremetal/example/testkernel
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

**Deploy** (second farm host ⇒ console 2 COM0 + console 3 customer XSDB)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25 \
  --keep-alive
```

At keep-alive: press **Enter** to exit systest/XSDB.

---

## C. Hang lab (optional)

1. In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`.
2. Repeat **B** build and deploy.
3. At keep-alive: **do not** press **Enter** yet if you will attach debug next (**D**).

---

## D. Attach debug server (board already has BOOT + customer)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

---

## F. Farm TCP proxy — setup (SSH to farm **only** for the relay)

Use this when the **laptop cannot route** to **`10.10.70.10`** but a **farm host** can.

**Prereq:** Debug server on **`10.10.70.10:5555`** (after **B** or **D**). On the farm: `nc -vz 10.10.70.10 5555` must succeed.

**On the farm** (one-time build per clone update, then leave the relay running):

1. `ssh USER@FARM_HOST`
2. `cd /path/to/aiedbg && git pull`
3. `gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c`  
   If **`proxy/proxy.c`** is missing: `scp /path/to/aiedbg/proxy/proxy.c USER@FARM_HOST:~/proxy.c` then `gcc -O2 -Wall -o ~/aiedbg-tcp-forward ~/proxy.c`
4. Run the relay and **keep it running** (plain SSH session **or** tmux — see [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md)):  
   `~/aiedbg-tcp-forward 15555 10.10.70.10 5555`

Full walkthrough (tmux vs no tmux, `nc` checks, Python/socat alternatives): [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md).

**Stop here for setup.** All **`aiedbg`** use in **§G** runs on the **laptop** with **no** SSH to the farm for each command.

---

## G. `aiedbg` on the laptop through the proxy (no farm SSH per command)

After **§F** is running, work from a **laptop** terminal. You **do not** SSH to the farm to run **`python3 -m aiedbg`** — traffic goes **laptop → `FARM_HOST:15555` → relay → board :5555**.

**1. In that laptop shell (once per session):**

```bash
export AIEDBG_PROXY_HOST=FARM_HOST
export AIEDBG_PROXY_PORT=15555
```

**2. Run `aiedbg` locally** (you should see a **`Using proxy: FARM_HOST:15555`** line on **stdout** when the proxy env is picked up):

| Command |
|---------|
| `python3 -m aiedbg --json tile list` |
| `python3 -m aiedbg --json scan cores` |
| `python3 -m aiedbg --json reg read COL ROW ADDR` |
| `python3 -m aiedbg --json reg read-mmio FULLADDR` |
| `python3 -m aiedbg --json mem read COL ROW ADDR NWORDS` |

**Rules:** With proxy env set, **omit** `--host` / `-t baremetal://10.10.70.10:5555` / **`AIEDBG_TARGET`** to the board — they **bypass** the relay. **`--host` placement** (when talking direct to L2): [docs/aie-debug-framework/aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md). More examples: [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md#using-aiedbg-with-the-proxy-after-step-3).

**Direct L2** (laptop reaches board, no relay): `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT` then e.g. `python3 -m aiedbg --json tile list --host 10.10.70.10`

### Context to give an AI assistant (debug without SSH to the farm)

Paste something like this so tooling reasons about **laptop-side** `aiedbg` only (relay already assumed up):

```text
Farm TCP relay is already running: laptop:15555 path is FARM_HOST:15555 -> board 10.10.70.10:5555.
In every shell where you run aiedbg, use:
  export AIEDBG_PROXY_HOST=<farm hostname>
  export AIEDBG_PROXY_PORT=15555
Run only: python3 -m aiedbg ... from the laptop repo clone. Do not suggest SSH to the farm to execute aiedbg or to triage tile/reg/mem; use local commands and the leading stdout line "Using proxy:" to confirm the client is using the relay. Do not pass --host 10.10.70.10 or -t baremetal://10.10.70.10:5555 while those exports are set. If the relay is down, say so and point to PROCESS_CHANGES_AND_TESTING.md section F (farm host), not to running aiedbg on the farm.
```

Replace **`<farm hostname>`** with the real **`FARM_HOST`**. Use this when you want root-cause work (tile list, scan, reg/mem) **from the laptop** without round-tripping through farm shell commands.

---

## Related

- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md)  
- [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md)  
- **README.md** · **buildfromsrc.md**

```bash
cd /path/to/aiedbg && python3 -m pytest tests/ -q
```
