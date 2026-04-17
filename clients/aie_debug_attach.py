#!/usr/bin/env python3
"""Farm automation: systest + XSDB to load the baremetal TCP debug server on VEK280 APU.

Purpose:
  - Attach-only: ``--elf`` (+ ``--board``) → console 1 systest/XSDB for ``targets`` / running-app checks →
    optional **console 2** (``ssh`` → ``systest-client`` → ``xsdb`` on ``AIEDBG_COM0_HOST`` / ``cluster-ping`` host):
    idle Cortex-A72 from ``targets`` → ``tar`` / ``rst -proc`` / ``dow -force`` debug ELF / ``con``.
    If no console-2 host resolves, debug ``dow`` uses console 1 XSDB. **No** hardcoded ``tar`` id.
  - Reproduce: ``--boot-bin`` + ``--customer-elf`` → console 1 ``device program`` BOOT; optional console 2
    **customer** ELF only (``AIEDBG_XSDB_CUSTOMER_TAR``, default 6). **No** debug-server ELF — run attach-only
    after for TCP :5555. Copies artifacts to ``~/`` for XSDB paths.

Usage: Normally via ``aiedbg-deploy`` / ``scripts/lab_deploy_cli.py``. Direct:
  ``python3 clients/aie_debug_attach.py --help``. Needs ``pexpect`` (``pip install ".[attach]"``).
  Run on a host with ``/proj/systest/bin/systest``. Ping/TCP verification uses the farm host from
  ``--farm-host`` or, when omitted, resolved from ``--board`` via cluster-ping; not for opening XSDB.

See: README.md (Deploy, Run), buildfromsrc.md (server ELF), docs/aie-debug-framework/aiedbg-cli-spec.md.
"""

import subprocess
import os
import re
import sys
import time
import argparse
import shutil
import importlib.util
import threading
import queue
import socket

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
# Default A72 for debug-server dow: #1 (dual-apu ELF; customer stays on #0).
DEFAULT_APU_CORE = 1


class TargetParseError(Exception):
    """Base exception for target parsing errors"""
    def __init__(self, message, targets_text=None):
        super().__init__(message)
        self.targets_text = targets_text

class TargetNotFoundError(TargetParseError):
    """Raised when specified APU core target not found in XSDB output"""
    def __init__(self, core_number, available_cores=None, targets_text=None):
        available = ', '.join(f"#{c}" for c in sorted(available_cores)) if available_cores else "none"
        message = f"Cortex-A72 #{core_number} not found in targets output. Available cores: {available}"
        super().__init__(message, targets_text)
        self.core_number = core_number
        self.available_cores = available_cores or []

def parse_targets_output(targets_text):
    """
    Parse XSDB targets output to extract Cortex-A72 core information

    Args:
        targets_text: Raw XSDB targets command output string

    Returns:
        Dict[int, Dict]: Mapping of core_number -> {'target_id': int, 'state': str}

    Example:
        Input: "  6*  Cortex-A72 #0 (Running, 0x14008)"
        Output: {0: {'target_id': 6, 'state': 'Running'}}

    Raises:
        TargetParseError: If targets_text appears malformed
    """
    if not isinstance(targets_text, str):
        raise TargetParseError("targets_text must be a string")
    if not targets_text.strip():
        raise TargetParseError("targets_text cannot be empty")

    cores = {}
    # Match "(Running, 0x...)" or "(FPD domain isolation)" — no comma required after state
    pattern = r'^\s*(\d+)\*?\s+.*?Cortex-A72\s+#(\d+)\s*\(([^)]+)\)'

    for line in targets_text.split('\n'):
        if 'Cortex-A72' in line:
            match = re.match(pattern, line)
            if match:
                target_id = int(match.group(1))
                core_num = int(match.group(2))
                inner = match.group(3).strip()
                # Prefer first clause before comma when present
                state = inner.split(',', 1)[0].strip()
                cores[core_num] = {'target_id': target_id, 'state': state}

    return cores

def find_a72_core_target(targets_text, core_number):
    """
    Parse XSDB targets output to find Cortex-A72 core target ID

    Args:
        targets_text: Raw XSDB targets command output
        core_number: Core number (0 or 1)

    Returns:
        int: XSDB target ID for the specified core

    Raises:
        TargetNotFoundError: If core not found in targets
        TargetParseError: If input is malformed
    """
    cores = parse_targets_output(targets_text)
    available_cores = list(cores.keys())

    if core_number not in cores:
        raise TargetNotFoundError(core_number, available_cores, targets_text)

    return cores[core_number]['target_id']


class PrerequisiteError(Exception):
    """Raised when deployment prerequisites not met"""
    pass

def validate_deployment_prerequisites(targets_text):
    """
    Validate prerequisites for dual-APU deployment

    Relaxed policy: at least one app running + A72 cores exist

    Returns:
        tuple: (core0_target_id, core1_target_id)
    """
    # Check for any running application (APU/RPU)
    running_found = False
    for line in targets_text.split('\n'):
        if 'Running' in line:
            running_found = True
            break

    if not running_found:
        raise PrerequisiteError("No running application found - board may not be booted")

    # Find both A72 cores
    try:
        core0_target = find_a72_core_target(targets_text, 0)
        core1_target = find_a72_core_target(targets_text, 1)
        return core0_target, core1_target
    except TargetNotFoundError as e:
        raise PrerequisiteError(f"Required A72 cores not available: {e}")


def _a72_state_is_busy_for_debug(state: str) -> bool:
    """True if this A72 is not a good default for loading the debug server (busy / off)."""
    s = (state or "").strip().lower()
    return s in ("running", "no power")


def _pick_idle_a72_for_debug_server(cores: dict) -> tuple[int, int] | None:
    """Pick highest-numbered A72 core that is not Running / No Power. Returns (core_num, tar_id) or None."""
    idle = [
        (cn, cores[cn]["target_id"], cores[cn].get("state", ""))
        for cn in cores
        if not _a72_state_is_busy_for_debug(cores[cn].get("state", ""))
    ]
    if not idle:
        return None
    idle.sort(key=lambda t: t[0], reverse=True)
    cn, tid, _st = idle[0]
    return cn, tid


def resolve_elf_deploy_target(
    targets_text,
    apu_mode="primary",
    apu_core=None,
    *,
    prefer_idle_debug_apu: bool = True,
    fallback_when_no_idle: bool = False,
):
    """
    Choose which Cortex-A72 XSDB target receives the debug-server ELF.

    - If ``apu_core`` is ``0`` or ``1``, that logical core is used (explicit ``--apu-core``).
    - If ``apu_core`` is ``None`` and ``prefer_idle_debug_apu`` is True (default), scan ``targets``
      for an A72 **not** in ``Running`` or ``No Power`` and prefer the **highest** core index
      (typical dual-A72: customer Running on #0, idle on #1). ``tar`` values (e.g. 6 vs 7) come from
      the parsed listing, not a hardcoded index.
    - If no idle core exists: when ``fallback_when_no_idle`` is False (default for attach), raises
      ``PrerequisiteError`` so we do not silently ``dow`` onto a busy customer core. When True, falls back
      to the default A72 index with a warning (set env ``AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1``).
    - If ``prefer_idle_debug_apu`` is False and ``apu_core`` is None, uses that default core without scanning (legacy).

    ``apu_mode`` is reserved for future policy; only ``apu_core`` and idle scan apply today.

    Returns:
        tuple: (logical_core_index, xsdb_target_id, log_line)

    Raises:
        PrerequisiteError: If the chosen A72 is not in XSDB targets.
    """
    _ = apu_mode
    cores = parse_targets_output(targets_text)
    if not cores:
        raise PrerequisiteError(
            "No Cortex-A72 cores found in XSDB targets. Board may not be booted."
        )

    if apu_core is not None:
        core = int(apu_core)
        if core not in cores:
            raise PrerequisiteError(
                f"Cortex-A72 #{core} not found in XSDB targets."
            )
        tid = cores[core]["target_id"]
        state = cores[core]["state"]
        return (
            core,
            tid,
            f"[Orchestrator] Deploy target: A72 #{core} (tar {tid}, current state: {state}; --apu-core)",
        )

    if prefer_idle_debug_apu:
        picked = _pick_idle_a72_for_debug_server(cores)
        if picked is not None:
            core, tid = picked
            state = cores[core]["state"]
            return (
                core,
                tid,
                f"[Orchestrator] Deploy target: A72 #{core} (tar {tid}, state: {state}; "
                f"idle A72 chosen from targets scan)",
            )
        if not fallback_when_no_idle:
            raise PrerequisiteError(
                "No idle Cortex-A72 for the debug server: every APU in XSDB `targets` is "
                "Running or No Power. Boot the customer app first, or pass --apu-core N to force a core, "
                "or use --no-idle-debug-apu for legacy fixed-core selection, or set "
                "AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 to allow fallback with a warning."
            )
        core = DEFAULT_APU_CORE if DEFAULT_APU_CORE in cores else max(cores.keys())
        tid = cores[core]["target_id"]
        state = cores[core]["state"]
        return (
            core,
            tid,
            f"[Orchestrator] Deploy target: A72 #{core} (tar {tid}, state: {state}; "
            f"[WARN] no idle A72 (all Running or No Power); using fallback core)",
        )

    core = DEFAULT_APU_CORE if DEFAULT_APU_CORE in cores else min(cores.keys())
    if core not in cores:
        raise PrerequisiteError(
            f"Cortex-A72 #{core} not found in XSDB targets."
        )
    tid = cores[core]["target_id"]
    state = cores[core]["state"]
    return (
        core,
        tid,
        f"[Orchestrator] Deploy target: A72 #{core} (tar {tid}, current state: {state}; fixed core, no idle scan)",
    )


def _xsdb_text(spawn, maxlen=4000):
    """Recent pexpect buffer as str (spawn.before is str when encoding is set)."""
    buf = getattr(spawn, "before", None)
    if buf is None:
        return ""
    if isinstance(buf, bytes):
        return buf.decode(errors="replace")[-maxlen:]
    if isinstance(buf, str):
        return buf[-maxlen:]
    return ""


def _xsdb_tail_attach(buf, max_chars=12000):
    """Full XSDB response for last command (pexpect `before`), same style as deploy_customer_lab."""
    if not buf:
        return ""
    t = buf.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(t) <= max_chars:
        return t
    return "...[truncated — open interactive xsdb on farm for full text]\n" + t[-max_chars:]


def _append_xsdb_buf(
    xsdb_log: list[str],
    label: str,
    spawn,
    *,
    skip_if_empty: bool = False,
) -> None:
    text = _xsdb_tail_attach(getattr(spawn, "before", None))
    if not text.strip():
        if skip_if_empty:
            return
        text = "(no text captured before next xsdb% prompt — same as typing the command by hand)"
    xsdb_log.append(f"\n=== XSDB: {label} ===\n{text}\n=== end {label} ===\n")


def _flush_xsdb_buf(xsdb_log: list[str], *, subtitle: str) -> None:
    print("\n" + "=" * 72, flush=True)
    print(f"XSDB verbatim — {subtitle}", flush=True)
    print("=" * 72, flush=True)
    if xsdb_log:
        sys.stdout.write("".join(xsdb_log))
    else:
        print("(no XSDB bodies buffered)\n", flush=True)
    print("=" * 72 + "\n", flush=True)


_deploy_customer_lab_mod = None


def _load_deploy_customer_lab_mod(repo_root: str):
    """Lazy-load ``scripts/deploy_customer_lab.py`` for shared console-2 XSDB helpers."""
    global _deploy_customer_lab_mod
    if _deploy_customer_lab_mod is not None:
        return _deploy_customer_lab_mod
    path = os.path.join(repo_root, "scripts", "deploy_customer_lab.py")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"expected {path} (clone layout; COM0 reuse)")
    spec = importlib.util.spec_from_file_location("aiedbg_deploy_customer_lab_com0", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(f"could not load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _deploy_customer_lab_mod = mod
    return mod


_DOW_FAILURE = re.compile(
    r"Failed to download|FPD domain isolation|power-on-reset|program counter register|"
    r"No such file|cannot open|unable to open",
    re.IGNORECASE,
)


def warn_if_a72_not_usable(cores):
    """Print when A72 are listed but none Running — dow on A72 #1 will usually fail."""
    if not cores:
        return
    a72 = [c for c in cores if "Cortex-A72" in c.get("label", "")]
    if not a72:
        return
    if any(c.get("state") == "Running" for c in a72):
        return
    print(
        "\n  [WARN] No Cortex-A72 core is Running. After BOOT.BIN + your app, expect A72 #0 Running.",
        "\n         FPD domain isolation here means the application APU domain is not up; ``dow`` on A72",
        "\n         typically fails. Cortex-A53 Running is not a substitute for A72 bring-up.",
        sep="",
    )


def deploy_elf_to_core(xsdb_session, target_id, elf_path, timeout=30, predow_commands=None):
    """
    Deploy ELF to specific XSDB target using dow -force

    Args:
        xsdb_session: pexpect session in XSDB mode
        target_id: XSDB target number
        elf_path: Path to ELF file
        timeout: Command timeout in seconds
        predow_commands: Optional list of XSDB command strings to run after ``tar`` and before ``dow``

    Returns:
        bool: True if deployment successful

    Raises:
        RuntimeError: If deployment fails
    """
    try:
        dow_timeout = max(timeout, 120)
        predow_commands = predow_commands or []

        # Select target
        xsdb_session.sendline(f"tar {target_id}")
        index = xsdb_session.expect(["xsdb%", "Error", pexpect.TIMEOUT], timeout=timeout)
        if index != 0:
            raise RuntimeError(f"Failed to select target {target_id}")

        # Reset the processor — handles both running cores (stops + resets) and
        # power-on-reset cores.  We skip ``stop`` because it prints
        # "The core is held in power-on-reset" whose text can leak into the
        # dow-force expect and trigger a false failure via rlwrap buffering.
        xsdb_session.sendline("rst -proc")
        xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=timeout)
        time.sleep(0.5)
        # Drain any leftover rlwrap/ANSI noise so dow's expect starts clean
        try:
            xsdb_session.read_nonblocking(size=8192, timeout=0.5)
        except (pexpect.TIMEOUT, pexpect.EOF):
            pass

        for cmd in predow_commands:
            xsdb_session.sendline(cmd)
            index = xsdb_session.expect(["xsdb%", "Error", pexpect.TIMEOUT], timeout=timeout)
            if index != 0:
                tail = _xsdb_text(xsdb_session)
                raise RuntimeError(f"xsdb pre-dow command failed: {cmd!r} tail={tail!r}")

        # Download ELF — never match ``xsdb%`` here: rlwrap can surface a stale prompt before ``dow`` output,
        # which produced false "success" while XSDB later printed Failed to download / FPD isolation.
        xsdb_session.sendline(f"dow -force {elf_path}")
        try:
            index = xsdb_session.expect(
                [
                    "Failed to download",
                    "FPD domain isolation",
                    "power-on-reset",
                    "Successfully downloaded",
                    "Successfully downloaded Program",
                    "Error",
                ],
                timeout=dow_timeout,
            )
        except pexpect.TIMEOUT:
            index = None

        if index in (0, 1, 2, 5):
            tail = _xsdb_text(xsdb_session)
            try:
                xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=15)
            except Exception:
                pass
            raise RuntimeError(
                f"dow -force failed for {elf_path!r}. "
                f"Hints: FPD isolation → boot/device program + app on A72 #0; "
                f"power-on-reset on A72 #1 → tar <A72#1>; rst -proc; then dow; "
                f"Reset catch / 'cannot find program counter' → try stp once or twice then dow. "
                f"Tail: {tail!r}"
            )
        if index in (3, 4):
            try:
                xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=30)
            except pexpect.TIMEOUT:
                pass
            tail2 = _xsdb_text(xsdb_session)
            if _DOW_FAILURE.search(tail2):
                raise RuntimeError(f"dow -force failed after success banner. Tail: {tail2!r}")
        elif index is None:
            try:
                xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=20)
            except pexpect.TIMEOUT:
                raise RuntimeError(f"dow -force timed out after {dow_timeout}s for {elf_path!r}")
            tail = _xsdb_text(xsdb_session)
            if _DOW_FAILURE.search(tail):
                raise RuntimeError(
                    f"dow -force failed for {elf_path!r}. "
                    f"If you see FPD domain isolation, boot with BOOT.BIN + app so A72 is released, not only A53. "
                    f"Tail: {tail!r}"
                )

        # Drain ALL leftover rlwrap noise before sending con — the dow
        # progress output leaves multiple stale "xsdb%" prompts in the buffer
        # which cause expect to match immediately, before XSDB processes con.
        time.sleep(2)
        while True:
            try:
                xsdb_session.read_nonblocking(size=16384, timeout=1)
            except (pexpect.TIMEOUT, pexpect.EOF):
                break

        # Start execution — wait for the definitive "Running" banner, not
        # just "xsdb%" which can be a stale prompt.
        xsdb_session.sendline("con")
        index = xsdb_session.expect(["Running", "Error", pexpect.TIMEOUT], timeout=timeout)
        if index == 0:
            # Consume the trailing xsdb% prompt
            xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=10)
        if index != 0:
            b = _xsdb_text(xsdb_session)
            raise RuntimeError(f"Failed to start execution (con): {b!r}")

        return True

    except Exception as e:
        raise RuntimeError(f"ELF deployment failed: {e}")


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


def resolve_console2_farm_host(args, boardname: str) -> tuple[str, str]:
    """Farm host for console-2 XSDB (customer during reproduce, debugger during attach-only).

    Returns:
        ``(second_host, farm_from_cluster_ping_only)`` — second column from cluster-ping for
        ``boardname`` when ``AIEDBG_COM0_NO_CLUSTER_DEFAULT`` is not set, else ``""``; merged
        host prefers ``--com0-farm-host``, ``AIEDBG_SECOND_CLIENT_HOST``, ``AIEDBG_COM0_HOST``.
    """
    farm_for_console2 = ""
    if os.environ.get("AIEDBG_COM0_NO_CLUSTER_DEFAULT", "").strip().lower() not in (
        "1",
        "true",
        "yes",
        "on",
    ):
        farm_for_console2 = (lookup_farm_host(args.board_type, boardname) or "") if boardname else ""
    second_host = (
        (getattr(args, "com0_farm_host", None) or "").strip()
        or os.environ.get("AIEDBG_SECOND_CLIENT_HOST", "").strip()
        or os.environ.get("AIEDBG_COM0_HOST", "").strip()
        or farm_for_console2
    )
    return second_host, farm_for_console2


# ── File helpers ─────────────────────────────────────────────────────

def copy_to_home(local_path, dest_name):
    """Copy a file to ~/ (NFS home, visible from all farm hosts)."""
    home = os.path.expanduser("~")
    dest = os.path.join(home, dest_name)
    if os.path.abspath(local_path) != os.path.abspath(dest):
        shutil.copy2(local_path, dest)
        print(f"[Setup] {os.path.basename(local_path)} -> {dest}")
    return dest


# ── Verification Functions for Dual-APU Integration Testing ─────────

def _farm_ssh_target(farm_host, username):
    if not farm_host:
        return None
    return f"{username}@{farm_host}" if username else farm_host


def verify_board_reachability(board_ip, timeout=10, farm_host=None, username=None):
    """
    Verify L3 network reachability via ping (local host, or SSH to farm if farm_host set).

    Board IPs in the lab are often on a segment reachable from the farm server but not from
    a corporate workstation; pass farm_host/--farm-host so ping runs in the right place.
    """
    target = _farm_ssh_target(farm_host, username)
    if target:
        try:
            result = subprocess.run(
                [
                    'ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
                    '-o', 'ConnectTimeout=10', target,
                    'ping', '-c', '3', '-W', str(timeout), board_ip,
                ],
                capture_output=True, text=True, timeout=max(timeout + 20, 25),
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
            return False
    try:
        result = subprocess.run(
            ['ping', '-c', '3', '-W', str(timeout), board_ip],
            capture_output=True, text=True, timeout=timeout + 5
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return False


def verify_tcp_service(board_ip, port, timeout=10, farm_host=None, username=None):
    """Verify TCP port is open (local socket, or via resnet_binary_client on farm).

    Uses ``resnet_binary_client.py --info`` instead of inline ``python3 -c``
    because farm hosts often run tcsh which mangles parentheses in one-liners.
    """
    target = _farm_ssh_target(farm_host, username)
    if target:
        try:
            r = subprocess.run(
                [
                    'ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
                    '-o', 'ConnectTimeout=10', target,
                    f'python3 ~/resnet_binary_client.py {board_ip} --info',
                ],
                capture_output=True, text=True, timeout=timeout + 25,
            )
            return r.returncode == 0 and 'status=' in r.stdout
        except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
            return False
    try:
        with socket.create_connection((board_ip, port), timeout=timeout) as sock:
            pass
        return True
    except (socket.error, socket.timeout, Exception):
        return False


def verify_protocol_handshake(board_ip, port, timeout=10, farm_host=None, username=None):
    """Binary protocol device-info (opcode 0x01), local socket or via ``resnet_binary_client`` on farm."""
    target = _farm_ssh_target(farm_host, username)
    if target:
        cmd = f"python3 ~/resnet_binary_client.py {board_ip} --info"
        try:
            r = subprocess.run(
                [
                    'ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
                    '-o', 'ConnectTimeout=10', target, cmd,
                ],
                capture_output=True, text=True, timeout=max(timeout + 15, 25),
            )
            out = (r.stdout or '') + (r.stderr or '')
            return r.returncode == 0 and 'status=0x00' in out
        except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
            return False
    try:
        with socket.create_connection((board_ip, port), timeout=timeout) as sock:
            device_info_cmd = b'\x01\x00\x00\x00\x00\x00\x00\x00'
            sock.sendall(device_info_cmd)
            response = sock.recv(6)
            if len(response) < 6:
                return False
            return response[0] == 0x00
    except (socket.error, socket.timeout, Exception):
        return False


def verify_customer_preservation(initial_state, post_deploy_targets):
    """
    Verify customer application preservation using heuristic validation

    Args:
        initial_state: Dict with core_0_state, core_0_target_id, timestamp
        post_deploy_targets: XSDB targets output after deployment

    Returns:
        bool: True if customer application appears preserved, False otherwise
    """
    try:
        # Parse post-deployment targets
        cores = parse_targets_output(post_deploy_targets)

        # Check if Core 0 is still in the same state
        if 0 not in cores:
            return False  # Core 0 disappeared

        post_core0 = cores[0]

        # Core 0 should still be running if it was running before
        if initial_state['core_0_state'] == 'Running':
            if post_core0['state'] != 'Running':
                return False  # Customer app was disrupted

        # Additional timing-based heuristics could be added here
        # For now, basic state preservation check is sufficient

        return True

    except Exception:
        return False


def verify_tcp_service_with_retries(
    board_ip, port, max_attempts=3, base_delay=2, timeout=10,
    farm_host=None, username=None,
):
    """
    Verify TCP service availability with retry mechanism

    Args:
        board_ip: IP address of the target board
        port: TCP port number
        max_attempts: Maximum number of retry attempts
        base_delay: Base delay between retries in seconds
        timeout: Connection timeout for each attempt

    Returns:
        bool: True if TCP service becomes available, False if all attempts fail
    """
    for attempt in range(max_attempts):
        if verify_tcp_service(board_ip, port, timeout, farm_host=farm_host, username=username):
            return True

        if attempt < max_attempts - 1:  # Don't sleep after last attempt
            time.sleep(base_delay * (attempt + 1))  # Exponential backoff

    return False


def run_full_verification(board_ip, initial_state, post_deploy_targets,
                          farm_host=None, username=None):
    """
    Run complete multi-layer verification pipeline

    Args:
        board_ip: IP address of the target board
        initial_state: Initial core states before deployment
        post_deploy_targets: XSDB targets output after deployment
        farm_host: If set, ping/TCP/protocol run via SSH to this host (lab routing).
        username: SSH user for farm_host (optional if key uses default).

    Returns:
        Dict with verification results including success status and layer details
    """
    result = {
        'success': False,
        'layers_passed': 0,
        'failure_layer': None,
        'network_reachable': False,
        'tcp_available': False,
        'protocol_handshake': False,
        'customer_preserved': False
    }

    if farm_host:
        print(
            f"[Verify] Ping/TCP/protocol from farm host {farm_host!r} "
            f"(board subnet often not reachable from this machine)."
        )

    # Layer 1: Network reachability (L3)
    result['network_reachable'] = verify_board_reachability(
        board_ip, farm_host=farm_host, username=username)
    if not result['network_reachable']:
        result['failure_layer'] = 'network_reachability'
        return result
    result['layers_passed'] += 1

    # Layer 2: TCP service availability — retry because lwIP + PHY autoneg can
    # take 20-30 seconds after the core starts running.
    result['tcp_available'] = verify_tcp_service_with_retries(
        board_ip, DEFAULT_PORT, max_attempts=4, base_delay=5, timeout=10,
        farm_host=farm_host, username=username)
    if not result['tcp_available']:
        result['failure_layer'] = 'tcp_service'
        return result
    result['layers_passed'] += 1

    # Layer 3: Binary protocol handshake
    result['protocol_handshake'] = verify_protocol_handshake(
        board_ip, DEFAULT_PORT, farm_host=farm_host, username=username)
    if not result['protocol_handshake']:
        result['failure_layer'] = 'protocol_handshake'
        return result
    result['layers_passed'] += 1

    # Layer 4: Customer preservation validation
    result['customer_preserved'] = verify_customer_preservation(initial_state, post_deploy_targets)
    if not result['customer_preserved']:
        result['failure_layer'] = 'customer_preservation'
        return result
    result['layers_passed'] += 1

    # All layers passed
    result['success'] = True
    return result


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


def write_targets_refresh_tcl(tcl_path: str, targets_file: str) -> None:
    """TCL: dump ``targets`` to a file (no ``conn`` — use while already in XSDB after attach)."""
    with open(tcl_path, "w") as f:
        f.write(
            f'''\
set fp [open "{targets_file}" w]
puts $fp [targets]
close $fp
puts "===TARGETS_END==="
'''
        )


def _a72_states_from_cores(cores):
    """Map A72 core index (0, 1, …) to XSDB state string from parsed ``targets`` rows."""
    out = {}
    for c in cores:
        lab = c.get("label", "")
        if "Cortex-A72" not in lab:
            continue
        idx = c.get("core_index")
        if idx is None:
            continue
        out[idx] = c.get("state", "Unknown")
    return out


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
        for s in (
            "Running",
            "Stopped",
            "Halted",
            "Power On Reset",
            "Lock Step Mode",
            "No Power",
            "Sleeping",
        ):
            if s in label:
                state = s
                break
        if state == "Unknown" and "isolation" in label.lower():
            state = "Isolated"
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
        print("\n[FAIL] No application running on APU or RPU after ELF attach.")
        print("  No core reports Running in XSDB targets — image may not have booted or stalled.")
    else:
        print("\n[FAIL] No application running on APU or RPU.")
        print("  Boot the board with your application (BOOT.BIN + ELF) before attaching the debug server.")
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


def finish_systest_session(child, board_prompt, keep_alive: bool):
    """Exit XSDB/systest. If keep_alive, block first so the PTY stays open (board usually stays powered)."""
    if child is None or not child.isalive():
        return
    if keep_alive:
        ssh_hint = (
            "  From another terminal you can probe TCP, e.g.:\n"
            '  ssh USER@FARM "python3 ~/resnet_binary_client.py BOARD_IP --info"\n'
            "  (substitute USER, FARM, BOARD_IP from your attach command.)"
        )
        print(
            "\n[Keep-alive] Leaving this systest/XSDB session connected so the farm "
            "typically keeps the board powered and your A72 #0 workload can keep running.\n"
            + ssh_hint
            + "\n  Press Enter here when you are done (will exit XSDB then systest; "
            "many farms then run Power: OFF — see board-farm docs).\n"
            "  Or leave this process running indefinitely and use Ctrl+Z / another shell if your site allows."
        )
        try:
            input()
        except EOFError:
            pass
    cleanup_systest_session(child, board_prompt)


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
    detail = "No attempts made"
    for attempt in range(max_attempts):
        ok, detail = probe_debug_server(farm_host, username, board_ip)
        if ok:
            return True, detail
        wait = 5 * (attempt + 1)
        print(f"  Attempt {attempt + 1}/{max_attempts}: not ready. Waiting {wait}s...")
        time.sleep(wait)
    return False, detail


def print_success(ssh_target, board_ip, detail):
    """Print probe result; ends at Debug channel ready (no follow-on command hints)."""
    print(f"  [PASS] {detail}")
    print(f"\n{'=' * 60}")
    print("Debug channel ready.")
    print(f"{'=' * 60}")


def print_failure(ssh_target, board_ip, detail):
    """Print failure info with troubleshooting steps."""
    print(f"  [FAIL] Debug server not responding.")
    print(f"  Last probe: {detail}")
    print(f"\n  Troubleshooting:")
    print(f"  1. Serial console: ssh {ssh_target} then systest-client, connect com0")
    print(f"  2. Ping: ssh {ssh_target} 'ping -c 3 {board_ip}'")
    print(f"  3. Re-run attach with --elf …/resnet_debug_server.elf (board must be booted first)")


# ── Console Monitoring ──────────────────────────────────────────────

class ConsoleMonitor:
    """Monitor board console output and filter debug server messages"""

    def __init__(self):
        self.message_handler = None
        self.debug_server_ready = False
        self.aie_debug_ready = False

    def set_message_handler(self, handler):
        """Set callback for processed messages"""
        self.message_handler = handler

    def process_line(self, line):
        """Process a single console line and categorize it"""
        line = line.strip()
        if not line:
            return

        message = {'text': line, 'timestamp': time.time()}

        # Detect debug server messages
        if any(banner in line for banner in [
            "XAie debug:",
            "ResNet Debug Adapter ready",
            "Board IP:",
            "Binary protocol on port"
        ]):
            message['source'] = 'debug_server'

            # Track readiness states
            if "XAie debug: ready" in line:
                self.aie_debug_ready = True
                message['type'] = 'aie_ready'
            elif "ResNet Debug Adapter ready" in line:
                self.debug_server_ready = True
                message['type'] = 'server_ready'
            else:
                message['type'] = 'debug_info'
        else:
            message['source'] = 'general'
            message['type'] = 'output'

        # Send to handler
        if self.message_handler:
            self.message_handler(message)

        return message

    def is_debug_server_ready(self):
        """Check if debug server is fully ready"""
        return self.debug_server_ready and self.aie_debug_ready

def start_console_monitor(timeout=60, verbose=True):
    """
    Start console monitoring via systest-client

    Args:
        timeout: Max time to wait for debug server ready
        verbose: Print console output to stdout

    Returns:
        ConsoleMonitor: Monitor instance for status checking
    """
    try:
        # Start systest-client console connection
        console_session = pexpect.spawn("/opt/systest/common/bin/systest-client")
        console_session.sendline("connect com0")

        # Wait for com0 connection
        index = console_session.expect(["Connection established", "Error", pexpect.TIMEOUT], timeout=10)
        if index != 0:
            raise RuntimeError("Failed to connect to com0")

        # Create monitor
        monitor = ConsoleMonitor()

        def message_handler(msg):
            if verbose:
                if msg['source'] == 'debug_server':
                    print(f"✓ [A72#1] {msg['text']}")
                else:
                    print(f"[COM0] {msg['text']}")

        monitor.set_message_handler(message_handler)

        # Start monitoring thread
        def monitor_thread():
            while True:
                try:
                    line = console_session.readline()
                    if line:
                        monitor.process_line(line.decode().strip())
                        if monitor.is_debug_server_ready():
                            print("[COM0] Debug server startup complete")
                            break
                except pexpect.TIMEOUT:
                    continue
                except Exception as e:
                    print(f"Console monitoring error: {e}")
                    break

        thread = threading.Thread(target=monitor_thread, daemon=True)
        thread.start()

        return monitor

    except Exception as e:
        raise RuntimeError(f"Failed to start console monitor: {e}")


# ── CLI Argument Parsing ────────────────────────────────────────────

def parse_args(args=None):
    """Parse command line arguments for ELF attach on a booted board."""
    parser = argparse.ArgumentParser(
        description="""AIE Debug Attach — load debug-server ELF on a Cortex-A72 (attach-only), or
reproduce-only BOOT + customer (no debug ELF in the same run).

Attach-only: board already booted. With ``--apu-core`` omitted, the orchestrator scans ``targets``
for an A72 that is not Running / No Power and uses that core's ``tar`` id (e.g. 7). Pass ``--apu-core``
to force core 0 or 1. If every APU is Running/No Power, attach fails unless you set
``AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1`` or ``--no-idle-debug-apu`` / ``--apu-core``.

Reproduce: ``--boot-bin`` + ``--customer-elf`` ends after BOOT + customer; run attach-only again
for TCP :5555.

Examples:
  # Reproduce: BOOT (console 1) + customer on A72 #0 (console 2 if AIEDBG_COM0_HOST set)
  %(prog)s --boot-bin release/example_boot.bin --customer-elf release/example_customer.elf \\
      --board vek280-4

  # Attach debug server only (idle APU from targets; console 1 XSDB)
  %(prog)s --elf release/resnet_debug_server_dual_apu.elf \\
      --board vek280-4

  # Check if debug server is already running (farm host resolved from --board)
  %(prog)s --check-only --board vek280-4 --board-ip 10.10.70.10
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )

    # Board and connection settings
    board_group = parser.add_argument_group('Board Connection')
    board_group.add_argument('--board', default=os.environ.get("BOARDNAME", ""),
                            help='Board name (e.g. vek280-4). Auto-discovers if omitted.')
    board_group.add_argument('--board-type', default="vek280",
                            help='Board type for cluster-ping (default: %(default)s)')
    board_group.add_argument('--device-rev', default="",
                            help='Device revision filter for cluster-ping')
    board_group.add_argument(
        '--farm-host', '--palip',
        dest='farm_host',
        metavar='HOST',
        default=os.environ.get("FARM_HOST", os.environ.get("PALIP", "")),
        help='Farm host for SSH ping/TCP checks (default: env FARM_HOST/PALIP or resolved from --board via cluster-ping)',
    )
    board_group.add_argument('--username', default=os.environ.get("USER", ""),
                            help='SSH username (default: $USER)')
    board_group.add_argument('--board-ip', default=DEFAULT_BOARD_IP,
                            help='Board IP address (default: %(default)s)')

    # APU core selection
    apu_group = parser.add_argument_group('APU Core Selection')
    apu_group.add_argument('--apu-mode', choices=['primary', 'free', 'explicit'],
                          default=os.environ.get("APU_DEPLOY_MODE", "primary"),
                          help='Reserved for future APU selection policy. Use --apu-core for explicit core.')
    apu_group.add_argument(
        '--apu-core',
        type=int,
        choices=[0, 1],
        default=None,
        help='Force debug-server ELF onto Cortex-A72 #0 or #1. If omitted, the orchestrator scans '
             '`targets` for an A72 not in Running/No Power (prefers higher core #). '
             'Use 0 with single-core server ELF; use 1 (or omit) with dual-apu ELF when #1 is idle.',
    )
    apu_group.add_argument(
        '--no-idle-debug-apu',
        action='store_true',
        help='When --apu-core is omitted, do not scan for an idle A72; use default core #1 only '
             '(legacy). Overrides AIEDBG_DEBUG_SERVER_PREFER_IDLE=1.',
    )
    apu_group.add_argument('--apu-tar', type=int, default=None,
                          help='xsdb tar index for explicit APU selection (legacy)')

    # Deployment options
    deploy_group = parser.add_argument_group('Deployment Options')
    deploy_group.add_argument('--boot-bin',
                             help='Platform PDI / BOOT.BIN to program the device (``tar`` from '
                                  'AIEDBG_XSDB_PROGRAM_TAR, default 11, then device program). '
                                  'Power-cycle + BOOT + customer only — no debug-server ELF in this run. '
                                  'Requires --customer-elf.')
    deploy_group.add_argument('--customer-elf',
                             help='Customer ELF on A72 #0 (``tar`` from AIEDBG_XSDB_CUSTOMER_TAR, default 6: '
                                  'rst -proc, dow -force, con). With --boot-bin, optional second-console XSDB '
                                  'loads only this app — then run attach-only for the debug server.')
    deploy_group.add_argument('--elf',
                             help='Debug server ELF (attach-only). With --boot-bin + --customer-elf, '
                                  '--elf is ignored. Idle APU from targets unless --apu-core / '
                                  '--no-idle-debug-apu. Build: example/resnet_debug_adapter ./build.sh 2')
    deploy_group.add_argument(
        '--com0-farm-host',
        default=None,
        metavar='HOST',
        help='Console 2 farm host: SSH → systest-client → xsdb. With --boot-bin: customer `dow` only. '
             'Attach-only (no --boot-bin): debug-server `dow` on this XSDB (lab two-console). '
             'If omitted, cluster-ping for --board supplies the default host. '
             'Override: AIEDBG_SECOND_CLIENT_HOST or AIEDBG_COM0_HOST; disable: '
             'AIEDBG_COM0_NO_CLUSTER_DEFAULT=1 (attach uses console 1 XSDB only).',
    )
    deploy_group.add_argument(
        '--com0-seconds',
        type=float,
        default=20.0,
        metavar='SEC',
        help='When console 2 is used: seconds to wait after customer `con` there (settle). Default %(default)s.',
    )
    deploy_group.add_argument(
        '--com0-user',
        default=None,
        metavar='USER',
        help='SSH user for --com0-farm-host (default: $USER).',
    )

    # Monitoring and validation
    monitor_group = parser.add_argument_group('Monitoring and Validation')
    monitor_group.add_argument('--check-only', action='store_true',
                              help='SSH to farm and probe TCP :5555; on success prints '
                                   '"Debug channel ready." and exits (no deploy)')
    monitor_group.add_argument(
        '--com0-live',
        action='store_true',
        help='With --boot-bin + second-client host: stream console 2 XSDB over SSH to stdout; else (attach-only) '
             'start local systest-client COM0 filtered monitor before debug-server dow.',
    )
    monitor_group.add_argument('--require-a72-1', action='store_true',
                              help='Require A72 #1 core availability (use with --check-only)')

    # Advanced options
    advanced_group = parser.add_argument_group('Advanced Options')
    advanced_group.add_argument('--keep-alive', action='store_true',
                               help='After attach, wait for Enter before exiting systest (holds PTY; '
                                    'delays farm Power:OFF so A72 #0 often stays up for TCP checks)')
    advanced_group.add_argument(
        '--xsdb-predow',
        action='append',
        default=None,
        metavar='CMD',
        help='Run XSDB command after tar and before dow -force (repeatable). '
             'Example: --xsdb-predow "configparams force-mem-accesses 1"',
    )
    advanced_group.add_argument('--timeout', type=int, default=SYSTEST_TIMEOUT,
                               help='Systest timeout in seconds (default: %(default)s)')
    advanced_group.add_argument('--verbose', '-v', action='store_true',
                               help='Verbose output')

    parsed = parser.parse_args(args)
    if parsed.xsdb_predow is None:
        parsed.xsdb_predow = []

    # Handle legacy --apu-tar compatibility (explicit XSDB target; mode hint only)
    if parsed.apu_tar is not None and parsed.apu_mode != "explicit":
        parsed.apu_mode = "explicit"

    return parsed

def validate_cli_args(args):
    """Validate CLI argument combinations with helpful error messages"""

    if not args.check_only and not args.elf and not (args.boot_bin and args.customer_elf):
        raise ValueError(
            "Must specify --elf for attach-only (debug server), or use --boot-bin and --customer-elf "
            "together for reproduce-only (BOOT + customer; no debug ELF in that run).\n"
            "Use --check-only to probe TCP without attaching."
        )

    if args.boot_bin and not args.customer_elf:
        raise ValueError("--boot-bin requires --customer-elf (the app to load on A72 #0).")
    if args.customer_elf and not args.boot_bin:
        raise ValueError("--customer-elf requires --boot-bin (the PDI to program the device).")

    return True

# ── Main Deployment Orchestration ──────────────────────────────────────

def deploy_debug_server(config):
    """
    Load the debug-server ELF on the chosen Cortex-A72. On A72 #0 the prior image is replaced;
    on another core the customer on #0 is left running when using a dual-apu server ELF.

    Args:
        config: Dict with elf_path, board_ip, initial_targets, xsdb_session

    Returns:
        Dict with success, deployment_method, target_core, verification, error.
    """

    result = {
        'success': False,
        'deployment_method': None,
        'target_core': None,
        'verification': {},
        'customer_preserved': False,
        'error': None
    }

    try:
        print("[Orchestrator] Resolving deploy target...")
        initial_state = {'timestamp': time.time()}

        try:
            deploy_core, deploy_tid, deploy_msg = resolve_elf_deploy_target(
                config['initial_targets'],
                config.get('apu_mode', 'primary'),
                config.get('apu_core'),
                prefer_idle_debug_apu=bool(config.get('prefer_idle_debug_apu', True)),
                fallback_when_no_idle=bool(config.get("fallback_when_no_idle", False)),
            )
            print(deploy_msg)
        except PrerequisiteError as e:
            result['error'] = f"Deploy target: {e}"
            print(f"[Orchestrator] {result['error']}")
            return result

        cores = parse_targets_output(config['initial_targets'])
        if deploy_core in cores:
            initial_state['core_0_state'] = cores[deploy_core]['state']
            initial_state['core_0_target_id'] = cores[deploy_core]['target_id']

        if config.get('elf_path'):
            if deploy_core == 0:
                print(
                    f"[Orchestrator] Replacing customer app on A72 #0 (tar {deploy_tid})..."
                )
                print(
                    "[Orchestrator] AIE tile state usually persists through this replacement."
                )
            else:
                print(
                    f"[Orchestrator] Loading debug server on A72 #{deploy_core} (tar {deploy_tid}); "
                    "customer on A72 #0 unchanged."
                )

            try:
                deploy_success = deploy_elf_to_core(
                    config['xsdb_session'],
                    deploy_tid,
                    config['elf_path'],
                    timeout=30,
                    predow_commands=config.get('xsdb_predow') or [],
                )

                if deploy_success:
                    print(f"[Orchestrator] ELF deployment successful")
                    result['deployment_method'] = (
                        'elf_replace' if deploy_core == 0 else 'elf_dual_apu'
                    )
                    result['target_core'] = deploy_core
                    result['customer_preserved'] = deploy_core != 0

                    print(f"[Orchestrator] Running verification pipeline...")

                    # Initial delay for debug server boot; TCP retries handle PHY autoneg
                    time.sleep(10)

                    # Get updated targets for verification
                    updated_targets = config.get('updated_targets', config['initial_targets'])

                    verification = run_full_verification(
                        config['board_ip'],
                        initial_state,
                        updated_targets,
                        farm_host=(config.get('farm_host') or None),
                        username=(config.get('username') or None),
                    )

                    result['verification'] = verification

                    if verification['success']:
                        result['success'] = True
                        print(f"[Orchestrator] Debug server deployed and verified successfully")
                        return result
                    else:
                        layer = verification['failure_layer']
                        print(f"[Orchestrator] ELF loaded but verification failed at layer: {layer}")
                        result['error'] = f"Verification failed after ELF attach: {layer}"
                        return result

                else:
                    result['error'] = "ELF dow -force did not complete successfully"
                    print(f"[Orchestrator] {result['error']}")
                    return result

            except Exception as e:
                result['error'] = f"ELF deployment error: {e}"
                print(f"[Orchestrator] {result['error']}")
                return result

        result['error'] = "No elf_path in deployment config"
        print(f"[Orchestrator] {result['error']}")
        return result

    except Exception as e:
        result['error'] = f"Orchestration error: {e}"
        print(f"[Orchestrator] {result['error']}")
        return result


def create_deployment_config(args, targets_output, xsdb_session=None, elf_xsdb_path=None):
    """
    Create deployment configuration from CLI arguments and board state

    Args:
        args: Parsed CLI arguments
        targets_output: XSDB targets output
        xsdb_session: Active XSDB session (optional)
        elf_xsdb_path: Path for ``dow`` on the systest host (NFS ``~/file.elf`` if copied from repo)

    Returns:
        Dict with deployment configuration for deploy_dual_apu_debug_system()
    """

    config = {
        'board_ip': args.board_ip,
        'initial_targets': targets_output,
        'xsdb_session': xsdb_session,
        'farm_host': args.farm_host or None,
        'username': args.username or None,
    }

    if args.elf:
        # Prefer home copy so muscaria17 (etc.) sees the same path as the client machine.
        config['elf_path'] = elf_xsdb_path or os.path.abspath(os.path.expanduser(args.elf))

    config['xsdb_predow'] = list(getattr(args, 'xsdb_predow', None) or [])
    config['apu_mode'] = getattr(args, 'apu_mode', 'explicit')
    config['apu_core'] = getattr(args, 'apu_core', None)
    if getattr(args, "no_idle_debug_apu", False):
        config['prefer_idle_debug_apu'] = False
    else:
        raw = (os.environ.get("AIEDBG_DEBUG_SERVER_PREFER_IDLE", "1") or "1").strip().lower()
        config['prefer_idle_debug_apu'] = raw not in ("0", "false", "no", "off")
    raw_fb = (os.environ.get("AIEDBG_DEBUG_SERVER_FALLBACK_IDLE", "0") or "0").strip().lower()
    config["fallback_when_no_idle"] = raw_fb in ("1", "true", "yes", "on")

    return config


def print_deployment_summary(result):
    """
    Print deployment result summary with user-friendly formatting

    Args:
        result: Deployment result dict from deploy_dual_apu_debug_system()
    """

    print(f"\n{'=' * 60}")
    if result['success']:
        tc = result.get('target_core')
        preserved = result.get('customer_preserved')
        if tc is not None:
            if preserved:
                print(
                    f"Deployment finished: debug server on A72 #{tc}; "
                    "customer on A72 #0 unchanged."
                )
            else:
                print(
                    f"Deployment finished: debug server on A72 #{tc} "
                    "(this core's prior image was replaced)."
                )
        else:
            print("Deployment finished: debug server load and verification succeeded.")
    else:
        print("Deployment did not complete successfully.")
        print(f"  Error: {result.get('error', 'Unknown error')}")
        if result.get('verification', {}).get('failure_layer'):
            print(f"  Failed at: {result['verification']['failure_layer']} verification layer")
    print(f"{'=' * 60}")


def get_recommended_next_steps(result, board_ip):
    """
    Generate recommended next steps based on deployment results

    Args:
        result: Deployment result dict
        board_ip: Target board IP address

    Returns:
        List of strings with recommended actions
    """

    steps = []

    if result['success']:
        steps.extend([
            f"Debug server is ready for use",
            f"Test connection: python3 ~/resnet_binary_client.py {board_ip} --info",
            f"Read AIE register: python3 ~/resnet_binary_client.py {board_ip} --read 0x20000332004"
        ])
    else:
        failure_layer = result.get('verification', {}).get('failure_layer')

        if failure_layer == 'network_reachability':
            steps.extend([
                f"Check board network connectivity",
                f"Verify board IP address: {board_ip}",
                f"Test with: ping {board_ip}"
            ])
        elif failure_layer == 'tcp_service':
            steps.extend([
                f"Debug server may not have started",
                f"Check console output for debug server startup messages",
                f"Verify debug server binary includes networking stack"
            ])
        elif failure_layer == 'protocol_handshake':
            steps.extend([
                f"TCP service present but protocol mismatch",
                f"Verify debug server binary version",
                f"Check for binary protocol compatibility"
            ])
        elif failure_layer == 'customer_preservation':
            steps.extend([
                f"Customer application may have been disrupted",
                f"Verify A72 #0 core state",
                f"Consider restarting customer application"
            ])
        else:
            steps.extend([
                f"Review deployment prerequisites",
                f"Check board power and JTAG connectivity",
                f"Verify file paths and permissions"
            ])

    return steps


# ── Main ─────────────────────────────────────────────────────────────

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.normpath(os.path.join(script_dir, ".."))

    # Parse and validate CLI arguments
    args = parse_args()
    try:
        validate_cli_args(args)
    except ValueError as e:
        print(f"Error: {e}")
        sys.exit(2)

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
            print("Error: need --board (cluster-ping farm resolution) or --farm-host to probe the server.")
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
            print(f"  Attach with: python3 {os.path.basename(__file__)} "
                  f"--elf path/to/resnet_debug_server.elf "
                  f"--board BOARDNAME")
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

    # So create_deployment_config / TCP verification see the resolved host (not only local var).
    if farm_host:
        args.farm_host = farm_host

    # ── Validate ELF + copy to ~/ (attach-only; skipped for BOOT+customer reproduce-only) ─
    elf_xsdb_path = None
    if args.elf:
        elf_local = os.path.abspath(os.path.expanduser(args.elf))
        if not os.path.exists(elf_local):
            print(f"Error: ELF file not found: {elf_local}")
            sys.exit(1)
        elf_basename = os.path.basename(elf_local)
        elf_xsdb_path = copy_to_home(elf_local, elf_basename)

    # ── Validate + copy boot-bin and customer-elf if provided ────────
    boot_bin_path = None
    customer_elf_path = None
    if args.boot_bin:
        boot_bin_local = os.path.abspath(os.path.expanduser(args.boot_bin))
        if not os.path.exists(boot_bin_local):
            print(f"Error: BOOT.BIN not found: {boot_bin_local}")
            sys.exit(1)
        boot_bin_path = copy_to_home(boot_bin_local, os.path.basename(boot_bin_local))
    if args.customer_elf:
        cust_elf_local = os.path.abspath(os.path.expanduser(args.customer_elf))
        if not os.path.exists(cust_elf_local):
            print(f"Error: Customer ELF not found: {cust_elf_local}")
            sys.exit(1)
        customer_elf_path = copy_to_home(cust_elf_local, os.path.basename(cust_elf_local))

    # ── Generate TCL script (targets only — no device program) ───────
    tcl_path = os.path.expanduser("~/aie_debug_deploy.tcl")
    targets_file = os.path.expanduser("~/aie_debug_targets.txt")
    write_check_tcl(tcl_path, targets_file)

    # ── Banner ───────────────────────────────────────────────────────
    if boot_bin_path:
        mode_label = "reproduce (BOOT + customer only; run attach-only afterward for debug server)"
    elif args.apu_core == 0:
        mode_label = "attach (replaces customer on A72 #0)"
    elif args.apu_core is None:
        mode_label = "attach (debug server: idle A72 from targets scan; override with --apu-core)"
    else:
        mode_label = f"attach (debug server on A72 #{args.apu_core}; customer on #0 if dual-apu)"
    deployment_info = f"ELF: {args.elf}  (dow path: {elf_xsdb_path})"

    print(f"\n{'=' * 60}")
    print(f"AIE Debug {mode_label}")
    print(f"  Board    : {boardname}")
    if boot_bin_path:
        print(f"  BOOT.BIN : {args.boot_bin}  (dow path: {boot_bin_path})")
        print(f"  Cust ELF : {args.customer_elf}  (dow path: {customer_elf_path})")
    print(f"  Debug ELF: {deployment_info}")
    print(f"  Board IP : {args.board_ip}")
    _core_disp = "auto (idle A72)" if args.apu_core is None else str(args.apu_core)
    print(f"  APU mode : {args.apu_mode} (core {_core_disp})"
          + (f" (tar {args.apu_tar})" if args.apu_tar is not None else ""))
    if farm_host:
        print(f"  Farm host: {farm_host}")
    if args.keep_alive:
        print("  Keep-alive: on (script will wait for Enter before exiting systest)")
    print(f"{'=' * 60}\n")

    # ── Step 1: systest + power ──────────────────────────────────────
    board_prompt = rf'\[{re.escape(boardname)}\]\s*Systest[#>]'
    print("[Step 1] Connecting to systest...")
    child = pexpect.spawn(f"{SYSTEST_BIN} {boardname}",
                          encoding='utf-8', timeout=SYSTEST_TIMEOUT)
    child.logfile_read = sys.stdout
    # Farm init can fail before the Systest# prompt (board reboot, SC bring-up, etc.)
    _systest_fail = r'(Systest server exiting|exception during initialization|ERROR: Systest)'
    try:
        idx = child.expect(
            [board_prompt, _systest_fail, r'<<Job has been requeued', pexpect.EOF],
            timeout=SYSTEST_TIMEOUT,
        )
    except pexpect.TIMEOUT:
        print("\n[ERROR] Timeout waiting for systest prompt (no board session).")
        try:
            child.close()
        except Exception:
            pass
        sys.exit(1)

    if idx == 0:
        pass  # ready
    else:
        print(
            "\n[ERROR] systest exited before the board prompt — farm initialization failed on the server.",
            "\n  Common causes: system-controller bring-up error, board mid-reboot, or transient farm fault.",
            "\n  Retry: wait a few minutes, run cluster-ping, then systest again; if it repeats, escalate with this log.",
            sep="",
        )
        try:
            child.close()
        except Exception:
            pass
        sys.exit(1)

    # ── Step 2: xsdb ────────────────────────────────────────────────
    # Buffer XSDB text (like deploy_customer_lab.py): systest/power stay streamed; XSDB
    # conn→con is one verbatim block so output matches a manual two-console session.
    xsdb_buf: list[str] = []

    print("[Step 2] Opening XSDB...")
    child.logfile_read = None
    child.sendline("xsdb")
    idx = child.expect([r'xsdb%', r'Unrecognized', pexpect.TIMEOUT], timeout=15)
    if idx != 0:
        alt = "/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb"
        child.sendline(alt)
        child.expect(r'xsdb%', timeout=30)
    _append_xsdb_buf(xsdb_buf, "xsdb (initial shell)", child, skip_if_empty=True)
    time.sleep(1)

    second_xsdb_child = None
    attach_xsdb_child = None  # attach-only: optional console-2 SSH XSDB for debug-server dow
    xsdb_buf2: list[str] = []
    com0_parallel_used_live = False  # Step 5a: local UART monitor when not using console-2 XSDB

    # ── Step 2b: boot board + customer app (if --boot-bin provided) ──
    if boot_bin_path:
        child.logfile_read = sys.stdout
        print("\n[Step 2b] Power cycling board...")
        child.sendline("exit")
        child.expect(board_prompt, timeout=30)
        child.sendline("power 0")
        child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
        time.sleep(2)
        child.sendline("power 1")
        child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
        time.sleep(3)
        print("[Step 2b] Board powered on. Re-opening XSDB...")
        child.sendline("xsdb")
        idx = child.expect([r'xsdb%', r'Unrecognized', pexpect.TIMEOUT], timeout=15)
        if idx != 0:
            child.sendline("/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb")
            child.expect(r'xsdb%', timeout=30)
        time.sleep(1)

        pt = int(os.environ.get("AIEDBG_XSDB_PROGRAM_TAR", "11") or 11)
        ct = int(os.environ.get("AIEDBG_XSDB_CUSTOMER_TAR", "6") or 6)

        child.logfile_read = None
        print("[Step 2b] Console 1: conn + device program (BOOT)...", flush=True)
        child.sendline("conn")
        child.expect(r'xsdb%', timeout=30)
        _append_xsdb_buf(xsdb_buf, "xsdb% conn", child, skip_if_empty=True)

        child.sendline(f"tar {pt}")
        child.expect(r'xsdb%', timeout=30)
        _append_xsdb_buf(xsdb_buf, f"xsdb% tar {pt}", child, skip_if_empty=True)

        print(f"[Step 2b] device program {boot_bin_path}")
        child.sendline(f"device program {boot_bin_path}")
        idx = child.expect([r'xsdb%', pexpect.TIMEOUT], timeout=120)
        if idx == 1:
            print("[ERROR] device program timed out after 120s.")
            cleanup_systest_session(child, board_prompt)
            sys.exit(1)
        _append_xsdb_buf(xsdb_buf, "xsdb% device program …", child, skip_if_empty=True)
        time.sleep(3)

        second_host, farm_for_console2 = resolve_console2_farm_host(args, boardname)
        if (
            second_host
            and farm_for_console2
            and second_host == farm_for_console2
            and not (getattr(args, "com0_farm_host", None) or "").strip()
            and not os.environ.get("AIEDBG_SECOND_CLIENT_HOST", "").strip()
            and not os.environ.get("AIEDBG_COM0_HOST", "").strip()
        ):
            print(
                f"[Console 2] cluster-ping ({args.board_type}) -> using farm host {second_host!r} "
                f"for second XSDB (override: --com0-farm-host or AIEDBG_COM0_HOST).",
                flush=True,
            )
        com0_capture_seconds = float(getattr(args, "com0_seconds", 20.0) or 20.0)
        com0_ssh_user = (
            (getattr(args, "com0_user", None) or "").strip()
            or os.environ.get("USER", "")
            or ""
        )
        lab_mod = None
        try:
            lab_mod = _load_deploy_customer_lab_mod(repo_root)
        except OSError as exc:
            print(f"[WARN] Could not load deploy_customer_lab helpers: {exc}", flush=True)

        if second_host and lab_mod is not None:
            print(
                f"[Console 2] ssh → {second_host} → systest-client → xsdb → customer load (tar {ct}) …",
                flush=True,
            )
            second_xsdb_child = lab_mod.spawn_ssh_systest_xsdb(boardname, second_host, com0_ssh_user)
            if second_xsdb_child is None:
                print("[ERROR] Could not open console 2 (SSH / systest-client / xsdb).", flush=True)
                cleanup_systest_session(child, board_prompt)
                sys.exit(1)
            ok_c2, err_c2 = lab_mod.run_second_console_customer_xsdb(
                second_xsdb_child,
                ct,
                customer_elf_path,
                xsdb_buf2,
                mirror_stdout=bool(args.com0_live),
            )
            if not ok_c2:
                lab_mod.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
                second_xsdb_child = None
                print(f"[ERROR] {err_c2}", flush=True)
                cleanup_systest_session(child, board_prompt)
                sys.exit(1)
            com0_parallel_used_live = bool(args.com0_live)
            settle = max(0.5, com0_capture_seconds)
            print(f"[Console 2] post-`con` settle {settle:.1f}s (--com0-seconds) …", flush=True)
            time.sleep(settle)
            print("[Step 2b] Customer app running on A72 #0 (loaded from console 2).", flush=True)
        else:
            if second_host and lab_mod is None:
                print(
                    "[WARN] Second-client host set but helpers failed to load; "
                    "loading customer on console 1 instead.",
                    flush=True,
                )
            print(f"[Step 2b] Loading customer app on A72 #0 (tar {ct}) on console 1...")
            child.sendline(f"tar {ct}")
            child.expect(r'xsdb%', timeout=30)
            _append_xsdb_buf(xsdb_buf, f"xsdb% tar {ct}", child, skip_if_empty=True)
            child.sendline("rst -proc")
            child.expect(r'xsdb%', timeout=30)
            _append_xsdb_buf(xsdb_buf, "xsdb% rst -proc", child, skip_if_empty=True)
            child.sendline(f"dow -force {customer_elf_path}")
            idx = child.expect([r'xsdb%', pexpect.TIMEOUT], timeout=120)
            if idx == 1:
                print("[ERROR] dow -force customer ELF timed out.")
                cleanup_systest_session(child, board_prompt)
                sys.exit(1)
            _append_xsdb_buf(xsdb_buf, "xsdb% dow -force …", child, skip_if_empty=True)
            child.sendline("con")
            child.expect(r'xsdb%', timeout=30)
            _append_xsdb_buf(xsdb_buf, "xsdb% con", child, skip_if_empty=True)
            print("[Step 2b] Customer app running on A72 #0.")
            time.sleep(3)
            if not second_host:
                print(
                    "[Note] Console 2 was not used (no cluster-ping farm row for this board, or "
                    "AIEDBG_COM0_NO_CLUSTER_DEFAULT=1). Customer loaded on console 1 only.",
                    flush=True,
                )

        _flush_xsdb_buf(
            xsdb_buf,
            subtitle="console1: BOOT (conn through device program)"
            if second_xsdb_child is not None
            else "BOOT + customer (console1 only)",
        )
        xsdb_buf.clear()
        if second_xsdb_child is not None and xsdb_buf2:
            _flush_xsdb_buf(xsdb_buf2, subtitle="console2: customer (conn through con)")
            xsdb_buf2.clear()
        # Console 2 is only for customer ELF; close it before further XSDB on console 1.
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
            second_xsdb_child = None
    else:
        _flush_xsdb_buf(
            xsdb_buf,
            subtitle="XSDB (initial shell before TCL targets query)",
        )

    child.logfile_read = sys.stdout

    # ── Step 3: check board state via TCL ─────────────────────────────
    print(f"\n[Step 3] Checking board state via TCL script ({tcl_path})...")
    child.sendline(f"source {tcl_path}")
    idx = child.expect([r'===TARGETS_END===', pexpect.TIMEOUT], timeout=180)
    full_output = child.before or ''

    if idx == 1:
        print(f"\n[ERROR] TCL script timed out after 180s.")
        print(f"XSDB output (last 2000 chars):")
        print(full_output[-2000:])
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
        child.close()
        sys.exit(1)

    print("\n[Step 3] Board status:")
    cores = parse_targets_file(targets_file)
    if not cores:
        print("  (no targets parsed from file)")

    running_apu, running_rpu = print_board_status(cores) if cores else ([], [])
    warn_if_a72_not_usable(cores)

    # Read targets file content for orchestrator
    try:
        with open(targets_file) as f:
            targets_output = f.read()
    except FileNotFoundError:
        targets_output = ""
        print(f"  [WARN] Could not read targets file: {targets_file}")

    # ── Step 4: require a running app before ELF attach ───────────────
    print(f"\n[Step 4] Application presence check (APU or RPU must be Running)...")
    ok_running = verify_running_application(
        cores, running_apu, running_rpu, after_deploy=False)
    if not ok_running:
        if boot_bin_path:
            print("[FAIL] Customer app did not start after device program + dow. Check BOOT.BIN and ELF.")
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
        cleanup_systest_session(child, board_prompt)
        sys.exit(1)

    if boot_bin_path:
        if args.elf:
            print(
                "\n[Note] --elf is ignored when using --boot-bin + --customer-elf "
                "(this run is reproduce-only: BOOT + customer). "
                "Run `aiedbg-deploy --board ...` attach-only to load the debug server on a free APU.",
                flush=True,
            )
        print(
            "\n[Done] BOOT + customer deploy succeeded (no debug-server ELF in this run).\n"
            "  Console 2 (if used) was only for the customer app; it is closed.\n"
            "  Next — attach TCP debug server on an idle APU (same board, already booted):\n"
            "    aiedbg-deploy --board BOARDNAME\n"
            "  (uses default debug ELF from the clone/release; add --elf PATH if needed.)",
            flush=True,
        )
        finish_systest_session(child, board_prompt, args.keep_alive)
        sys.exit(0)

    # ── Step 5: ELF attach + verification (attach-only: console 2 XSDB when host resolves) ─
    if args.apu_core is None:
        print(
            "\n[Step 5] Loading debug server (orchestrator picks idle A72 from `targets`; "
            "override with --apu-core 0|1)..."
        )
    elif args.apu_core == 0:
        print(
            "\n[Step 5] Loading debug server on A72 #0 "
            "(replaces the image already running on that core)..."
        )
    else:
        print(
            f"\n[Step 5] Loading debug server on A72 #{args.apu_core}; "
            "customer on A72 #0 unchanged..."
        )

    com0_ssh_user = (
        (getattr(args, "com0_user", None) or "").strip()
        or os.environ.get("USER", "")
        or ""
    )
    if not boot_bin_path:
        host_c2, _fc2 = resolve_console2_farm_host(args, boardname)
        if host_c2:
            lab_attach = None
            try:
                lab_attach = _load_deploy_customer_lab_mod(repo_root)
            except OSError as exc:
                print(f"[WARN] Could not load deploy_customer_lab helpers: {exc}", flush=True)
            if lab_attach is not None:
                print(
                    f"[Step 5] Console 2: ssh → {host_c2} → systest-client → xsdb "
                    "(debug-server `tar` / `rst` / `dow` / `con`)…",
                    flush=True,
                )
                attach_xsdb_child = lab_attach.spawn_ssh_systest_xsdb(
                    boardname, host_c2, com0_ssh_user
                )
                if attach_xsdb_child is None:
                    print(
                        "[WARN] Console 2 XSDB did not open; using console 1 for debug-server dow.",
                        flush=True,
                    )
                elif args.com0_live:
                    attach_xsdb_child.logfile_read = sys.stdout
        else:
            print(
                "[Step 5] No console-2 farm host (set AIEDBG_COM0_HOST / AIEDBG_SECOND_CLIENT_HOST, "
                "`--com0-farm-host`, or rely on cluster-ping). Using console 1 XSDB for debug-server dow.",
                flush=True,
            )

    if args.com0_live and not boot_bin_path and attach_xsdb_child is None:
        try:
            print("\n[Step 5a] Live serial (com0) monitor — filtered debug banners...")
            start_console_monitor()
        except Exception as e:
            print(f"[WARN] Could not start com0 monitor (run from a host with systest-client?): {e}")

    xsdb_engine = attach_xsdb_child if attach_xsdb_child is not None else child
    config = create_deployment_config(args, targets_output, xsdb_engine, elf_xsdb_path=elf_xsdb_path)
    result = deploy_debug_server(config)

    if result.get("success"):
        refresh_tcl_path = os.path.expanduser("~/aie_debug_targets_refresh.tcl")
        refresh_tcl_ok = False
        try:
            write_targets_refresh_tcl(refresh_tcl_path, targets_file)
            refresh_tcl_ok = True
        except OSError as exc:
            print(
                f"\n[Step 5b] [WARN] Could not write refresh TCL ({exc}); "
                "skipping post-attach XSDB targets view.",
                flush=True,
            )
        if refresh_tcl_ok and xsdb_engine.isalive():
            print(
                "\n[Step 5b] XSDB targets after debug-server attach "
                "(same listing style as Step 3; use this to confirm Cortex-A72 #0 / #1)...",
                flush=True,
            )
            xsdb_engine.logfile_read = sys.stdout
            xsdb_engine.sendline(f"source {refresh_tcl_path}")
            idx = xsdb_engine.expect([r"===TARGETS_END===", pexpect.TIMEOUT], timeout=120)
            if idx != 0:
                print(
                    "  [WARN] targets refresh timed out — check `targets` manually at xsdb%.",
                    flush=True,
                )
            else:
                cores_post = parse_targets_file(targets_file)
                print("\n[Step 5b] Board status:")
                if cores_post:
                    print_board_status(cores_post)
                    if result.get("customer_preserved") and result.get("target_core") not in (None, 0):
                        a72s = _a72_states_from_cores(cores_post)
                        s0, s1 = a72s.get(0), a72s.get(1)
                        if s0 == "Running" and s1 == "Running":
                            print(
                                "  [PASS] Cortex-A72 #0 and #1 both Running in XSDB "
                                "(dual-apu attach expectation).",
                                flush=True,
                            )
                        else:
                            print(
                                f"  [WARN] XSDB A72 states after attach: #0={s0!r}, #1={s1!r} "
                                "(ideal: both Running). TCP checks already passed; if #1 is not Running yet, "
                                "wait briefly and run `targets` again in this xsdb session.",
                                flush=True,
                            )
                else:
                    print("  (no targets parsed from file)", flush=True)
        elif refresh_tcl_ok:
            print("\n[Step 5b] [WARN] XSDB session closed; skipping post-attach targets view.", flush=True)

    print_deployment_summary(result)

    if not result['success']:
        steps = get_recommended_next_steps(result, args.board_ip)
        if steps:
            print(f"\nTroubleshooting:")
            for step in steps:
                print(f"  • {step}")

    if attach_xsdb_child is not None:
        try:
            lm = _load_deploy_customer_lab_mod(repo_root)
            lm.cleanup_ssh_xsdb_session(attach_xsdb_child, boardname)
        except Exception:
            pass

    finish_systest_session(child, board_prompt, args.keep_alive)
    exit_code = 0 if result['success'] else 1
    print(f"\n[Done] Debug ELF attach {'succeeded' if result['success'] else 'failed'}")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
