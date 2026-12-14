# aiedbg documentation

Start with the repo [README.md](../README.md) for install and the common
workflows. This tree is the longer-form material.

| Document | What it covers |
|----------|----------------|
| [tutorial.md](tutorial.md) | Editable install (or no-install wrappers) and running the UI on an AIEHLC or aiebaremetal app |
| [architecture.md](architecture.md) | What aiedbg can do today, how the pieces fit, the debugging workflow |
| [commands.md](commands.md) | Every installed command (`aiedbg`, `aiedbg-ui`, `aiedbg-view`, `aiegdb`, `aieshow`, `aiedbg-config`, `aiedbg-mcp`, `aiedbg-deploy`, `aiedbg-setup`), options, target resolution |
| [cli/reference.md](cli/reference.md) | `aiedbg` CLI specification: commands, backends, device matrix |
| [cli/low-level-api.md](cli/low-level-api.md) | The board-side binary protocol and register/memory primitives |
| [cli/prior-art.md](cli/prior-art.md) | Survey of the existing tools aiedbg sits beside, and why |
| [debug-ui/README.md](debug-ui/README.md) | Running the schedule debug UI from a checkout |
| [debug-ui/bundle-contract.md](debug-ui/bundle-contract.md) | Artifact/schema contract with the producer repos |
| [deploy/build-from-source.md](deploy/build-from-source.md) | Building the debug-server ELF and example board images |
| [deploy/manual-steps.md](deploy/manual-steps.md) | Deploying by hand when `aiedbg-deploy` is not an option |
| [debugging/testkernel-scenarios.md](debugging/testkernel-scenarios.md) | Worked debugging scenarios against a test kernel |
| [mcp.md](mcp.md) | The `aiedbg-mcp` server: tools, configuration, timeouts |

Agent skills are not documentation and live elsewhere — see
[`src/aiedbg/skills/README.md`](../src/aiedbg/skills/README.md) for the two
tiers and which consumer loads which.

The user-facing guide for the debug UI itself ships next to the code, at
[`src/aiedbg/debugui/README.md`](../src/aiedbg/debugui/README.md).
