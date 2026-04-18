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

### 2.2 Deploy application to board

**Terminal 1** (reproduce + hold the job until you are done debugging):
```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25 \
  --keep-alive
```
Leave this process running at the “Press Enter” prompt until after you finish in terminal 2.

**Terminal 2** (attach debug server only):
```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

OR **load the TCP debug server in the same systest job**: (WORKING)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --elf release/resnet_debug_server_dual_apu.elf \
  --com0-seconds 25
```

### Working manual flow

#### Console 1 — BOOT / ELF (reproduce)
```text
/proj/systest/bin/systest vek280-3
[vek280-3] Systest# power 0
[vek280-3] Systest# power 1
[vek280-3] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your_username>/Vek280BOOT.BIN
```

#### Console 2 — customer ELF on A72 #0
```text
ssh muscaria17
/opt/systest/common/bin/systest-client
[vek280-3] Systest# xsdb
xsdb% conn
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/vek280.elf
xsdb% con
```

#### Console 2 (again) — debug server ELF on a free APU
```text
ssh muscaria17
/opt/systest/common/bin/systest-client
[vek280-3] Systest# xsdb
xsdb% conn
xsdb% tar 7
xsdb% rst -proc
xsdb% dow -force /home/<your_username>/resnet_debug_server_dual_apu.elf
xsdb% con
```

---

## 3. Walkthrough: stuck app (testkernel hang lab)

Test Case: We will change the app so the graph never starts, then rebuild and use the same deploy paths as in section 2.
Purpose: Practice integrating aiedbg tool with ai agent

### 3.1 Break the application

In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`.

### 3.2 Rebuild

From the **aiebaremetal** repository root (same as section 2.1):

```bash
cd example/testkernel
source ./build.sh 2 -bootgen
cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

### 3.3 Deploy application to board

Use the same **customer-only** flow as in [section 2.2](#22-deploy-application-to-board). 
**Expected outcome:** The ELF runs but the graph never starts because `gr.run(1)` is commented out; `gr.wait()` may hang after `con` and you may not see "Test Passed" on UART until you attach a serial console.

### 3.4 Next steps

Go to [README.md — Hang lab reproduce then attach](README.md#hang-lab-reproduce-then-attach), then [Debugging with AI agents](README.md#debugging-with-ai-agents), after **attach-only** has brought up TCP **:5555**.

---

## Related docs

- [README.md](README.md) — install, deploy, run, AI agent prompt
- [architecture.md](architecture.md) — design, wire protocol, end-to-end workflow
