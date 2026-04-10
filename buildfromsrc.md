# Building aiedbg components from source

Use this guide when you need to **compile** the baremetal debug server ELF or a **customer application** image. If a real prebuilt server ELF is already in **`release/`**, you can skip **§1** — see [`release/README.md`](release/README.md) and [`README.md`](README.md).

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Use this when **`release/`** does **not** yet hold the prebuilt you need (e.g. you are the maintainer refreshing it, or you use an unreleased board build). **After** you build, copy the ELF into **`release/`** under a name from [`release/README.md`](release/README.md) so others can skip Vitis.

Requires a **Vitis** environment and the **aiebaremetal** tree (paths below are examples).

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd /path/to/aiedbg/example/resnet_debug_adapter
./build.sh 2 --dual-apu
```

Artifact — copy into **`release/`** using the canonical name or a board alias (**[release/README.md](release/README.md)** lists accepted filenames):

- `resnet_debug_server_dual_apu.elf` (typical **`./build.sh 2 --dual-apu`** output; see `example/resnet_debug_adapter/`)

**Publish to `release/` (commit for everyone):** from the repo root after a successful build:

```bash
./scripts/publish_release_elf.sh
# or: ./scripts/publish_release_elf.sh /path/to/built.elf release/vek280_debug_server.elf
git add release/*.elf
git commit -m "release: add prebuilt debug server ELF"
```

Use **Git LFS** if your policy requires it for large binaries.

**Note:** Boot the board with your **customer app** on A72 #0 before loading this ELF on **A72 #1** so TCP **:5555** comes up without reprogramming the full device (see **[README.full.md](README.full.md)** attach section).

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

Use the resulting **BOOT.BIN** and customer ELF with `clients/aie_debug_attach.py` as in **[README.full.md](README.full.md)**.

---

## 3. Python package from a clone (editable / dev)

```bash
cd /path/to/aiedbg
python3 -m pip install --user -e ".[attach]"
```

---

## See also

- **[README.md](README.md)** — install from Git, **`release/`**, **`aiedbg-deploy`**, run commands  
- **[README.full.md](README.full.md)** — long manual (both TCP clients, agents, futures)  
- **[architecture.md](architecture.md)** — design and wire protocol summary  