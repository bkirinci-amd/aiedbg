#!/usr/bin/env python3
# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""runhw_vek385.py — program an aiebaremetal BOOT.BIN on a VEK385 board.

Flow:
    1. SCP vek385.BIN (and optionally vek385.elf) to the board server
    2. device program <remote_bin>    ← PLM boots, loads AIE CDOs
    3. sleep 15s                      ← wait for PS POR release
    4. tar 20 / tar 18 / rst -cores / tar 20  ← reset AIE array cores
    5. dow -force <remote_elf>        ← reload ELF into A78 (if ELF provided)
    6. con                            ← resume execution
    7. Stream com3 console output

Environment variables (set by hwlocal.sh / debug_ui_config.json hw_env):

    VEK385IP         board SSH hostname, e.g. portobello13
    USERNAME         SSH login username (default: $USER)
    VEK385_LOCAL_BIN local path to vek385.BIN (auto-detected by the debug UI)
    VEK385_LOCAL_ELF local path to vek385.elf (auto-detected by the debug UI)
    VEK385PDI        remote destination path on board server
                     (default: /home/$USERNAME/aiebaremetal/vek385.BIN)

Usage (called by the debug UI Run button, or manually):
    python runhw_vek385.py [-y] [-nonreboot] [path/to/vek385.BIN]

The positional BIN argument overrides VEK385_LOCAL_BIN if given.
-nonreboot keeps the board powered on for live JTAG debug after run.
"""


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import os
import subprocess
import sys
import threading
import time
import queue

try:
    import pexpect
except ImportError:
    print("error: pexpect not installed — pip install pexpect", file=sys.stderr)
    sys.exit(1)

# ── board config from environment ─────────────────────────────────────────────
_script_dir = os.path.dirname(os.path.abspath(__file__))
_hwlocal     = os.path.join(_script_dir, "hwlocal.sh")


def _load_hwlocal():
    if not os.path.isfile(_hwlocal):
        return
    try:
        result = subprocess.run(
            ["bash", "-c", f'source "{_hwlocal}" && env'],
            capture_output=True, text=True)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if "=" in line:
                    k, _, v = line.partition("=")
                    os.environ.setdefault(k, v)
    except Exception:
        pass


_load_hwlocal()

username         = os.environ.get("USERNAME") or os.environ.get("USER") or ""
vek385ip         = os.environ.get("VEK385IP", "")
vek385_local_bin = os.environ.get("VEK385_LOCAL_BIN", "").strip() or None
vek385_local_elf = os.environ.get("VEK385_LOCAL_ELF", "").strip() or None
vek385pdi        = os.environ.get("VEK385PDI",
                       f"/home/{username}/aiebaremetal/vek385.BIN")
vek385_remote_elf = os.path.join(os.path.dirname(vek385pdi), "vek385.elf")

VITIS_SETTINGS = "/proj/xbuilds/2026.2_daily_latest/installs/lin64/2026.2/Vitis/settings64.sh"
XSDB_ALT_PATH  = "/proj/xbuilds/2026.2_daily_latest/installs/lin64/2026.2/Vitis/bin/xsdb"

console_queue = queue.Queue()
stop_console  = threading.Event()


# ── helpers ───────────────────────────────────────────────────────────────────
def _scp(local_path, host, remote_path):
    remote_dir = os.path.dirname(remote_path)
    print(f"[scp] {local_path} → {host}:{remote_path}")
    subprocess.run(["ssh", host, f"mkdir -p {remote_dir}"],
                   check=True, capture_output=True, timeout=30)
    subprocess.run(["scp", local_path, f"{host}:{remote_path}"],
                   check=True, timeout=120)
    print("[scp] done")


def _console_reader(child):
    while not stop_console.is_set():
        try:
            data = child.read_nonblocking(size=4096, timeout=1)
            if data:
                console_queue.put(data)
        except pexpect.TIMEOUT:
            continue
        except pexpect.EOF:
            console_queue.put("[console EOF]\n")
            break
        except Exception as e:
            console_queue.put(f"[console error: {e}]\n")
            break


def _exit_xsdb_poweroff(child):
    try:
        child.read_nonblocking(size=65536, timeout=2)
    except pexpect.TIMEOUT:
        pass
    child.sendline("stop")
    try:
        child.expect(r'xsdb%', timeout=60)
    except pexpect.TIMEOUT:
        print("[conn1] warning: stop timed out, continuing cleanup...")
    time.sleep(1)
    try:
        child.read_nonblocking(size=65536, timeout=2)
    except pexpect.TIMEOUT:
        pass
    child.sendline("exit")
    time.sleep(2)
    try:
        child.expect([r'Systest[#>]', r'\$\s*$'], timeout=60)
    except pexpect.TIMEOUT:
        pass
    child.sendline("power 0")
    try:
        child.expect(r'Systest[#>]', timeout=60)
    except pexpect.TIMEOUT:
        pass
    print("[conn1] power off complete")


# ── xsdb connection: power cycle + device program + rst-cores ─────────────────
def _setup_and_program(host, remote_bin):
    print(f"[conn1] ssh -X {host}")
    child = pexpect.spawn(f"ssh -X {host}", encoding="utf-8", timeout=60)
    child.logfile_read = sys.stdout
    child.expect([r'\$\s*$', r'#\s*$', r'>\s*$'], timeout=60)

    child.sendline("/opt/systest/common/bin/systest-client")
    child.expect(r'Systest[#>]', timeout=60)

    # Power cycle for a clean state.
    child.sendline("power 0")
    child.expect(r'Systest[#>]', timeout=60)
    time.sleep(2)
    child.sendline("power 1")
    child.expect(r'Systest[#>]', timeout=60)
    time.sleep(3)

    # Source Vitis so xsdb is available inside systest.
    child.sendline(f"source {VITIS_SETTINGS}")
    child.expect(r'Systest[#>]', timeout=30)

    child.sendline("xsdb")
    idx = child.expect([r'xsdb%', r'command not found', r'Unrecognized',
                        pexpect.TIMEOUT], timeout=15)
    if idx != 0:
        print("[conn1] xsdb not on PATH, trying alt path")
        child.sendline("exit")
        try:
            child.expect(r'Systest[#>]', timeout=15)
        except pexpect.TIMEOUT:
            child.sendcontrol('c')
            time.sleep(1)
            child.sendline("exit")
            child.expect(r'Systest[#>]', timeout=15)
        child.sendline(XSDB_ALT_PATH)
        child.expect(r'xsdb%', timeout=60)

    child.sendline("conn")
    child.expect(r'xsdb%', timeout=60)
    child.sendline("tar 1")
    child.expect(r'xsdb%', timeout=60)

    print(f"[conn1] device program {remote_bin}")
    child.sendline(f"device program {remote_bin}")
    idx = child.expect([r'xsdb%', r'PLM stalled'], timeout=120)
    if idx == 1:
        child.expect(r'xsdb%', timeout=60)
        raise RuntimeError("PLM stalled during device program")

    print("[conn1] device program complete — waiting for PS POR release...")
    time.sleep(15)

    # Drain all residual async output (PLM init progress, extra xsdb% prompts)
    # that accumulates after device program returns but before PLM finishes.
    while True:
        try:
            child.read_nonblocking(size=65536, timeout=2)
        except pexpect.TIMEOUT:
            break

    # Select A78-0 to trigger target enumeration, then reset AIE cores.
    child.sendline("tar 20")
    child.expect(r'xsdb%', timeout=30)
    child.sendline("tar 18")
    child.expect(r'xsdb%', timeout=30)
    child.sendline("rst -cores")
    child.expect(r'xsdb%', timeout=120)
    child.sendline("tar 20")
    child.expect(r'xsdb%', timeout=30)

    # Drain all async output that follows rst -cores before dow.
    while True:
        try:
            child.read_nonblocking(size=65536, timeout=2)
        except pexpect.TIMEOUT:
            break

    print("[conn1] rst -cores done, ready for ELF download")
    return child


# ── ELF download + continue ───────────────────────────────────────────────────
def _download_elf_and_continue(child, remote_elf):
    print(f"[conn1] dow -force {remote_elf}")

    # Drain stale output from prior commands.
    try:
        child.read_nonblocking(size=65536, timeout=1)
    except pexpect.TIMEOUT:
        pass

    child.sendline(f"dow -force {remote_elf}")
    idx = child.expect([r'Successfully downloaded', r'PLM stalled'], timeout=120)
    if idx == 1:
        child.expect(r'xsdb%', timeout=60)
        print("[conn1] PLM stalled during ELF download")
        return False
    child.expect(r'xsdb%', timeout=60)
    print("[conn1] ELF download complete")

    child.sendline("con")
    child.expect(r'xsdb%', timeout=60)
    print("[conn1] execution started")
    return True


# ── serial console: com3 ──────────────────────────────────────────────────────
def _setup_console(host):
    print(f"[conn2] ssh -X {host}")
    child = pexpect.spawn(f"ssh -X {host}", encoding="utf-8", timeout=60)
    child.expect([r'\$\s*$', r'#\s*$', r'>\s*$'], timeout=60)
    child.sendline("/opt/systest/common/bin/systest-client")
    child.expect(r'Systest[#>]', timeout=60)
    child.sendline("connect com3")
    child.expect(r'Connecting to device com3.*escape', timeout=60)
    print("[conn2] console ready")
    return child


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(
        description="Program an aiebaremetal vek385.BIN on a VEK385 board")
    ap.add_argument("bin_file", nargs="?", default=None,
                    help="Local path to vek385.BIN (overrides VEK385_LOCAL_BIN)")
    ap.add_argument("-y", "--yes", action="store_true", default=True)
    ap.add_argument("-nonreboot", "--nonreboot", action="store_true",
                    help="Keep board powered on after run (for live JTAG debug)")
    args = ap.parse_args()

    local_bin = args.bin_file or vek385_local_bin
    if not local_bin:
        print("error: no BOOT.BIN specified — pass as argument or set VEK385_LOCAL_BIN",
              file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(local_bin):
        print(f"error: BOOT.BIN not found: {local_bin}", file=sys.stderr)
        sys.exit(1)
    if not vek385ip:
        print("error: VEK385IP not set — edit src/tool/test/hwlocal.sh",
              file=sys.stderr)
        sys.exit(1)

    local_elf = vek385_local_elf
    if local_elf and not os.path.isfile(local_elf):
        print(f"warning: ELF not found at {local_elf} — skipping ELF reload",
              file=sys.stderr)
        local_elf = None

    host = f"{username}@{vek385ip}"
    print(f"VEK385IP   : {vek385ip}")
    print(f"USERNAME   : {username}")
    print(f"BOOT.BIN   : {local_bin}")
    print(f"remote PDI : {vek385pdi}")
    if local_elf:
        print(f"ELF        : {local_elf}")
        print(f"remote ELF : {vek385_remote_elf}")

    _scp(local_bin, host, vek385pdi)
    if local_elf:
        _scp(local_elf, host, vek385_remote_elf)

    conn1 = conn2 = console_thread = None
    try:
        conn1 = _setup_and_program(host, vek385pdi)
        conn2 = _setup_console(host)

        if local_elf:
            elf_ok = _download_elf_and_continue(conn1, vek385_remote_elf)
            if not elf_ok:
                print("[aborting due to PLM stall during ELF download]")
                if not args.nonreboot:
                    _exit_xsdb_poweroff(conn1)
                sys.exit(1)

        console_thread = threading.Thread(
            target=_console_reader, args=(conn2,), daemon=True)
        console_thread.start()

        MAX_WAIT     = 600
        NO_OUTPUT_TO = 300
        start = last_output = time.time()
        done  = False

        while True:
            elapsed = time.time() - start
            while not console_queue.empty():
                chunk = console_queue.get()
                print(chunk, end="", flush=True)
                last_output = time.time()
                if "device_teardown done" in chunk:
                    done = True
            if done:
                time.sleep(2)
                while not console_queue.empty():
                    print(console_queue.get(), end="", flush=True)
                print(f"\n[program done after {elapsed:.0f}s]")
                break
            if elapsed >= MAX_WAIT:
                print(f"\n[max wait {MAX_WAIT}s reached]")
                break
            if time.time() - last_output >= NO_OUTPUT_TO:
                print(f"\n[no console output for {NO_OUTPUT_TO}s]")
                break
            time.sleep(1)

        stop_console.set()
        if console_thread:
            console_thread.join(timeout=5)

        if not args.nonreboot:
            _exit_xsdb_poweroff(conn1)
        else:
            print("[--nonreboot] board stays on; kill this process when done")
            try:
                while True:
                    time.sleep(60)
            except KeyboardInterrupt:
                pass

    except Exception as e:
        print(f"\n[error] {e}", file=sys.stderr)
        stop_console.set()
        if conn1 and not args.nonreboot:
            try:
                _exit_xsdb_poweroff(conn1)
            except Exception:
                pass
        sys.exit(1)
    finally:
        stop_console.set()
        for c in (conn1, conn2):
            if c:
                try:
                    c.close()
                except Exception:
                    pass
        print("[connections closed]")


if __name__ == "__main__":
    main()
