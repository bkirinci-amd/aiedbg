# Prebuilt debug server ELF (`./release/`)

**Maintainers:** commit **one or more real** baremetal debug-server **`.elf`** files here so **cloners and `pip` users** can run **`aiedbg-deploy`** / **`lab_deploy_cli.py`** without a Vitis build. Each file must be a true **ELF** (not empty, not text). Build instructions: **[buildfromsrc.md](../buildfromsrc.md) §1**. After building, run **`./scripts/publish_release_elf.sh`** from the repo root (checks magic/size, copies to **`release/resnet_debug_server_dual_apu.elf`** by default).

**Everyone else:** if this directory already contains a valid ELF matching your board, you **do not** need §1 — install and deploy per **[README.md](../README.md)**.

**`lab_deploy_cli` / `aiedbg-deploy`** use the **first** match in the table below that exists and passes ELF checks (magic **`0x7fELF`**, size **≥ 4096** bytes).

## Filenames (search order — first match wins)

| File | Typical use |
|------|-------------|
| `resnet_debug_server_dual_apu.elf` | Canonical output from **`./build.sh 2 --dual-apu`** (VEK280 / Gen2 lab) |
| `vek280_debug_server.elf` | Same server, board-specific name |
| `vck190_debug_server.elf` | VCK190-target build of the same debug server |
| `vek385_debug_server.elf` | VEK385-target build of the same debug server |

If **none** of these qualify, tools fall back to **`example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf`** after a local compile, or you pass **`--elf PATH`**.

## Packaging note (wheels)

The default **`pyproject.toml`** **`force-include`** ships **`release/README.md`** only. After you add a committed ELF, **optionally** add that path under **`[tool.hatch.build.targets.wheel.force-include]`** so **`pip install`** delivers the binary too; otherwise **`git clone`** (or sdist that includes **`release/`**) is enough.

## Large binaries

If Git objects are too big, use **Git LFS** or an **external release artifact**; keep this **README** accurate either way.
