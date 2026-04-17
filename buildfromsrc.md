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

From your **aiedbg** clone:

```bash
cd /path/to/aiedbg
export AIEDBG_COM0_HOST=muscaria17
aiedbg-deploy --customer-only --board vek280-3 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

**Two-console XSDB:** With the env var set, console 1 only runs `device program` (BOOT); console 2 (`ssh` to the farm host) runs `systest-client` → `xsdb` and loads the customer ELF. Use a **serial** session separately if you need to read "Test Passed" on UART—the script does not open `connect com0`.

**Expected outcome:** The script finishes without any XSDB failure markers; confirm the app on UART or your usual checks.


### 2.4 Next steps: [README.md — Full deploy (example/testkernel with gr.run(1) commented out)](README.md#readme-full-deploy-hang-lab-testkernel) and [Run](README.md#run) to run the hang-lab full deploy on the board and try the CLI.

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

### 3.4 Next steps: Go to [README.md — Full deploy (hang lab)](README.md#readme-full-deploy-hang-lab-testkernel), then [Debugging with AI agents](README.md#debugging-with-ai-agents), to deploy and investigate with the AI agent.

---

## Related docs

- [README.md](README.md) — install, deploy, run, AI agent prompt
- [architecture.md](architecture.md) — design, wire protocol, end-to-end workflow
