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
./build.sh 2 --dual-apu
```

---

## 2. Example application: testkernel (VEK280)

This is the **working** testkernel path from [README.md — Setup Example Application (working testkernel example)](README.md#setup-example-application-working-testkernel-example): build and deploy with no source changes. For the stuck-app hang lab after this works, see [section 3](#3-walkthrough-stuck-app-testkernel-hang-lab).

### 2.1 Build

From the **aiebaremetal** repository root:

```bash
cd example/testkernel
source ./build.sh 2 -bootgen

cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

### 2.2 Deploy application to board

From your **aiedbg** clone:

```bash
cd /path/to/aiedbg
export AIEDBG_COM0_HOST=muscaria18
aiedbg-deploy --customer-only --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

**Expected outcome:** The script finishes without its XSDB failure markers

### 2.3 Manual two-console check (optional)

Assume board `vek280-4` and APU target **6**; adjust `tar` indices to your `targets`.

**Systest host**

```bash
<host username>:~$ /proj/systest/bin/systest vek280-4
[vek280-4] Systest# power 0 power 1
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your username>/Vek280BOOT.BIN
```

**Second client (COM0)**

```bash
ssh muscaria18
muscaria18:~% /opt/systest/common/bin/systest-client
[vek280-4] Systest# connect com0
```

**Systest host (XSDB again)**

```bash
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your username>/vek280.elf
xsdb% con
```

### 2.4 Next steps: [README.md — Deploy debugger](README.md#deploy-debugger) and [Run](README.md#run) to deploy aiedbg and show cli functionality.

---

## 3. Walkthrough: stuck app (testkernel hang lab)

Test Case: We will change the app so the graph never starts, then rebuild and use the same deploy paths as in section 2.
Purpose: Practice integrating aiedbg tool with ai agent

### 3.1 Break the application

In `example/testkernel/src/graph.cpp`, comment out all `gr.run(1);`.

### 3.2 Rebuild

From the **aiebaremetal** repository root (same as section 2.1):

```bash
cd example/testkernel
source ./build.sh 2 -bootgen

cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

### 3.3 Deploy application to board

Use the same **customer-only** flow as in [section 2.2](#22-deploy-application-to-board). XSDB is often quiet after `con`; use parallel or manual COM0 (same flags as section 2.2, or the two-console sequence in section 2.3) to see UART.

**Expected outcome:** The ELF runs but the graph never starts because `gr.run(1)` is commented out; `gr.wait()` may hang after `con`. COM0 may show little forward progress or stall where the graph would have started.

### 3.4 Next Steps: Go to [README.md — Example: testkernel hang lab](README.md#example-testkernel-hang-lab) for full `aiedbg-deploy` and using ai agent to investigate issue


---

## Related docs

- [README.md](README.md) — install, deploy, run, AI agent prompt
- [architecture.md](architecture.md) — design, wire protocol, end-to-end workflow
