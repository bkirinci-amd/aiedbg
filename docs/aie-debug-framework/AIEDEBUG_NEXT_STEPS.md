# AIEdbg — next steps (Claude / program brief)

**Audience:** Claude Code and engineers planning the path from this **TCP prototype** to the **AIEdbg** product.

**Read first (this repo):**

1. [README.md](README.md) — build, deploy, `USER@FARM_HOST`, SSH keys, client commands.
2. [TCP_WITH_AI_AGENT.md](TCP_WITH_AI_AGENT.md) — Claude playbook: `aie_debug_attach.py` + `ssh … resnet_binary_client.py`.
3. [aiedbg-architecture.md](../../docs/aie-debug-framework/aiedbg-architecture.md) — product architecture and roadmap.

**Upstream product doc:** [SSW-SIP/aiedbg `architecture.md`](https://gitenterprise.xilinx.com/SSW-SIP/aiedbg/blob/main/architecture.md) (internal).

---

## What already works (VEK280)

| Piece | Status |
|-------|--------|
| TCP server lwIP :5555 | HW |
| GET_DEVICE_INFO, READ_REG, READ_MEMORY | Validated vs XSDB |
| WRITE_REG | Implemented; silicon validation pending |
| `aie_debug_attach.py` | systest + TCL + TCP probe |
| SSH key bootstrap (`SSH_PASSWORD` once → `ssh-copy-id`) | Yes |
| Agent pattern | `ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP …"` |

---

## Not done yet

| Gap | Blocker |
|-----|---------|
| Dual-A72 (customer + debug server) | BSP / linker / boot |
| Halt / step / breakpoints | New opcodes + core control |
| aiedbg Python CLI | Phase 2 on top of this transport |
| XsdbBackend | Separate TCL backend |

---

## Phase 1 deliverables (planning)

1. Peer debugger comparison → `docs/plans/aiedbg-phase1-existing-solutions-analysis.md`
2. Development plan → `docs/plans/aiedbg-development-plan.md`
3. Low-level API spec → `docs/plans/aiedbg-low-level-api.md`

**Phase 2 starter:** Python `BaremetalBackend` + thin CLI against `BOARD_IP:5555`, then one knowledge module (e.g. tile map + raw `reg`).

---

## Dual-APU note

`--apu-mode free` in attach can **label** an idle core; full **BOOT.BIN** still resets the chip. True side-by-side A72 images need linker/BSP/network sharing work — future.

---

## For Claude: minimal command template

Replace `REPO`, `USER`, `FARM_HOST`, `BOARD`, `BOARD_IP` with the user’s values ([README.md](README.md)). (`--palip` is a legacy alias for `--farm-host`.)

```bash
cd REPO && python3 clients/aie_debug_attach.py --check-only --username USER --farm-host FARM_HOST
# if down:
cd REPO && python3 clients/aie_debug_attach.py --username USER --farm-host FARM_HOST \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN --board BOARD --board-ip BOARD_IP
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
```
