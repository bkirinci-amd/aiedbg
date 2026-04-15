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

## 2. Example application (`tutorial/deploydemo/` in aiebaremetal)

From the **aiebaremetal** repository root:

```bash
source /path/to/aiebaremetal/script/settings.sh 1
pushd tutorial/deploydemo/dependency/aie && make compile && popd
pushd tutorial/deploydemo/dependency && source ./genmetacpp.sh && source ./genbootbin.sh && popd
cd tutorial/deploydemo
source ./build_baremetal.sh
source ./buildmeta.sh
source ./buildmain.sh
source ./buildsdtbspelf.sh
cp ./main.elf ~/
cp ./dependency/testkernel.BIN ~/
```

### Customer-only farm deploy

From your **aiedbg** clone:

```bash
cd /path/to/aiedbg
export AIEDBG_COM0_HOST=muscaria18
aiedbg-deploy --customer-only --board vek280-4 \
  --boot-bin /path/to/aiebaremetal/tutorial/deploydemo/dependency/testkernel.BIN \
  --customer-elf /path/to/aiebaremetal/tutorial/deploydemo/main.elf \
  --com0-seconds 25
```

UART is captured in parallel during the post-`con` wait; by default XSDB and COM0 print together when the wait finishes. Add `--com0-live` to stream UART during the wait.

Next: bring up the TCP debug server on A72 #1 with full `aiedbg-deploy` (see [README.md — Deploy debugger](README.md#deploy-debugger)), omitting `--customer-only`.

---

## 3. Example break and debug: testkernel hang walkthrough

### 3.1 Break the application (aiebaremetal)

Comment out `gr.run(1);` in `example/testkernel/src/graph.cpp`.

Expected: the ELF runs but the graph never starts; `gr.wait()` may hang after `con`. XSDB is often quiet after `con`; use section 3.3 COM0 (or your lab setup) to see serial stall or missing “done” path.

### 3.2 Build (VEK280, AIE gen 2, `-bootgen`)

From the **aiebaremetal** repository root:

```bash
cd example/testkernel
source ./build.sh 2 -bootgen

cp /path/to/aiebaremetal/example/testkernel/vek280.elf ~/
cp /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN ~/
```

### 3.3 Automated customer app deploy

From your **aiedbg** clone:

```bash
cd /path/to/aiedbg
export AIEDBG_COM0_HOST=muscaria18
aiedbg-deploy --customer-only --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

Same COM0 print policy as section 2 (deferred transcript unless `--com0-live`).

### Manual two-console check (optional)

Assume board `vek280-4` and APU target **6**; adjust `tar` indices to your `targets`.

**Systest host**

```bash
<host username>:~$ /proj/systest/bin/systest vek280-4
[vek280-4] Systest# power 0 power 1
[vek280-4] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your username>/testkernel.BIN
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
xsdb% dow -force /home/<your username>/main.elf
xsdb% con
```

### 3.4 Next steps

Full `aiedbg-deploy` (same BOOT/ELF) plus `aiedbg` checks: [README.md — Example: testkernel hang lab](README.md#example-testkernel-hang-lab).

---

## Related docs

- [README.md](README.md) — install, deploy, run, AI agent prompt
- [architecture.md](architecture.md) — design, wire protocol, end-to-end workflow
