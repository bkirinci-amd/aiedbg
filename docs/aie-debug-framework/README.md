# AIEdbg — `docs/aie-debug-framework/`

Supplements for CLI and wire format. **Getting started** (pip, farm deploy, TCP run): **[README.md](../../README.md)**. **Build server + testkernel artifacts from source:** **[buildfromsrc.md](../../buildfromsrc.md)**.

## End-to-end flow (current)

1. **Install** — `pip install ".[attach]"` adds **pexpect** for farm scripts.
2. **Farm XSDB** (board not yet running your TCP server):
   - **`aiedbg-deploy`** — **`--board`**, **`--boot-bin`**, **`--customer-elf`**; farm host for SSH checks from **`cluster-ping`** on **`--board`**. **Full** deploy + **:5555** check: **[README.md](../../README.md#deploy-debugger)** → **`lab_deploy_cli.py`** → **`clients/aie_debug_attach.py`**.
   - **Customer-only** (BOOT + customer on **A72 #0**, no debug server): **[buildfromsrc.md](../../buildfromsrc.md#22-deploy-application-to-board)** — **`aiedbg-deploy --customer-only`** → **`scripts/deploy_customer_lab.py`**. Optional **COM0**: **`AIEDBG_COM0_HOST`** / **`--com0-farm-host`**, **`--com0-seconds`**, **`--com0-live`** (default: deferred **XSDB + UART** transcript after the post-**`con`** wait).
3. **Host TCP** — **`aiedbg`** / **`python3 -m aiedbg`** against **:5555** (no XSDB needed for queries). **`clients/resnet_binary_client.py`** — same protocol, copy to **`~/`** for farm one-liners.

| Document | Role |
|----------|------|
| **[README.md](../../README.md)** | Install, deploy, run |
| **[buildfromsrc.md](../../buildfromsrc.md)** | Build artifacts; **customer-only** farm boot |
| **[architecture.md](../../architecture.md)** | Lab stack, **TCP opcodes ↔ tools** |
| **[example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md](../../example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md)** | Farm + **`aiedbg --json`** for AI agents |
| **[aiedbg-cli-spec.md](aiedbg-cli-spec.md)** | **`aiedbg`** invocation contract (`aiedbg/__main__.py`) |
| **[aiedbg-low-level-api.md](aiedbg-low-level-api.md)** | Binary protocol on the wire |
| **[aiedbg-existing-solutions-analysis.md](aiedbg-existing-solutions-analysis.md)** | Comparison with other debug stacks |

When **`__main__.py`**, **`baremetal.py`**, or **`binary_protocol.h`** change, update **cli-spec** and **low-level-api**; keep **README** / **architecture** / this index aligned.
