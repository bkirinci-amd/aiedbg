# AIEdbg — `docs/aie-debug-framework/`

Supplements for CLI and wire format. **Getting started** (pip from Git, deploy, run commands): **[README.md](../../README.md)**.

| Document | Role |
|----------|------|
| **[README.md](../../README.md)** | Install, deploy, run — minimal copy-paste path |
| **[architecture.md](../../architecture.md)** | Lab stack, **TCP opcodes ↔ tools**, agent/testkernel note |
| **[example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md](../../example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md)** | Farm + **`aiedbg --json`** checklist for AI agents (**`verified-tcp-flow`**) |
| **[aiedbg-cli-spec.md](aiedbg-cli-spec.md)** | `python3 -m aiedbg` contract (`aiedbg/__main__.py`) |
| **[aiedbg-low-level-api.md](aiedbg-low-level-api.md)** | Binary protocol v1.2 on the wire |
| **[aiedbg-existing-solutions-analysis.md](aiedbg-existing-solutions-analysis.md)** | Comparison with other debug stacks |

When **`__main__.py`** or **`binary_protocol.h`** changes, update **cli-spec** and **low-level-api**; keep **README** / **architecture** tables aligned.
