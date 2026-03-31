# Claude Code — VEK280 TCP AIE debug

**You only have non-interactive Shell.** Use one command per call. Do not open interactive SSH or XSDB.

---

## 1. Substitute these (get values from the user if needed)

| Name | What it is |
|------|------------|
| `REPO` | Root of the **aiebaremetal** git clone |
| `USER` | SSH username on the **farm host** (use `whoami` if unsure) |
| `muscaria18` | Farm host hostname or IP (default: `muscaria18`). Same as `--farm-host`. **Not** `BOARD_IP`. |
| `BOARD` | Systest board name (default: `vek280-4`) |
| `BOARD_IP` | Board IPv4 from firmware `main.c` (default: `10.10.70.10`) — **not** the farm host |

**SSH:** Every remote client line is `ssh USER@muscaria18 "…"`.

**Keys:** First-time setup may need `export SSH_PASSWORD='…'` once while running attach (see [README.md](README.md)). After `ssh-copy-id`, omit it.


**Double-check these:**
- No route / ping fails from muscaria18 to BOARD_IP → Board is off, wrong IP, or image not booted. Redeploy with step 2B or check the serial console (com0).
- `--info` works but `--read` hangs → Bad MMIO address or hardware stall. Use `--read-reg COL ROW OFFSET` instead of a full address.
- `~/resnet_binary_client.py` missing on muscaria18 → Copy it: `cp REPO/clients/resnet_binary_client.py ~/` or rerun the attach script.
---

## 2. Three-step flow

**A — Is TCP already up?**

```bash
python3 REPO/clients/aie_debug_attach.py --check-only --username USER --farm-host muscaria18
```

**B — If not: deploy BOOT.BIN** (minutes; powers board, XSDB programs, probes TCP)

```bash
cd REPO && python3 clients/aie_debug_attach.py --username USER --farm-host muscaria18 \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN --board BOARD --board-ip BOARD_IP
```

**C — Read AIE registers** (repeat; farm host must reach `BOARD_IP`; write support is work in progress)

```bash
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
```

Tile **(0,3)** core status: use **`0x20000332004`** or `--read-reg 0 3 0x32004`.  
**Avoid `0x20000600032004` for (0,3)** — wrong decode (shim), can hang the server.

More:

```bash
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1F000"
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1DE00"
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
```

MMIO: `0x20000000000 + (col<<25) + (row<<20) + offset`

---

## 2b. Don't stop at registers — find the root cause in code

Register reads tell you the hardware symptom. **Your job is not done until you find the source-code cause.** Do not list generic next steps for the user — investigate them yourself.

After each register finding:
1. Form a hypothesis from the hardware state
2. Search the application source code (graph files, host files, kernel `.cc` files) for the API call or logic that should have produced the expected state
3. Find the specific file and line, then report it with a fix

Do not report "check the logs" or "verify the configuration" — actually do those things. Use `Grep` and `Read` on the codebase. The AIE graph API calls to search for include `gr.run`, `gr.init`, `gr.end`, `gr.wait`, `gm2aie_nb`, `aie2gm_nb`, and lock acquire/release in kernel code.