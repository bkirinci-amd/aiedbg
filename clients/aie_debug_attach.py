#!/usr/bin/env python3
"""AIE Debug Attach — deploy and verify the TCP debug server on VEK280.

Checks board status, identifies which APU cores are in use, and deploys
the debug server BOOT.BIN. After deployment, verifies the TCP channel
so Claude (or any agent) can read/write AIE registers remotely.

APU selection modes (--apu-mode):
  primary  — target the first Running APU core (default; lab owns the board)
  free     — target the first idle APU core, avoiding a running customer app
  explicit — use a fixed xsdb tar index (--apu-tar N)

Usage:
  # Deploy debug server BOOT.BIN (primary mode, default):
  python3 aie_debug_attach.py --boot-bin ../example/resnet_debug_adapter/Vek280BOOT.BIN

  # Deploy to a free APU core (don't disturb a running customer app):
  python3 aie_debug_attach.py --boot-bin ../example/resnet_debug_adapter/Vek280BOOT.BIN --apu-mode free

  # Quick check: probe if debug server is already responding:
  python3 aie_debug_attach.py --check-only --farm-host muscaria18

  # Status only: connect to board, show all APU/RPU core states:
  python3 aie_debug_attach.py --board vek280-4

  # After success, Claude reads AIE registers (from farm host):
  ssh user@farm-host "python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004"

Deployment uses BOOT.BIN via `device program` for reliable lwIP networking.
Bare ELF via dow -force does not bring up the network stack.

After XSDB targets are collected, the script requires at least one APU or RPU
in Running state; otherwise it prints [FAIL], cleans up systest, and exits
with code 1 (status check or post-deploy verification).

Note: --apu-mode free selects an idle core for the target listing, but the
actual dual-APU deployment (debug server on one core while customer app runs
on another) requires BSP/memory support that is not yet implemented. The
selection logic is ready; the runtime side depends on boot/linker work.

Prerequisites:
  - pexpect: pip install pexpect
  - BOOT.BIN built with: cd example/resnet_debug_adapter && ./build.sh 2 --bootgen
"""

import subprocess
import os
import re
import sys
import time
import argparse
import shutil

try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Install with: pip install pexpect")
    sys.exit(1)

SYSTEST_BIN = "/proj/systest/bin/systest"
SYSTEST_TIMEOUT = int(os.environ.get("SYSTEST_TIMEOUT", "180"))
SSH_PASSWORD = os.environ.get("SSH_PASSWORD", "")
DEFAULT_BOARD_IP = "10.10.70.10"
DEFAULT_PORT = 5555


# ── SSH helpers (adapted from board_test_template.py) ────────────────

def _test_ssh_batch(target):
    try:
        r = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
             '-o', 'ConnectTimeout=10', target, 'echo ok'],
            capture_output=True, text=True, timeout=20
        )
        return r.returncode == 0
    except Exception:
        return False


def ensure_ssh_key_auth(target):
    """Ensure passwordless SSH works. Sets up key auth if needed (one-time)."""
    if _test_ssh_batch(target):
        return
    print(f"[SSH] Setting up key auth for {target}...")
    key_path = os.path.expanduser("~/.ssh/id_rsa")
    if not os.path.exists(key_path + ".pub"):
        ed_pub = os.path.expanduser("~/.ssh/id_ed25519.pub")
        if not os.path.exists(ed_pub):
            subprocess.run(
                ['ssh-keygen', '-t', 'rsa', '-b', '4096', '-N', '', '-f', key_path],
                check=True
            )
    if not SSH_PASSWORD:
        raise RuntimeError(
            f"SSH to {target} needs a password but SSH_PASSWORD is not set.\n"
            "  export SSH_PASSWORD=yourpassword  (one-time for key setup)"
        )
    r = subprocess.run(
        ['sshpass', '-p', SSH_PASSWORD, 'ssh-copy-id',
         '-o', 'StrictHostKeyChecking=no', target],
        capture_output=True, text=True, timeout=30
    )
    if r.returncode != 0:
        raise RuntimeError(f"ssh-copy-id failed:\n{r.stderr}")
    if not _test_ssh_batch(target):
        raise RuntimeError("Passwordless SSH still fails after key setup.")
    print(f"[SSH] Key auth configured for {target}.")


# ── Board discovery ──────────────────────────────────────────────────

def discover_board(board_type, device_rev=""):
    """Find an available board via cluster-ping. Returns (boardname, farm_host) or None."""
    print(f"[Discovery] cluster-ping {board_type}")
    try:
        result = subprocess.run(
            ["/proj/systest/bin/cluster-ping", board_type],
            capture_output=True, text=True, timeout=60
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        print(f"[Discovery] cluster-ping failed: {e}")
        return None
    for line in result.stdout.splitlines():
        clean = line.strip().lstrip('\r')
        if (not clean or clean.startswith('-') or 'Processing' in clean
                or clean.startswith('hostname')
                or clean.startswith(board_type + ' ')):
            continue
        parts = clean.split()
        if len(parts) < 3:
            continue
        name, host = parts[0], parts[1]
        status = ' '.join(parts[2:])
        if 'ok' not in status:
            continue
        if not status.startswith('[') and not status.startswith('ok'):
            continue
        if device_rev and device_rev not in status:
            continue
        print(f"[Discovery] Found: {name} at {host}")
        return name, host
    print(f"[Discovery] No available {board_type} board.")
    return None


def lookup_farm_host(board_type, boardname):
    """Look up the farm host (board server) for a known board name via cluster-ping."""
    try:
        result = subprocess.run(
            ["/proj/systest/bin/cluster-ping", board_type],
            capture_output=True, text=True, timeout=60
        )
    except Exception:
        return None
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] == boardname:
            return parts[1]
    return None


# ── File helpers ─────────────────────────────────────────────────────

def copy_to_home(local_path, dest_name):
    """Copy a file to ~/ (NFS home, visible from all farm hosts)."""
    home = os.path.expanduser("~")
    dest = os.path.join(home, dest_name)
    if os.path.abspath(local_path) != os.path.abspath(dest):
        shutil.copy2(local_path, dest)
        print(f"[Setup] {os.path.basename(local_path)} -> {dest}")
    return dest


# ── TCL script generation ───────────────────────────────────────────
#
# XSDB wraps readline (rlwrap) which makes interactive pexpect parsing
# unreliable — ANSI codes, inconsistent prompts, and output interleaving
# cause the tar/targets commands to return empty or garbled data.
#
# The fix: generate a TCL script with all XSDB commands and `source` it
# from the xsdb% prompt. TCL `puts` markers provide reliable delimiters
# that pexpect can match without parsing xsdb prompts. The `targets`
# output is written to a file to bypass rlwrap entirely.

def write_deploy_tcl(boot_bin_path, tcl_path, targets_file):
    """TCL script: connect, program BOOT.BIN, wait for boot, list targets."""
    with open(tcl_path, 'w') as f:
        f.write(f'''\
puts "===DEPLOY_START==="
conn
after 3000
puts "===CONN_DONE==="
tar 11
device program {boot_bin_path}
puts "===PROG_DONE==="
after 20000
set fp [open "{targets_file}" w]
puts $fp [targets]
close $fp
puts "===TARGETS_END==="
''')


def write_check_tcl(tcl_path, targets_file):
    """TCL script: connect and list targets only (no deployment)."""
    with open(tcl_path, 'w') as f:
        f.write(f'''\
puts "===CHECK_START==="
conn
after 3000
set fp [open "{targets_file}" w]
puts $fp [targets]
close $fp
puts "===TARGETS_END==="
''')


# ── Target parsing and APU selection ─────────────────────────────────

def parse_targets_file(targets_file):
    """Parse XSDB 'targets' output from a file written by the TCL script.

    Returns list of dicts with keys: id, label, state, type, core_index.
    Aligned with board_test_template.py _parse_tar_listing().
    """
    cores = []
    try:
        with open(targets_file) as f:
            text = f.read()
    except FileNotFoundError:
        print(f"  [WARN] Targets file not found: {targets_file}")
        return cores

    for line in text.splitlines():
        m = re.match(r'^\s*(\d+)\s*\*?\s*(.+)$', line)
        if not m:
            continue
        num, label = int(m.group(1)), m.group(2).strip()
        state = "Unknown"
        for s in ("Running", "Stopped", "Halted", "No Power", "Sleeping"):
            if s in label:
                state = s
                break
        core_type = "other"
        if any(x in label for x in ('Cortex-A72', 'Cortex-A53', 'Cortex-A78')):
            core_type = "apu"
        elif any(x in label for x in ('Cortex-R5', 'Cortex-R52')):
            core_type = "rpu"
        mi = re.search(r'#\s*(\d+)', label)
        core_index = int(mi.group(1)) if mi else None
        cores.append({
            'id': num, 'label': label, 'state': state,
            'type': core_type, 'core_index': core_index,
        })
    return cores


def select_apu_tar(apu_cores, mode, explicit_tar=None):
    """Choose which APU core to target, matching board_test_template.py logic.

    Modes:
      primary  — first Running APU, else first APU in list
      free     — first APU not in Running/No Power state (prefer higher core #)
      explicit — use explicit_tar directly (must be a valid APU tar id)
    """
    if not apu_cores:
        return None

    mode = (mode or "primary").lower()

    if mode == "explicit":
        if explicit_tar is None:
            print("  [ERROR] --apu-mode explicit requires --apu-tar N.")
            return None
        ids = {c['id'] for c in apu_cores}
        if explicit_tar not in ids:
            print(f"  [ERROR] --apu-tar {explicit_tar} not in APU targets {sorted(ids)}.")
            return None
        return explicit_tar

    if mode == "free":
        busy = {"Running", "No Power"}
        candidates = [c for c in apu_cores if c['state'] not in busy]
        if not candidates:
            print("  [WARN] APU_DEPLOY_MODE=free: all APU cores are Running or No Power.")
            for c in apu_cores:
                print(f"    tar {c['id']}: {c['label']}")
            print("  No idle core available for debug server.")
            return None
        candidates.sort(
            key=lambda c: (
                c['core_index'] is not None,
                c['core_index'] if c['core_index'] is not None else -1
            ),
            reverse=True,
        )
        chosen = candidates[0]
        print(f"  [APU free] Selected tar {chosen['id']} ({chosen['label']}) — not Running.")
        return chosen['id']

    # primary: first Running, else first listed
    running = [c for c in apu_cores if c['state'] == 'Running']
    if running:
        c = running[0]
        print(f"  [APU primary] Selected tar {c['id']} ({c['label']}) — Running.")
        return c['id']
    c = apu_cores[0]
    print(f"  [APU primary] No Running APU; using first listed tar {c['id']}.")
    return c['id']


def print_board_status(cores):
    """Print a formatted board status table from parsed targets."""
    apu_cores = [c for c in cores if c['type'] == 'apu']
    rpu_cores = [c for c in cores if c['type'] == 'rpu']
    running_apu = [c for c in apu_cores if c['state'] == 'Running']
    running_rpu = [c for c in rpu_cores if c['state'] == 'Running']

    for c in cores:
        marker = " <<<" if c['state'] == 'Running' else ""
        print(f"  tar {c['id']:3d}  {c['label']}{marker}")

    print()
    if running_apu:
        names = ', '.join(f"tar {c['id']}" for c in running_apu)
        print(f"  [PASS] APU running: {names}")
    else:
        print(f"  [ -- ] No APU core in Running state.")

    if running_rpu:
        names = ', '.join(f"tar {c['id']}" for c in running_rpu)
        print(f"  [PASS] RPU running: {names}")
    else:
        print(f"  [ -- ] No RPU core in Running state.")

    return running_apu, running_rpu


def verify_running_application(cores, running_apu, running_rpu, *, after_deploy):
    """Return True if at least one APU or RPU is Running; else print [FAIL] and return False."""
    if not cores:
        print("\n[FAIL] Cannot verify application state: no XSDB targets were parsed.")
        print("  Check XSDB connection, ~/aie_debug_targets.txt, and lab xsdb/tar setup.")
        return False
    if running_apu or running_rpu:
        print("\n  [PASS] Application presence check: at least one APU or RPU is Running.")
        return True
    if after_deploy:
        print("\n[FAIL] No application running on APU or RPU after programming BOOT.BIN.")
        print("  No core reports Running in XSDB targets — image may not have booted or stalled.")
    else:
        print("\n[FAIL] No application running on APU or RPU.")
        print("  No APU or RPU core is in Running state. Deploy BOOT.BIN or fix the board before debugging.")
    return False


def cleanup_systest_session(child, board_prompt):
    """Best-effort exit from xsdb/systest so we do not orphan pexpect on early failure."""
    if child is None:
        return
    try:
        if child.isalive():
            child.sendline("exit")
            child.expect(board_prompt, timeout=10)
    except (pexpect.TIMEOUT, pexpect.EOF, Exception):
        pass
    try:
        child.close()
    except Exception:
        pass


# ── TCP probe ────────────────────────────────────────────────────────

def probe_debug_server(farm_host, username, board_ip, port=DEFAULT_PORT):
    """Probe the debug server via SSH to the farm host."""
    ssh_target = f"{username}@{farm_host}" if username else farm_host
    cmd = f"python3 ~/resnet_binary_client.py {board_ip} --info"
    try:
        r = subprocess.run(
            ['ssh', '-o', 'StrictHostKeyChecking=no',
             '-o', 'ConnectTimeout=10', ssh_target, cmd],
            capture_output=True, text=True, timeout=20
        )
        stdout = r.stdout.strip()
        if r.returncode == 0 and 'status=0x00' in stdout:
            return True, stdout
        return False, stdout or r.stderr.strip()
    except subprocess.TimeoutExpired:
        return False, "SSH command timed out"
    except Exception as e:
        return False, str(e)


def probe_with_retries(farm_host, username, board_ip, max_attempts=6):
    """Probe the debug server with exponential backoff."""
    for attempt in range(max_attempts):
        ok, detail = probe_debug_server(farm_host, username, board_ip)
        if ok:
            return True, detail
        wait = 5 * (attempt + 1)
        print(f"  Attempt {attempt + 1}/{max_attempts}: not ready. Waiting {wait}s...")
        time.sleep(wait)
    return False, detail


def print_success(ssh_target, board_ip, detail):
    """Print the success banner with Claude commands."""
    print(f"  [PASS] {detail}")
    print(f"\n{'=' * 60}")
    print("Debug channel ready.")
    print(f"\nClaude commands:")
    print(f'  ssh {ssh_target} "python3 ~/resnet_binary_client.py {board_ip} --info"')
    print(f'  ssh {ssh_target} "python3 ~/resnet_binary_client.py {board_ip} --read MMIO_ADDR"')
    print(f'  ssh {ssh_target} "python3 ~/resnet_binary_client.py {board_ip} --write MMIO_ADDR VALUE"')
    print(f"\nMMIO address = 0x20000000000 + (col << 25) + (row << 20) + offset")
    print(f"  Example: tile (0, 3) offset 0x32004 -> 0x20000332004  (not 0x200006… — that is shim row 0)")
    print(f"{'=' * 60}")


def print_failure(ssh_target, board_ip, detail):
    """Print failure info with troubleshooting steps."""
    print(f"  [FAIL] Debug server not responding.")
    print(f"  Last probe: {detail}")
    print(f"\n  Troubleshooting:")
    print(f"  1. Serial console: ssh {ssh_target} then systest-client, connect com0")
    print(f"  2. Ping: ssh {ssh_target} 'ping -c 3 {board_ip}'")
    print(f"  3. BOOT.BIN must be a bootgen bundle (>2 MB, not PDI-only ~800 KB)")


# ── Main ─────────────────────────────────────────────────────────────

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.normpath(os.path.join(script_dir, ".."))

    p = argparse.ArgumentParser(
        description="Deploy and verify the AIE TCP debug server on VEK280",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  # Deploy debug server BOOT.BIN:
  python3 aie_debug_attach.py --boot-bin ../example/resnet_debug_adapter/Vek280BOOT.BIN

  # Deploy to a free APU core (don't disturb running app):
  python3 aie_debug_attach.py --boot-bin path/to/BOOT.BIN --apu-mode free

  # Quick TCP check (no deployment):
  python3 aie_debug_attach.py --check-only --farm-host muscaria18

  # After success, read AIE registers:
  ssh user@farm-host "python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004"
""")
    p.add_argument("--board", default=os.environ.get("BOARDNAME", ""),
                   help="Board name (e.g. vek280-4). Auto-discovers if omitted.")
    p.add_argument("--board-type", default="vek280",
                   help="Board type for cluster-ping (default: vek280)")
    p.add_argument("--device-rev", default="",
                   help="Device revision filter for cluster-ping")
    p.add_argument(
        "--farm-host", "--palip",
        dest="farm_host",
        metavar="HOST",
        default=os.environ.get("FARM_HOST", os.environ.get("PALIP", "")),
        help="Farm host (board server) SSH hostname; env FARM_HOST or PALIP; legacy: --palip",
    )
    p.add_argument("--username", default=os.environ.get("USER", ""),
                   help="SSH username (default: $USER)")
    p.add_argument("--boot-bin", default="",
                   help="BOOT.BIN to program (triggers full deployment)")
    p.add_argument("--board-ip", default=DEFAULT_BOARD_IP,
                   help=f"Debug server IP on the board (default: {DEFAULT_BOARD_IP})")
    p.add_argument("--apu-mode", choices=("primary", "free", "explicit"),
                   default=os.environ.get("APU_DEPLOY_MODE", "primary"),
                   help="APU selection: primary (first Running), "
                        "free (idle core), explicit (--apu-tar N)")
    p.add_argument("--apu-tar", type=int, default=None,
                   help="xsdb tar index for explicit APU selection")
    p.add_argument("--check-only", action="store_true",
                   help="Just probe TCP, no systest or deployment")
    p.add_argument("--keep-alive", action="store_true",
                   help="Keep systest session open after deployment")
    args = p.parse_args()

    if args.apu_tar is not None and args.apu_mode != "explicit":
        args.apu_mode = "explicit"

    username = args.username
    boardname = args.board
    farm_host = args.farm_host

    # Copy client to NFS home (needed for SSH-based probes)
    client_src = os.path.join(repo_root, "clients/resnet_binary_client.py")
    if os.path.exists(client_src):
        copy_to_home(client_src, "resnet_binary_client.py")

    # ── Mode 1: check-only ───────────────────────────────────────────
    if args.check_only:
        if not farm_host:
            if boardname:
                farm_host = lookup_farm_host(args.board_type, boardname) or ""
            if not farm_host:
                result = discover_board(args.board_type)
                if result:
                    boardname, farm_host = result
        if not farm_host:
            print("Error: need --farm-host (or --board for discovery) to probe the server.")
            sys.exit(1)
        ssh_target = f"{username}@{farm_host}" if username else farm_host
        ensure_ssh_key_auth(ssh_target)
        print(f"[Check] Probing {args.board_ip}:{DEFAULT_PORT} via {farm_host}...")
        ok, detail = probe_debug_server(farm_host, username, args.board_ip)
        if ok:
            print_success(ssh_target, args.board_ip, detail)
        else:
            print(f"[FAIL] No debug server on {args.board_ip}:{DEFAULT_PORT}")
            print(f"  Detail: {detail}")
            print(f"  Deploy with: python3 {os.path.basename(__file__)} "
                  f"--boot-bin path/to/Vek280BOOT.BIN --board BOARDNAME")
        sys.exit(0 if ok else 1)

    # ── Discovery ────────────────────────────────────────────────────
    if not boardname:
        result = discover_board(args.board_type, args.device_rev)
        if result is None:
            print("Error: no board available. Specify --board BOARDNAME.")
            sys.exit(1)
        boardname, farm_host = result
    elif not farm_host:
        found = lookup_farm_host(args.board_type, boardname)
        if found:
            farm_host = found
            print(f"[Discovery] {boardname} -> {farm_host}")

    # ── Validate BOOT.BIN ────────────────────────────────────────────
    boot_bin_home = ""
    if args.boot_bin:
        boot_bin_local = os.path.abspath(args.boot_bin)
        if not os.path.exists(boot_bin_local):
            print(f"Error: BOOT.BIN not found: {boot_bin_local}")
            sys.exit(1)
        size_mb = os.path.getsize(boot_bin_local) / (1024 * 1024)
        if size_mb < 1.0:
            print(f"Warning: BOOT.BIN is {size_mb:.1f} MB — likely PDI-only. "
                  f"A bootgen bundle with ELF should be ~2.7 MB.")
        boot_bin_home = copy_to_home(boot_bin_local, "debug_test_boot.bin")

    # ── Generate TCL script ──────────────────────────────────────────
    tcl_path = os.path.expanduser("~/aie_debug_deploy.tcl")
    targets_file = os.path.expanduser("~/aie_debug_targets.txt")
    if boot_bin_home:
        write_deploy_tcl(boot_bin_home, tcl_path, targets_file)
    else:
        write_check_tcl(tcl_path, targets_file)

    # ── Banner ───────────────────────────────────────────────────────
    mode_label = "Deploy" if boot_bin_home else "Status Check"
    print(f"\n{'=' * 60}")
    print(f"AIE Debug {mode_label}")
    print(f"  Board    : {boardname}")
    if boot_bin_home:
        print(f"  BOOT.BIN : {args.boot_bin}")
    print(f"  Board IP : {args.board_ip}")
    print(f"  APU mode : {args.apu_mode}"
          + (f" (tar {args.apu_tar})" if args.apu_tar is not None else ""))
    if farm_host:
        print(f"  Farm host: {farm_host}")
    print(f"{'=' * 60}\n")

    # ── Step 1: systest + power ──────────────────────────────────────
    board_prompt = rf'\[{re.escape(boardname)}\]\s*Systest[#>]'
    print("[Step 1] Connecting to systest...")
    child = pexpect.spawn(f"{SYSTEST_BIN} {boardname}",
                          encoding='utf-8', timeout=SYSTEST_TIMEOUT)
    child.logfile_read = sys.stdout
    child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)

    if boot_bin_home:
        print("\n[Step 1] Power cycling board...")
        child.sendline("power 0")
        child.expect(board_prompt, timeout=60)
        time.sleep(2)
        child.sendline("power 1")
        child.expect(board_prompt, timeout=60)
        time.sleep(3)
        print("[Step 1] Board powered on.\n")

    # ── Step 2: xsdb + TCL script ────────────────────────────────────
    print("[Step 2] Opening XSDB...")
    child.sendline("xsdb")
    idx = child.expect([r'xsdb%', r'Unrecognized', pexpect.TIMEOUT], timeout=15)
    if idx != 0:
        alt = "/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb"
        child.sendline(alt)
        child.expect(r'xsdb%', timeout=30)
    time.sleep(1)

    action = "Deploying BOOT.BIN" if boot_bin_home else "Checking targets"
    print(f"[Step 2] {action} via TCL script ({tcl_path})...")
    child.sendline(f"source {tcl_path}")
    idx = child.expect([r'===TARGETS_END===', pexpect.TIMEOUT], timeout=180)
    full_output = child.before or ''

    if idx == 1:
        print(f"\n[ERROR] TCL script timed out after 180s.")
        print(f"XSDB output (last 2000 chars):")
        print(full_output[-2000:])
        child.close()
        sys.exit(1)

    if boot_bin_home:
        if 'Error' in full_output or 'error' in full_output.lower():
            err_lines = [l.strip() for l in full_output.splitlines()
                         if 'error' in l.lower() and l.strip()]
            if err_lines:
                print(f"\n[WARN] Possible errors during deployment:")
                for l in err_lines[:5]:
                    print(f"  {l}")

    # ── Step 3: board status + APU selection ──────────────────────────
    print("\n[Step 3] Board status:")
    cores = parse_targets_file(targets_file)
    if not cores:
        print("  (no targets parsed from file)")

    running_apu, running_rpu = print_board_status(cores) if cores else ([], [])

    ok_running = verify_running_application(
        cores, running_apu, running_rpu, after_deploy=bool(boot_bin_home))
    if not ok_running:
        cleanup_systest_session(child, board_prompt)
        sys.exit(1)

    apu_cores = [c for c in cores if c['type'] == 'apu']
    if apu_cores:
        selected = select_apu_tar(apu_cores, args.apu_mode, args.apu_tar)
        if selected is not None:
            print(f"\n  APU target for debug operations: tar {selected}")

    exit_code = 0

    # ── Step 4: probe TCP ────────────────────────────────────────────
    if not farm_host:
        print(f"\n[Step 4] Farm host not known — cannot verify TCP.")
        print(f"  Specify --farm-host HOSTNAME (or --palip) to enable TCP probe.")
    else:
        ssh_target = f"{username}@{farm_host}" if username else farm_host
        ensure_ssh_key_auth(ssh_target)
        print(f"\n[Step 4] Probing debug server at {args.board_ip}:{DEFAULT_PORT}...")
        ok, detail = probe_with_retries(farm_host, username, args.board_ip)
        if ok:
            print_success(ssh_target, args.board_ip, detail)
        else:
            print_failure(ssh_target, args.board_ip, detail)
            exit_code = 1

    # ── Keep alive or clean up ───────────────────────────────────────
    if args.keep_alive:
        print("\n[Session] systest active. Press Ctrl+C to disconnect.\n")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[Cleanup] Disconnecting...")
    else:
        try:
            child.sendline("exit")
            child.expect(board_prompt, timeout=10)
        except (pexpect.TIMEOUT, pexpect.EOF):
            pass

    child.close()
    print("[Done]")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
