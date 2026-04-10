# Building aiedbg components from source

Use this guide when you need to **compile** the baremetal debug server ELF or a **customer application** image. If **`release/resnet_debug_server_dual_apu.elf`** is already committed, you can skip the debug-server build section below — see the main [`README.md`](README.md) section **Prebuilt debug server**.

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Use this when **`release/resnet_debug_server_dual_apu.elf`** is missing or you need to refresh it. **After** you build, publish into **`release/`** so others can skip Vitis.

Requires a **Vitis** environment and the **aiebaremetal** tree (not the **aiedbg** repo). Paths below are examples.

From the **aiebaremetal** repository root:

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2 --dual-apu
```

Artifact (under **aiebaremetal**): **`example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf`**. Copy into the **aiedbg** repo as **`release/resnet_debug_server_dual_apu.elf`**. Optionally add **`release/example_boot.bin`** and **`release/example_customer.elf`** for a documented try-it flow (**[README.md](README.md)** — Prebuilt / Deploy).

**Publish into aiedbg `release/` (commit for everyone):** from the **aiedbg** repo root after a successful **aiebaremetal** build:

```bash
cd /path/to/aiedbg
./scripts/publish_release_elf.sh /path/to/aiebaremetal/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf
# or: export AIE_BAREMETAL_ROOT=/path/to/aiebaremetal && ./scripts/publish_release_elf.sh
git add release/resnet_debug_server_dual_apu.elf
# optional try-it images: git add release/example_boot.bin release/example_customer.elf
git commit -m "release: add prebuilt debug server ELF"
```

Use **Git LFS** if your policy requires it for large binaries.

**Note:** Boot the board with your **customer app** on A72 #0 before loading this ELF on **A72 #1** so TCP **:5555** comes up without reprogramming the full device (see main **[README.md](README.md) § Deploy**).

---

## 2. Example customer application (deploydemo in aiebaremetal)

One flow that was used for lab bring-up:

```bash
source /path/to/aiebaremetal/script/settings.sh 1
pushd tutorial/deploydemo/dependency/aie && make compile && popd
pushd tutorial/deploydemo/dependency && source ./genmetacpp.sh && source ./genbootbin.sh && popd
cd tutorial/deploydemo
source ./build_baremetal.sh
source ./buildmeta.sh
source ./buildmain.sh
source ./buildlocalbspelf.sh
```

Use the resulting **BOOT.BIN** and customer ELF with **`clients/aie_debug_attach.py`** as in **[README.md](README.md)** (Deploy).

---

## 3. Python package from a clone (editable / dev)

```bash
cd /path/to/aiedbg
python3 -m pip install --user -e ".[attach]"
```

---

## See also

- **[README.md](README.md)** — install, deploy, run, Claude Code prompt  
- **[README_Long.md](README_Long.md)** — extended lab manual and futures  
- **[README.full.md](README.full.md)** — older full manual snapshot (commit `a5ddccb`)  
- **[architecture.md](architecture.md)** — design and wire protocol summary  