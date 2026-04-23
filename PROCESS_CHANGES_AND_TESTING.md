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
Read aiedbg/aiedbg_ai_agent.md. vek280-4 stuck after con. Debug :5555 at
10.10.70.10. Proxy muscaria18:15555; AIEDBG_PROXY_HOST/PORT on this laptop.
python3 -m aiedbg from this clone.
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

**Prereq:** Board **:5555** up (**B.2** or **D.1**).

**G.1** One-time on farm — **`proxy/proxy.c` is part of aiedbg** (not aiebaremetal). Missing under **`~/aiedbg`** ⇒ old/partial clone: **`git pull`**, re-clone, or **`scp …/proxy/proxy.c`**. If the farm only has a **pip** install, get the path with  
`python3 -c "import aiedbg, pathlib; print(pathlib.Path(aiedbg.__file__).parent.parent / 'proxy' / 'proxy.c')"` then **`gcc -o ~/proxy <that-path>`**.

```bash
ssh user@muscaria18
cd ~/aiedbg
test -f proxy/proxy.c && gcc -o ~/proxy proxy/proxy.c
```

**G.2** Each session — leave running (`tmux`/`screen`)

```bash
~/proxy 15555 10.10.70.10 5555
```

**C proxy:** `./proxy <listen> <board_ip> <remote_port>` — three args; binds all interfaces. Or `proxy/simple_proxy.py` / `python3 -m aiedbg.tcp_proxy` (see [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md)).

**G.3** Laptop

```bash
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
```

**G.4** Same *layout* as ResNet manual lab (optional): systest/XSDB (**a**), SSH `systest-client` + `connect com0` (**b**), second SSH + **`./proxy 15555 10.10.70.10 5555`** (**c**), XSDB `device program` + customer steps (**d**), COM0 (**e**). ResNet COM0 shows PHY/echo **:7**; aiedbg uses **:5555** on **10.10.70.10** and your app’s UART.

---

## H. Planned (`extended-features`)

- `aiedbg analyze stack` · `analyze locks` · `analyze dma` · `analyze dma-trace`

---

## Related

- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — spec index  
- [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md) — proxy variants  
- **README.md** · **buildfromsrc.md** · **architecture.md**  

Tests: `python3 -m pytest tests/test_simple_integration.py -v`
