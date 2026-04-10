# aiedbg

**aiedbg** is host-side Python tooling for **AMD AIE** on Versal: a baremetal **TCP :5555** debug server on the board (typical lab layout: customer app on **A72 #0**, server on **A72 #1**) and a **`aiedbg` CLI** you run from a **farm host** or over **SSH** to inspect tiles, core status, and registers.
---

## Install

**1.** Clone the repo:

```bash
git clone http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
```

**2.** Install the **`aiedbg`** package from that tree. Extra **`[attach]`** adds **pexpect**, required for **`clients/aie_debug_attach.py`** and deploy.

```bash
python3 -m pip install --user ".[attach]"
```

**3.** Check entry points:

```bash
aiedbg --help
aiedbg-deploy --help
```

After **`git pull`**, run **`pip install --user --upgrade ".[attach]"`** again so the installed **`scripts/lab_deploy_cli.py`** matches the tree (entry points read from **site-packages**, not your working copy).

---

## Prebuilt ELF (`release/`): The debug server you load on the board is **`release/resnet_debug_server_dual_apu.elf`**
To build or refresh, reference: **[buildfromsrc.md](buildfromsrc.md)**.

---

## Deploy

Give the **farm host** and **systest board name**. The flow loads the debug-server ELF (XSDB / systest), checks **:5555**, and copies **`resnet_binary_client.py`** to **`~/`** on the farm for ad hoc TCP checks.

| Piece | Role |
|------|------|
| **`aiedbg-deploy`** | Console script after **`pip install`**; executes **`scripts/lab_deploy_cli.py`**. |
| **`python3 scripts/lab_deploy_cli.py`** | Same behavior from a **clone** (run at **repo root**). |
| **`clients/aie_debug_attach.py`** | Underlying attach (farm SSH, board, ELF load); can be run directly. |

```bash
# From somewhere under your clone (so release/ is found — see note below):
aiedbg-deploy --farm-host muscaria18 --board vek280-4
# Always uses the clone as repo root:
python3 scripts/lab_deploy_cli.py --farm-host muscaria18 --board vek280-4
```

**Finding the ELF:** **`aiedbg-deploy`** runs the **pip-installed** `lab_deploy_cli.py`. It looks for **`release/resnet_debug_server_dual_apu.elf`** under an **aiedbg** repo root detected from your **current working directory** (walks upward for **`pyproject.toml`** + **`scripts/`** + **`clients/`**). Use **`cd` into the clone** before **`aiedbg-deploy`**, or pass **`--elf /path/to/release/resnet_debug_server_dual_apu.elf`**. If you still see *No debug server ELF found*, refresh the install (**`pip install --user --upgrade ".[attach]"`** from the clone) — an older wheel may lack that discovery logic.

After attach, open a CLI on the farm in one step (**`aiedbg`** must be installed there). **`--board-ip`** sets the default **`scan cores --host …`** (override with **`--aiedbg-args`**):

```bash
aiedbg-deploy --farm-host muscaria18 --board vek280-4 --then-cli --board-ip 10.10.70.10
```

Full boot (**BOOT.BIN** + customer ELF + server ELF) uses **`clients/aie_debug_attach.py`** with **`--boot-bin`** / **`--customer-elf`**; see **[buildfromsrc.md](buildfromsrc.md)** and **[README_Long.md](README_Long.md)**.

---

## Run a command

```bash
ssh muscaria18 'python3 -m aiedbg scan cores --host 10.10.70.10'
```

Put **`--host`** before **`read`** / **`write`** on **`reg`** / **`mem`**. JSON output: **`python3 -m aiedbg --json …`**. If the package is not on the farm, use the script placed by attach: **`python3 ~/resnet_binary_client.py BOARD_IP --info`**.

---

## Claude Code (remote debug)

**Remote debug with Claude Code:** point the agent at **`example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`**, then give farm host, board name, and board IP so it can use SSH and the TCP client. Example instruction:

```text
Read example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md. The AIE app on vek280-4 is stuck. The debug server is at 10.10.70.10. Farm host muscaria18. Use the TCP tools to read AIE registers and find the root cause.
```

---

**[README_Long.md](README_Long.md)** · **[architecture.md](architecture.md)** · **[docs/aie-debug-framework/](docs/aie-debug-framework/)**

Copyright © 2026 Advanced Micro Devices, Inc.
