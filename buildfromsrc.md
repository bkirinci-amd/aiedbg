# Building aiedbg components from source

Use this when you **compile** the debug-server **ELF** or the **deploydemo** customer image. **Install** **`aiedbg[attach]`** first — **[README.md](README.md)**. Farm deploy (**attach-only** or **BOOT.BIN + customer + server**) is documented only there — **[README.md — Deploy](README.md#deploy)** (**`aiedbg-deploy`**). Prebuilt server **ELF**: **`release/resnet_debug_server_dual_apu.elf`**.

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Skip this if **`release/resnet_debug_server_dual_apu.elf`** is already in the **aiedbg** **`release/`** folder.

From the **aiebaremetal** repository root:
```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2 --dual-apu
```

---

## 2. Customer application (`tutorial/deploydemo/` in aiebaremetal)

From the **aiebaremetal** repository root:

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

Next: in your **aiedbg** clone follow **[README.md — Deploy](README.md#deploy)** to deploy bin and elf as an application along with the debug server in one step.
---

## See also

- **[README.md](README.md)** — install, **Deploy**, run  
- **[architecture.md](architecture.md)** — design and wire protocol  
