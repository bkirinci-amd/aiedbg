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

From your **aiedbg** clone (any systest board name your site uses, e.g. `vek280-3`, `vek280-4`):

```bash
cd /path/to/aiedbg
aiedbg-deploy --customer-only --board vek280-3 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

**Two-console XSDB (optional):** You do **not** need `export AIEDBG_COM0_HOST=...` by default. The script runs `/proj/systest/bin/cluster-ping BOARDTYPE` (default board type `vek280`, override with `--board-type` on `deploy_customer_lab.py` or match `aiedbg-deploy --board-type`) and uses the **farm hostname** in that board’s row for console 2: `ssh` → `systest-client` → `xsdb` → customer `dow` / `con`. Override with `--com0-farm-host` or `AIEDBG_COM0_HOST` / `AIEDBG_SECOND_CLIENT_HOST` if console 2 must be a different host than cluster-ping reports. Set `AIEDBG_COM0_NO_CLUSTER_DEFAULT=1` to skip console 2 and load the customer ELF on console 1 only.

Console 1 runs `device program` (BOOT) when two sessions are used. Use a **serial** session separately if you need UART banners—the script does not open `connect com0`.

**Expected outcome:** The script finishes without XSDB failure markers; confirm the app on UART or your usual checks.

**TCP debug server:** Customer-only does **not** load `resnet_debug_server_*.elf`. After the board is up, run attach-only from [README.md — Deploy debugger](README.md#deploy-debugger-working-testkernel-example) (`aiedbg-deploy --board …` without `--boot-bin`).

### 2.4 Next steps

- **Hang lab / AI workflow:** [README.md — Hang lab reproduce then attach](README.md#hang-lab-reproduce-then-attach) and [Run](README.md#run).
- **General flow:** [README.md — Deploy debugger](README.md#deploy-debugger-working-testkernel-example) (reproduce → attach → `python3 -m aiedbg`).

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
