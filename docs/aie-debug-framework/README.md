# AIEdbg — `docs/aie-debug-framework/`

Supplements for CLI and wire format. **Getting started** (pip, farm deploy, TCP run): **[README.md](../../README.md)**. **Build server + testkernel artifacts from source:** **[buildfromsrc.md](../../buildfromsrc.md)**.

## End-to-end flow (current)

1. **Install** — `pip install ".[attach]"` adds **pexpect** for farm scripts.
2. **Farm XSDB** (JTAG / systest; TCP server comes after **attach-only**):
   - **Reproduce** — **`aiedbg-deploy --board … --boot-bin … --customer-elf …`** (or **`--customer-only`** with the same artifacts): BOOT + customer only; optional **console 2** for customer ELF. Console 2’s SSH host **defaults from `cluster-ping`** for **`--board`** unless **`--com0-farm-host`** / **`AIEDBG_COM0_HOST`** / **`AIEDBG_SECOND_CLIENT_HOST`** override; **`AIEDBG_COM0_NO_CLUSTER_DEFAULT=1`** keeps a single XSDB session. See **[README.md](../../README.md#deploy-debugger-working-testkernel-example)** and **[architecture.md](../../architecture.md)**.
   - **Attach-only** — **`aiedbg-deploy --board …`** (no BOOT args): **`lab_deploy_cli.py`** → **`clients/aie_debug_attach.py`** loads the debug-server ELF on an **idle** A72 from `targets`, then checks **:5555**.
   - **Customer-only** shortcut: **[buildfromsrc.md](../../buildfromsrc.md#22-deploy-application-to-board)** — **`deploy_customer_lab.py`** (same BOOT + customer semantics as reproduce).
3. **Host TCP** — **`aiedbg`** / **`python3 -m aiedbg`** against **:5555** (no XSDB needed for queries). **`clients/resnet_binary_client.py`** — same protocol, copy to **`~/`** for farm one-liners.

| Document | Role |
|----------|------|
| **[README.md](../../README.md)** | Install, deploy, run |
| **[buildfromsrc.md](../../buildfromsrc.md)** | Build artifacts; **customer-only** farm boot |
| **[architecture.md](../../architecture.md)** | Lab stack, **TCP opcodes ↔ tools** |
| **[aiedbg/aiedbg_ai_agent.md](../../aiedbg/aiedbg_ai_agent.md)** (under package dir) | AI agents: **`aiedbg` syntax**, farm **`cd`**, **`--json`** one-liners |
| **[aiedbg-cli-spec.md](aiedbg-cli-spec.md)** | **`aiedbg`** invocation contract (`aiedbg/__main__.py`) |
| **[aiedbg-low-level-api.md](aiedbg-low-level-api.md)** | Binary protocol on the wire |
| **[aiedbg-existing-solutions-analysis.md](aiedbg-existing-solutions-analysis.md)** | Comparison with other debug stacks |
