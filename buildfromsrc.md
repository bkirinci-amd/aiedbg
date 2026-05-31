# Building AIE Debug Components

Use this document to build debug server ELF files and aiebaremetal example images.

---

## 1. Debug server ELF (Method 1: TCP Debug Server - VEK280 only)

From the **aiebaremetal** repository root:

```bash
bash -l
source /scratch/staff/sdas/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2
```

This creates `resnet_debug_server_dual_apu.elf` used by `aiedbg-deploy` for VEK280.

---

## 2. Test Applications

### VEK280
```bash
cd /path/to/aiebaremetal/example
make clean
cd testkernel
source ./build.sh 2 -bootgen
cp vek280.elf ~/
cp build/Vek280BOOT.BIN ~/
```

### VEK385
```bash
cd /path/to/aiebaremetal/example
make clean
cd example_external_buffer
source ./build.sh 5 -bootgen
cp vek385.elf ~/
cp build/vek385.BIN ~/Vek385BOOT.BIN

---