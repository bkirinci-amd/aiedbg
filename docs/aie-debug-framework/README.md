# AIEdbg — `docs/aie-debug-framework/`

Short technical supplements for **CLI contract**, **wire protocol**, and **product context**. The **user-facing** flow is in the repo root:

| Document | Role |
|----------|------|
| [`../../README.md`](../../README.md) | **Install** (`pip` from Git with **`aiedbg[attach]`**), **deploy** (`aiedbg-deploy` / `lab_deploy_cli` / `aie_debug_attach`), **run** commands, Claude Code prompt |
| [`../../README_Long.md`](../../README_Long.md) | Extended lab manual, **`--json`**, futures |
| [`../../architecture.md`](../../architecture.md) | System design, diagrams, wire protocol summary |
| [`../../buildfromsrc.md`](../../buildfromsrc.md) | Vitis / **aiebaremetal** builds, **`release/`** binaries |

## Install and deploy (confirmed vs this tree)

- **One `pip` line** (package name **`aiedbg`**, not `aie_debugger`):  
  `python3 -m pip install --user "aiedbg[attach] @ git+http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git"`  
  Append **`@branch`** to pin (e.g. **`@verified-tcp-flow`**). The **`[attach]`** extra installs **pexpect** for **`clients/aie_debug_attach.py`**.  
  The wheel **`force-include`s** **`scripts/lab_deploy_cli.py`** and **`clients/*.py`** next to the installed package so **`aiedbg-deploy`** works; it does **not** automatically ship **`release/*.elf`** unless you add those paths in **`pyproject.toml`** after the files exist.

- **Deploy + optional CLI on the farm:** **`aiedbg-deploy --farm-host HOST --board BOARD`** (or **`python3 scripts/lab_deploy_cli.py`** from a clone). Resolves debug-server **`--elf`** from **`release/resnet_debug_server_dual_apu.elf`** then **`example/resnet_debug_adapter/...`**. Add **`--then-cli --board-ip IP`** to SSH to the farm and run **`python3 -m aiedbg`** once (default **`scan cores --host IP`**); override with **`--aiedbg-args`**. Under the hood this invokes **`clients/aie_debug_attach.py`**.

## Committed here (recommended)

| File | Why keep it in git |
|------|---------------------|
| [**aiedbg-cli-spec.md**](aiedbg-cli-spec.md) | **Yes** — precise CLI contract; diff against `aiedbg/__main__.py` in review |
| [**aiedbg-low-level-api.md**](aiedbg-low-level-api.md) | **Yes** — normative wire format for `binary_protocol.h` / `debug_server.c` |
| [**aiedbg-existing-solutions-analysis.md**](aiedbg-existing-solutions-analysis.md) | **Yes** — how other debug stacks inform aiedbg and what to borrow |

## Optional local notes (not in git)

These filenames are **gitignored** so you can keep **private** scratchpads, team-specific checklists, or exports without polluting the branch:

- `aiedbg-architecture.md` — optional short summary (root `architecture.md` is canonical)
- `aiedbg-development-plan.md` — optional personal/team milestone tracker

Copy any template you need from the **Future complete architecture** section in root `architecture.md` or from **`README_Long.md`** (*Future implementation*).

## Maintenance rule

When you change the CLI or wire format, update **in the same PR**:

1. `aiedbg/__main__.py` (or protocol C sources)  
2. `aiedbg-cli-spec.md` and/or `aiedbg-low-level-api.md`  
3. Root **`README.md`**, **`README_Long.md`**, or **`architecture.md`** if user-visible behavior changes  
