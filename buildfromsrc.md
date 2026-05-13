# Building aiedbg components

Use this document when you compile the debug-server ELF or aiebaremetal example images (BOOT, customer ELF, etc.).

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Skip this section if `release/resnet_debug_server_dual_apu.elf` is already in your **aiedbg** `release/` folder.

From the **aiebaremetal** repository root:
 cd
```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2
```

---

## 2. Test Applications

Build testkernel for debugging scenarios:

```bash
cd /path/to/aiebaremetal/example
make clean
cd testkernel
source ./build.sh 2 -bootgen
cp vek280.elf ~/
cp build/Vek280BOOT.BIN ~/
```