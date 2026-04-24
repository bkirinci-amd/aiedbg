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

**Deploy** (second farm host ⇒ console 2 COM0 + console 3 elf XSDB)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 60 \
  --keep-alive
```

**COM0:** A **background thread** reads console 2 the whole time. After **`con`**, capture runs until UART is **quiet** for **`--com0-idle-seconds`** or the **`--com0-seconds`** window ends — **whichever first**. Default **`--com0-idle-seconds 0`** = use the **full** **`--com0-seconds`** wall-clock window (PS UART often stays silent several seconds after **`con`** before boot / **Test Passed** lines). Set **`--com0-idle-seconds`** > **0** (e.g. **2**) only if you want to **stop early** once UART goes idle. Raise **`--com0-seconds`** as a **safety cap** for very chatty apps.

At keep-alive: press **Enter** to exit systest/XSDB.

---

## C. Hang lab (optional)

1. In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`.
2. Repeat **B** build and deploy.
3. At keep-alive: **do not** press **Enter** yet keep the board connection up

---

## D. Attach debug server (board already has BOOT + customer)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

---

## E. Farm TCP proxy — Setup: [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md).

---

## F. Run `aiedbg` (laptop → farm relay → board **:5555**)

```bash
cd /path/to/aiedbg

# Device geometry + tile kinds
python3 -m aiedbg --json tile list

# Core status on every AIE tile
python3 -m aiedbg --json scan cores

# Tile register read — replace COL ROW ADDR (example: tile col 0, row 3)
python3 -m aiedbg --json reg read 0 3 0x32004

# Tile register write — only when you intend to change HW
# python3 -m aiedbg --json reg write COL ROW ADDR VALUE

# MMIO read — replace FULLADDR (example)
python3 -m aiedbg --json reg read-mmio 0x20000332004

# MMIO write — only when you intend to change HW
# python3 -m aiedbg --json reg write-mmio FULLADDR VALUE

# Tile memory read — replace COL ROW START NWORDS (≤256 words/request; START = word offset)
python3 -m aiedbg --json mem read 0 3 0x0 16
```
---

## G. Debugging with AI agents

Open a new agent chat and paste (edit **board**, **farm**, **IP**, **user**):

```text
See skill aie-debug-vek280.md. The AIE app on vek280-4 is stuck after con.
The debug server is at 10.10.70.10:5555. Use python3 -m aiedbg to read AIE state and infer root cause from registers.
```

After the agent narrows the cause, apply fixes and rerun your board flow to confirm.

---

## Related

- [aie-debug-vek280.md](aie-debug-vek280.md) — agent-oriented relay + `aiedbg` + register workflow  
- [aiedbg/aiedbg_ai_agent.md](aiedbg/aiedbg_ai_agent.md) — farm SSH, flag order, copy-paste reads  
- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — CLI and wire-format index  
- [docs/aie-debug-framework/aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md) — **`--host`** placement, **`-t`**, proxy env
- [docs/examples/farm-proxy-setup.md](docs/examples/farm-proxy-setup.md) — farm TCP relay  
- **buildfromsrc.md** — server ELF (§1), testkernel (§2.1), manual flow (§2.2)  
- **architecture.md** — design, wire protocol, lab stack  