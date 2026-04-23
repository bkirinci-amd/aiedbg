# aiedbg: VEK280 walk through

---

## A. Install

**A.1** Clone

```bash
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
```

**A.2**

```bash
python3 -m pip install --user ".[attach]"
```

**A.3**

```bash
aiedbg --help
aiedbg-deploy --help
```

---

## B. testkernel: build and deploy

**B.1** Build (**aiebaremetal**, `example/testkernel`)

```bash
cd example/testkernel
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

**B.2** Deploy (**aiedbg**; second farm host ⇒ console 2 COM0 + console 3 customer XSDB)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25 \
  --keep-alive
```

Press **Enter** at keep-alive to exit systest/XSDB.

---

## C. Hang lab (optional)

**C.1** In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`.

**C.2** Same as **B.1**.

**C.3** Same as **B.2**; skip **Enter** at keep-alive if attaching debug next.

---

## D. Attach debug server

**D.1**

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

**D.2** With **G.2–G.3** done (forwarder up, laptop `AIEDBG_PROXY_*` set):

```bash
python3 -m aiedbg --json tile list
```

Direct L2 from laptop (has route): `--host 10.10.70.10`. From farm shell: `python3 -m aiedbg --json tile list --host 10.10.70.10`.

---

## E. Agent handoff (paste)

```text
vek280-4 stuck after con. Debug :5555 at 10.10.70.10. Farm proxy muscaria18:15555;
set AIEDBG_PROXY_HOST / AIEDBG_PROXY_PORT on laptop (see §G). python3 -m aiedbg from clone.
Full proxy steps: docs/examples/farm-proxy-setup.md
```

---

## F. CLI (quick)

**Proxy:** `AIEDBG_PROXY_*` set → omit `--host` (or `--host <farm> --port 15555`). **`--host 10.10.70.10`** = direct L2, bypasses proxy.

| Command | Purpose |
|--------|---------|
| `python3 -m aiedbg --json tile list` | Tiles |
| `python3 -m aiedbg --json scan cores` | Cores |
| `python3 -m aiedbg --json reg read COL ROW ADDR` | Tile reg |
| `python3 -m aiedbg --json reg read-mmio FULLADDR` | MMIO |
| `python3 -m aiedbg --json mem read COL ROW ADDR NWORDS` | Mem (≤256 words) |

Direct L2 examples: add `--host 10.10.70.10` to each subcommand (see [docs/aie-debug-framework/aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md) for `--host` **before** `read`).

---

## G. Farm TCP proxy + laptop

**Canonical steps (all variants, no package on farm, paths):**  
[docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md)

**Prereq:** Board **:5555** up (**B.2** or **D.1**). Farm: `nc -vz 10.10.70.10 5555` OK.

**G.0 — Repo root**  
Not the inner Python package dir. Use the clone root where **`proxy/proxy.c`** and **`pyproject.toml`** exist (often `~/aiedbg` if you cloned there). Check: `test -f proxy/proxy.c`.

**G.1 — Farm: build C forwarder**

```bash
ssh USER@FARM_HOST
cd /path/to/aiedbg/repo/root    # G.0
test -f proxy/proxy.c || exit 1
gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c
```

No clone on farm → `scp` **`proxy/proxy.c`** (and optionally **`proxy/simple_proxy.py`**) from laptop, then `gcc -o ~/aiedbg-tcp-forward ~/proxy.c` on farm. See examples doc **§2C / §2E**.

**G.2 — Farm: run (keep alive in tmux)**

```bash
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
# args: LISTEN_PORT BOARD_L2 DEBUG_PORT
```

```bash
tmux new -s aiedbgproxy
~/aiedbg-tcp-forward 15555 10.10.70.10 5555
# detach: Ctrl+B  then  D
```

**G.3 — Laptop**

```bash
export AIEDBG_PROXY_HOST=FARM_HOST    # e.g. muscaria18
export AIEDBG_PROXY_PORT=15555
nc -vz "$AIEDBG_PROXY_HOST" "$AIEDBG_PROXY_PORT"
python3 -m aiedbg --json tile list
```

Omit `--host` / `-t baremetal://10.10.70.10:5555` when using proxy env (those bypass proxy). Unset: `unset AIEDBG_PROXY_HOST AIEDBG_PROXY_PORT`.

**G.4 — ResNet lab analogy (aiebaremetal)**  
`example/example_ai_model/aeg/res18sw/README.MD` — same “jump host + forward” idea; ResNet uses other ports; **aiedbg** = **:5555** on **10.10.70.10**.

---

## H. Planned (`extended-features`)

- `aiedbg analyze stack` · `analyze locks` · `analyze dma` · `analyze dma-trace`

---

## Related

- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — spec index  
- [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md) — proxy variants  
- **README.md** · **buildfromsrc.md** · **architecture.md**  

Tests (from repo root): `python3 -m pytest tests/ -q`
