# Building aiedbg components from source

Use this document when you compile the debug-server ELF or aiebaremetal example images (BOOT, customer ELF, etc.).

---

## 1. Debug server ELF (`resnet_debug_server_dual_apu.elf`)

Skip this section if `release/resnet_debug_server_dual_apu.elf` is already in your **aiedbg** `release/` folder.

From the **aiebaremetal** repository root:

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2
```

---

## 2. Example application: testkernel (VEK280)

This is the **working** testkernel path, build and deploy with no source changes.

### 2.1 Build

From the **aiebaremetal** repository root:

```bash
cd example/testkernel
source ./build.sh 2 -bootgen

cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

---

### 2.2 Working manual flow

(What [README.md section 2](README.md#2-setup-example-application) script automates.)

#### Console 1 — BOOT / ELF (reproduce)
```text
/proj/systest/bin/systest vek280-4
[vek280-4] Systest# power 0
[vek280-4] Systest# power 1
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your_username>/Vek280BOOT.BIN
```

#### Console 2a — customer ELF (first APU)

```text
ssh muscaria17
/opt/systest/common/bin/systest-client
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/vek280.elf
xsdb% con
```

#### Console 2b — debug server ELF (second xsdb: pick an **available** APU)

Use another APU than the one running the customer app (`tar` to a free Cortex-A core; example used `7` below—confirm with `tar` in xsdb on your image).

```text
ssh muscaria17
/opt/systest/common/bin/systest-client
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 7
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/resnet_debug_server_dual_apu.elf
xsdb% con
```