# AIEdbg — `docs/aie-debug-framework/`

Short technical supplements for **protocol** and **product context**. The **main** narrative is in the repo root:

| Document | Role |
|----------|------|
| [`../../README.md`](../../README.md) | Install, deploy, lab workflow, future features |
| [`../../architecture.md`](../../architecture.md) | Full architecture: today vs future, diagrams, wire protocol summary |

## Committed here (recommended)

| File | Why keep it in git |
|------|---------------------|
| [**aiedbg-cli-spec.md**](aiedbg-cli-spec.md) | **Yes** — precise CLI contract; diff against `aie_debugger/__main__.py` in review |
| [**aiedbg-low-level-api.md**](aiedbg-low-level-api.md) | **Yes** — normative wire format for `binary_protocol.h` / `debug_server.c` |
| [**aiedbg-existing-solutions-analysis.md**](aiedbg-existing-solutions-analysis.md) | **Yes** — how other debug stacks inform aiedbg and what to borrow |

## Optional local notes (not in git)

These filenames are **gitignored** so you can keep **private** scratchpads, team-specific checklists, or exports without polluting the branch:

- `aiedbg-architecture.md` — optional short summary (root `architecture.md` is canonical)
- `aiedbg-development-plan.md` — optional personal/team milestone tracker

Copy any template you need from the **Future complete architecture** section in root `architecture.md` or from `README.md` *Future implementation*.

## Maintenance rule

When you change the CLI or wire format, update **in the same PR**:

1. `aie_debugger/__main__.py` (or protocol C sources)  
2. `aiedbg-cli-spec.md` and/or `aiedbg-low-level-api.md`  
3. Root `README.md` or `architecture.md` if user-visible behavior changes  
