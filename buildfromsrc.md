# Building AIE Debug Components

Use this document to build debug server ELF files or aiebaremetal example images.

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

From the **aiebaremetal** repository root:

```bash
bash -l
source /scratch/staff/sdas/aiebaremetal/script/settings.sh 1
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

---

## 3. Migration Notes

- **Fixed**: XSCT deprecation issue resolved via Vitis Python API
- **Compatible**: Works with Vitis 2026.1 and later
- **Files**: `script/build_liblwip.py` replaces `script/build_liblwip.tcl`