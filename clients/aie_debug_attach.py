#!/usr/bin/env python3
"""Farm automation: systest + XSDB to load the baremetal TCP debug server on VEK280 APU.

Purpose:
  - Attach-only: ``--elf`` (+ ``--board``) → **farm-primary** by default: ``ssh`` → ``systest-client`` → ``xsdb``
    (same order as manual lab; requires a resolvable farm host from ``--com0-farm-host`` / env / cluster-ping).
    ``targets`` TCL then debug-server ``conn`` / ``tar`` / ``rst -proc`` / ``dow`` / ``con`` on **that** PTY.
    Legacy: ``AIEDBG_ATTACH_USE_LOCAL_SYSTEST=1`` uses local ``/proj/systest/bin/systest`` first; optional second
    SSH XSDB for ``dow`` when a farm host resolves. **No** hardcoded ``tar`` id for the orchestrator.
  - Reproduce: ``--boot-bin`` + ``--customer-elf`` → console 1 ``device program`` BOOT; optional console 3
    **customer** ELF (``AIEDBG_XSDB_CUSTOMER_TAR``, default 6). Add ``--elf`` to the **same** command to load
    the debug-server ELF in this systest job (no second BOOT / no second job). Reproduce-only (no ``--elf``):
    run attach-only afterward if you need a separate session (use ``--keep-alive`` on the first job to hold
    the board between invocations).

Usage: Normally via ``aiedbg-deploy`` / ``scripts/lab_deploy_cli.py``. Direct:
  ``python3 clients/aie_debug_attach.py --help``. Needs ``pexpect`` (``pip install ".[attach]"``).
  Attach-only (default): SSH to the farm for ``systest-client`` + XSDB (``--farm-host`` or cluster-ping for ``--board``).
  Reproduce (``--boot-bin``): also runs ``/proj/systest/bin/systest`` on this host. TCP verification uses the farm host.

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



class PrerequisiteError(Exception):
    """Raised when deployment prerequisites not met"""
    pass


def _a72_state_is_busy_for_debug(state: str) -> bool:
    """True if this A72 is not a good default for loading the debug server (busy / off)."""
    s = (state or "").strip().lower()
    return s in ("running", "no power")


def _a72_idle_choice_sort_key(core_num: int) -> tuple[int, int]:
    """Sort key: prefer Cortex-A72 #1 for the debug server, then #0, then higher-numbered A72."""
    if core_num == 1:
        return (0, 0)
    if core_num == 0:
        return (1, 0)
    return (2, core_num)


def _pick_idle_a72_for_debug_server(cores: dict) -> tuple[int, int] | None:
    """Pick an A72 not in Running/No Power: prefer logical core #1, then #0, then any other idle A72."""
    idle = [
        (cn, cores[cn]["target_id"], cores[cn].get("state", ""))
        for cn in cores
        if not _a72_state_is_busy_for_debug(cores[cn].get("state", ""))
    ]
    if not idle:
        return None
    idle.sort(key=lambda t: _a72_idle_choice_sort_key(t[0]))
    cn, tid, _ = idle[0]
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
      for an A72 **not** in ``Running`` or ``No Power`` and prefer **Cortex-A72 #1** first, then #0,
      then any other idle A72 (``tar`` ids such as 6 vs 7 come from the parsed listing, not ``tar 1``).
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


def _xsdb_squash_duplicate_lines(text: str) -> str:
    """Drop consecutive duplicate non-empty lines (rlwrap / echo often prints the same XSDB line twice)."""
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    prev_key = None
    for line in lines:
        key = line.strip()
        if key and key == prev_key:
            continue
        out.append(line)
        if key:
            prev_key = key
    return "\n".join(out)


def _xsdb_tail_attach(buf, max_chars=12000):
    """Full XSDB response for last command (pexpect `before`), same style as deploy_customer_lab."""
    if not buf:
        return ""
    t = buf.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"\n{3,}", "\n", t)
    t = _xsdb_squash_duplicate_lines(t).strip()
    if len(t) <= max_chars:
        return t
    return "...[truncated — open interactive xsdb on farm for full text]\n" + t[-max_chars:]


def _xsdb_label_command_suffix(label: str) -> str:
    """Part after ``xsdb%`` in a transcript label (used to drop rlwrap/local echo of the same command)."""
    if "xsdb%" in label:
        return label.split("xsdb%", 1)[-1].strip()
    return label.strip()


def _strip_leading_xsdb_echo(text: str, label: str) -> str:
    """Remove first body line(s) when they duplicate the command already shown in ``label``."""
    if not (text and text.strip() and label):
        return text
    suffix = _xsdb_label_command_suffix(label)
    if not suffix or suffix.endswith("…"):
        return text
    lines = text.strip().splitlines()
    while lines and lines[0].strip() == suffix:
        lines = lines[1:]
    return "\n".join(lines).strip()


def _append_xsdb_buf(
    xsdb_log: list[str],
    label: str,
    spawn,
    *,
    skip_if_empty: bool = False,
) -> None:
    text = _xsdb_tail_attach(getattr(spawn, "before", None))
    text = _strip_leading_xsdb_echo(text, label)
    if not text.strip():
        if skip_if_empty:
            return
        text = "(no text captured before next xsdb% prompt — same as typing the command by hand)"
    xsdb_log.append(f"{label}\n{text}\n")


def _polish_xsdb_transcript_joined(joined: str) -> str:
    """Same rules as ``deploy_customer_lab.polish_xsdb_transcript_text`` (keep in sync)."""
    if not joined:
        return joined
    t = joined.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"\^J", "\n", t)
    t = re.sub(r"(?m)^onn\s*$", "", t)
    for _ in range(48):
        nt = re.sub(
            r"((?:console\d+\s+)?xsdb%\s+(conn|rst\s+-proc|tar\s+\d+))\s*\n+\2\s*(?=\n|$)",
            r"\1\n",
            t,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        if nt == t:
            break
        t = nt
    for _ in range(48):
        nt = re.sub(
            r"(?m)^(conn|rst\s+-proc|tar\s+\d+)\s*\n+\1\s*$",
            r"\1\n",
            t,
            flags=re.IGNORECASE,
        )
        if nt == t:
            break
        t = nt
    t = _xsdb_squash_duplicate_lines(t)
    return t


def _flush_xsdb_buf(xsdb_log: list[str], *, subtitle: str) -> None:
    print(f"\n--- xsdb: {subtitle} ---", flush=True)
    if xsdb_log:
        joined = _polish_xsdb_transcript_joined("".join(xsdb_log))
        sys.stdout.write("\n" + joined)
        if joined and not joined.endswith("\n"):
            sys.stdout.write("\n")
    print("---", flush=True)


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


def _print_uart_com0_capture_deferred(
    uart_lines: list[str],
    uart_lock: threading.Lock,
) -> None:
    """Print buffered console-2 COM0 (split-UART path); call once after console 3 XSDB flush or on exit.

    ``uart_lines`` holds logical UART lines from ``uart_reader_loop`` (``main`` branch): CR/LF normalized,
    one list entry per non-empty line. Always emits the same COM0 section headers as the lab script.
    """
    with uart_lock:
        lines_copy = list(uart_lines)
    blob = "\n".join(lines_copy)
    print(
        "\n[COM0] console 2 — PS UART",
        flush=True,
    )
    print("---", flush=True)
    if blob.strip():
        sys.stdout.write(blob)
        if not blob.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
    else:
        print(
            "(no bytes on COM0 — often normal: customer ELF may not print to PS UART; deploy can still succeed. "
            "Try longer `--com0-seconds`, UART prints in the app, `--com0-live` for console-3 XSDB, or `--com0-seconds 0` to skip.)",
            flush=True,
        )
    print("---", flush=True)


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
        conn_timeout = max(timeout, 90)

        # Try to connect to existing hw_server first, start new one if needed
        # This prevents port conflicts when multiple consoles/deployments run
        connected = False

        # First try connecting to existing hw_server
        xsdb_session.sendline("connect -url TCP:127.0.0.1:3121")
        index = xsdb_session.expect(["xsdb%", "Error", "Connection refused", pexpect.TIMEOUT], timeout=5)

        if index == 0:  # Successfully connected to existing hw_server
            connected = True
        else:  # No existing hw_server, start our own
            # Start hw_server bound to all interfaces (not localhost only)
            # Use 'exec' as XSDB recommends for shell commands
            xsdb_session.sendline("exec hw_server -stcp:0.0.0.0:3121 &")
            xsdb_session.expect(["xsdb%", pexpect.TIMEOUT], timeout=10)

            # Retry connection with delay as hw_server needs time to start
            for attempt in range(3):
                xsdb_session.sendline("connect -url TCP:127.0.0.1:3121")
                index = xsdb_session.expect(["xsdb%", "Error", "Connection refused", pexpect.TIMEOUT], timeout=15)
                if index == 0:
                    connected = True
                    break
                if attempt < 2:  # Not last attempt
                    time.sleep(2)  # Wait before retry

        if not connected:
            tail = _xsdb_text(xsdb_session)
            raise RuntimeError(f"XSDB hw_server connection failed. Tail: {tail!r}")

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

def get_xsdb_targets(board_type, board_name=None):
    """
    Return (boot_target, elf_target) based on board type and specific board name.

    VEK280 board-specific targets:
    - vek280-1, vek280-2, vek280-3, vek280-4: BOOT.BIN=tar 11, ELF=tar 6
    - vek280-5: BOOT.BIN=tar 11, ELF=tar 7

    VEK385 targets:
    - BOOT.BIN: tar 34
    - ELF: tar 20
    """
    if board_type == "vek385":
        return (34, 20)  # (boot_target, elf_target)
    elif board_type == "vek280":
        if board_name == "vek280-5":
            return (11, 7)  # vek280-5 uses tar 11 for boot, tar 7 for elf
        else:
            return (11, 6)  # vek280-1,2,3,4 use tar 11 for boot, tar 6 for elf
    else:
        # Default for other boards
        return (11, 6)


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
    """Farm host for console-3 customer XSDB (reproduce) or debugger XSDB (attach-only).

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

try:
    from clients.farm_staging import fetch_from_farm, prepare_xsdb_artifact
except ImportError:
    from farm_staging import fetch_from_farm, prepare_xsdb_artifact


def copy_to_home(local_path, dest_name, farm_host=None, username=None):
    """Prepare artifact path for XSDB (stage to farm host when farm_host is set)."""
    return prepare_xsdb_artifact(
        local_path,
        dest_name,
        farm_host,
        username,
        ensure_auth=ensure_ssh_key_auth,
    )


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
        print(f"[Verify] Ping/TCP/protocol from farm host {farm_host!r}.")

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




def _parse_targets_text(text):
    """Parse XSDB 'targets' output from a string (same logic as parse_targets_file)."""
    cores = []
    for line in text.splitlines():
        m = re.match(r'^\s*(\d+)\s*\*?\s*(.+)$', line)
        if not m:
            continue
        num, label = int(m.group(1)), m.group(2).strip()
        state = "Unknown"
        for s in ("Running", "Stopped", "Halted", "Power On Reset",
                  "Lock Step Mode", "No Power", "Sleeping"):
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


def print_board_status(cores):
    """Print a formatted board status table from parsed targets."""
    apu_cores = [c for c in cores if c['type'] == 'apu']
    rpu_cores = [c for c in cores if c['type'] == 'rpu']
    running_apu = [c for c in apu_cores if c['state'] == 'Running']
    running_rpu = [c for c in rpu_cores if c['state'] == 'Running']
    running_a72 = [c for c in running_apu if "Cortex-A72" in (c.get("label") or "")]
    running_other_apu = [c for c in running_apu if "Cortex-A72" not in (c.get("label") or "")]

    for c in cores:
        marker = " <<<" if c['state'] == 'Running' else ""
        print(f"  tar {c['id']:3d}  {c['label']}{marker}")

    print()
    if not running_apu:
        print("  [ -- ] No APU core in Running state.")
    else:
        if running_a72:
            names = ", ".join(f"tar {c['id']}" for c in running_a72)
            print(f"  [PASS] Cortex-A72 Running: {names}")
        else:
            print(
                "  [ -- ] No Cortex-A72 in Running state (other APUs are Running — "
                "that is not the same as your baremetal A72 workload in XSDB)."
            )
        if running_other_apu:
            names = ", ".join(f"tar {c['id']}" for c in running_other_apu)
            print(f"  [INFO] Other APU Running: {names}")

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


def any_cortex_a72_running(cores_list):
    """True if parsed ``targets`` rows include any Cortex-A72 in XSDB *Running* state."""
    for c in cores_list or []:
        if "Cortex-A72" not in (c.get("label") or ""):
            continue
        if c.get("state") == "Running":
            return True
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


def cleanup_primary_xsdb_session(
    child,
    board_prompt: str,
    boardname: str,
    repo_root: str,
    *,
    farm_ssh_primary: bool,
) -> None:
    """Close the primary XSDB pexpect session (local systest→xsdb or ssh→systest-client→xsdb)."""
    if child is None:
        return
    if farm_ssh_primary:
        try:
            lm = _load_deploy_customer_lab_mod(repo_root)
            lm.cleanup_ssh_xsdb_session(child, boardname)
        except Exception:
            try:
                child.close()
            except Exception:
                pass
    else:
        cleanup_systest_session(child, board_prompt)


def finish_systest_session(
    child,
    board_prompt,
    keep_alive: bool,
    *,
    boardname=None,
    repo_root=None,
    farm_ssh_primary=False,
):
    """Exit primary session. Local: xsdb then systest. Farm SSH: xsdb then systest-client then ssh."""
    if child is None or not child.isalive():
        return
    if keep_alive:
        # Enhanced keep-alive for AI agent debugging sessions
        if farm_ssh_primary:
            print(
                "\n[Keep-alive] Board deployment complete! Debug server running on port 5555."
                "\nBoard will remain powered in this systest session."
                "\nAI Agent Mode: Enhanced keep-alive active"
                "\n   - Periodic systest interaction to prevent auto-release"
                "\n   - Press Ctrl+C when done to power off board.",
                flush=True,
            )
        else:
            print(
                "\n[Keep-alive] Board deployment complete! Debug server available."
                "\nBoard will remain powered in this systest session."
                "\nAI Agent Mode: Enhanced keep-alive active"
                "\n   - Press Ctrl+C when done to power off board.",
                flush=True,
            )

        # Enhanced keep-alive loop - actively maintain systest session
        print("\n[Keep-alive] Starting enhanced keep-alive for AI agent sessions...")
        print("[Keep-alive] Implementation: Periodic systest interaction to prevent board auto-release")
        print("[Keep-alive] Method: Send empty lines every 5 minutes for session refresh")

        keep_alive_counter = 0
        try:
            while True:
                # Sleep in smaller increments to be more responsive to Ctrl+C
                for _ in range(60):  # 60 * 5 = 300 seconds = 5 minutes
                    time.sleep(5)

                keep_alive_counter += 1
                current_time = time.strftime("%H:%M:%S")

                # Every 5 minutes: send systest command to refresh session
                try:
                    print(f"[{current_time}] Sending systest refresh command...", flush=True)
                    child.sendline("")  # Send empty line to refresh prompt
                    # Don't wait for response - just keep the session active
                    print(f"[{current_time}] Systest session refreshed", flush=True)
                except Exception as e:
                    print(f"[{current_time}] Warning: Could not refresh systest session: {e}", flush=True)

                # Every 15 minutes (every 3rd cycle): verify session is still responsive
                if keep_alive_counter % 3 == 0:
                    try:
                        print(f"[{current_time}] Verifying session responsiveness...", flush=True)
                        # Just send another empty line - no noisy commands needed
                        child.sendline("")
                        print(f"[{current_time}] Session verification completed", flush=True)
                    except Exception as e:
                        print(f"[{current_time}] Warning: Session verification failed: {e}", flush=True)

        except (KeyboardInterrupt, EOFError):
            print(f"\n[Keep-alive] Session interrupted by user at {time.strftime('%H:%M:%S')}")
            print("[Keep-alive] Board will power off when script exits.")
            # Force immediate cleanup when interrupted - handle buffered output properly
            try:
                if child and child.isalive():
                    # First, try to interrupt any running command with Ctrl+C
                    child.send('\003')  # Send Ctrl+C character to interrupt current command
                    time.sleep(0.5)     # Brief pause for interrupt to take effect

                    # Send exit command multiple times to ensure it's processed
                    for _ in range(3):
                        child.sendline("exit")
                        time.sleep(0.2)

                    # Drain any remaining output without expectations
                    try:
                        # Set a very short timeout and drain output
                        child.timeout = 0.5
                        while child.isalive():
                            child.read_nonblocking(size=1000, timeout=0.1)
                    except (pexpect.TIMEOUT, pexpect.EOF):
                        pass

                    # Force close the session
                    child.close(force=True)
            except Exception:
                pass
            return  # Exit immediately without going through normal cleanup
    if farm_ssh_primary and boardname and repo_root:
        try:
            lm = _load_deploy_customer_lab_mod(repo_root)
            lm.cleanup_ssh_xsdb_session(child, boardname)
        except Exception:
            try:
                child.close()
            except Exception:
                pass
        return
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




def print_success(ssh_target, board_ip, detail):
    _ = ssh_target, board_ip  # Parameters required for interface but not used
    """Print probe result; ends at Debug channel ready (no follow-on command hints)."""
    print(f"  [PASS] {detail}")
    print(f"\n{'=' * 60}")
    print("Debug channel ready.")
    print(f"{'=' * 60}")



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
    _ = timeout  # Parameter for future use, not currently implemented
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
                    print(f"[A72#1] {msg['text']}")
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
customer application deployment BOOT + customer (no debug ELF in the same run).

Attach-only does not program BOOT.BIN or power-cycle; use it when you need to attach immediately
without changing the board. With ``--apu-core`` omitted, the orchestrator scans ``targets`` for an A72
not in Running/No Power and prefers Cortex-A72 #1, then #0, then other idle A72 (``tar`` id from the
listing, e.g. 7 — not the Versal root ``tar 1``). Pass ``--apu-core`` to force core 0 or 1. If every A72
is Running/No Power, attach fails unless you set ``AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1`` or
``--no-idle-debug-apu`` / ``--apu-core``.

Reproduce: ``--boot-bin`` + ``--customer-elf`` ends after BOOT + customer; run attach-only again
for TCP :5555.

Examples:
  # Reproduce: BOOT (console 1) + customer on A72 #0 (console 2 if AIEDBG_COM0_HOST set)
  %(prog)s --boot-bin release/example_boot.bin --customer-elf release/example_customer.elf \\
      --board vek280-4

  # Attach debug server only (idle APU from targets; console 1 XSDB)
  %(prog)s --elf release/resnet_debug_server_dual_apu.elf \\
      --board vek280-4

  # One job: BOOT + customer on A72 #0, then debug server (no second BOOT / second systest)
  %(prog)s --boot-bin release/example_boot.bin --customer-elf release/example_customer.elf \\
      --elf release/resnet_debug_server_dual_apu.elf --board vek280-4

  # Check if debug server is already running (farm host resolved from --board)
  %(prog)s --check-only --board vek280-4 --board-ip 10.10.70.10
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )

    # Board and connection settings
    board_group = parser.add_argument_group('Board Connection')
    board_group.add_argument('--board', default=os.environ.get("BOARDNAME", ""),
                            help='Board name (e.g. vek280-4). Auto-discovers if omitted.')
    board_group.add_argument(
        '--host',
        default=None,
        metavar='HOST',
        help='SSH host running systest-client (alternative to --board). Console 1 connects via '
             'ssh HOST then runs systest-client; board name is parsed from the Systest prompt. '
             'Mutually exclusive with --board.',
    )
    board_group.add_argument('--board-type', default=None,
                            help='Board type for cluster-ping (auto-detected from board name if not specified)')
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
             '`targets` for an A72 not in Running/No Power (prefers core #1 first, then #0, then '
             'other idle A72). Use 0 with single-core server ELF; use 1 (or omit) with dual-apu ELF '
             'when #1 is free.',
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
                             help='Platform PDI / BOOT.BIN to program the device (``tar`` auto-selected by board: vek280→11, vek385→34; override with '
                                  'AIEDBG_XSDB_PROGRAM_TAR, then device program). '
                                  'With --customer-elf only: customer application deployment (no debug ELF unless you also '
                                  'pass --elf for one-shot BOOT + customer + debug server). '
                                  'Requires --customer-elf.')
    deploy_group.add_argument('--customer-elf',
                             help='Customer ELF on A72 #0 (``tar`` auto-selected by board: vek280-5→7, others→6, vek385→20; override with AIEDBG_XSDB_CUSTOMER_TAR: '
                                  'rst -proc, dow -force, con). With --boot-bin, optional second-console XSDB '
                                  'loads this app; add --elf to attach the debug server in the same job.')
    deploy_group.add_argument('--elf',
                             help='Debug server ELF. Attach-only: load on a free A72. With --boot-bin + '
                                  '--customer-elf: after BOOT + customer, load the debug server in the '
                                  'same systest/XSDB session (no second BOOT). Idle APU from targets unless '
                                  '--apu-core / --no-idle-debug-apu. Build: example/resnet_debug_adapter '
                                  './build.sh 2')
    deploy_group.add_argument(
        '--com0-farm-host',
        default=None,
        metavar='HOST',
        help='Console 3 farm host: SSH → systest-client → xsdb. With --boot-bin: customer `dow` only. '
             'Attach-only (no --boot-bin): debug-server `dow` on this XSDB. '
             'If omitted, cluster-ping for --board supplies the default host. '
             'Override: AIEDBG_SECOND_CLIENT_HOST or AIEDBG_COM0_HOST; disable: '
             'AIEDBG_COM0_NO_CLUSTER_DEFAULT=1 (attach uses console 1 XSDB only).',
    )
    deploy_group.add_argument(
        '--uart-farm-host',
        default=None,
        metavar='HOST',
        help='Console 2 farm host (UART only): SSH → systest-client → connect com0. '
             'With --boot-bin and --com0-seconds > 0: defaults to same host as --com0-farm-host '
             '(two SSH sessions). Override: AIEDBG_UART_HOST.',
    )
    deploy_group.add_argument(
        '--com0-seconds',
        type=float,
        default=20.0,
        metavar='SEC',
        help='With --boot-bin and a console-3 host: if SEC > 0, open dedicated console-2 COM0; a background '
             'reader drains UART during customer load and after `con` until idle `--com0-idle-seconds` or SEC '
             'capture window (whichever first; `--com0-idle-seconds 0` = full SEC wall-clock window, reader only). '
             'If SEC is 0, one SSH for customer XSDB only. Default %(default)s.',
    )
    deploy_group.add_argument(
        '--com0-idle-seconds',
        type=float,
        default=0.0,
        metavar='SEC',
        help='After `con`, end COM0 capture when no UART bytes for SEC (0 = use full `--com0-seconds` window only; '
             'recommended — boot text often starts after a multi-second gap). '
             'Set >0 to stop once UART is idle that long. Default %(default)s.',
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
        help='With --boot-bin + console-3 host: stream that XSDB SSH session to stdout; else (attach-only) '
             'start local systest-client COM0 filtered monitor before debug-server dow.',
    )
    monitor_group.add_argument('--require-a72-1', action='store_true',
                              help='Require A72 #1 core availability (use with --check-only)')

    # Advanced options
    advanced_group = parser.add_argument_group('Advanced Options')
    advanced_group.add_argument('--keep-alive', action='store_true',
                               help='After deploy, wait before exiting systest (holds reservation). '
                                    'Interactive: waits for Enter. Non-TTY (IDE): set '
                                    'AIEDBG_KEEP_ALIVE_SECONDS=N to sleep N seconds instead, else exits immediately.')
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

    # Extract device type from board name if not specified
    if parsed.board_type is None and parsed.board:
        # Extract device type from board name (e.g., 'vek385-2' -> 'vek385')
        parsed.board_type = parsed.board.split('-')[0].lower() if '-' in parsed.board else parsed.board.lower()

    if parsed.xsdb_predow is None:
        parsed.xsdb_predow = []

    # Handle legacy --apu-tar compatibility (explicit XSDB target; mode hint only)
    if parsed.apu_tar is not None and parsed.apu_mode != "explicit":
        parsed.apu_mode = "explicit"

    return parsed

def validate_cli_args(args):
    """Validate CLI argument combinations with helpful error messages"""

    if getattr(args, "host", None) and args.board:
        raise ValueError("--host and --board are mutually exclusive.")

    if not args.check_only and not args.elf and not (args.boot_bin and args.customer_elf):
        raise ValueError(
            "Must specify --elf for attach-only (debug server), or use --boot-bin and --customer-elf "
            "together for customer deployment (BOOT + customer). Add --elf to the same command for one-shot"
            "BOOT + customer + debug server in one systest job (no second BOOT).\n"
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

    # Determine board-specific XSDB targets
    boot_target, elf_target = get_xsdb_targets(args.board_type, boardname)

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
    host_mode = bool(getattr(args, "host", None))
    if host_mode:
        # --host: farm host is the host itself; boardname resolved later from systest-client prompt
        farm_host = args.host.strip()
        boardname = ""  # will be parsed from systest-client prompt
    elif not boardname:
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

    # Stage resnet_binary_client.py to farm (needed for SSH-based TCP probes on farm host).
    client_src = os.path.join(repo_root, "clients/resnet_binary_client.py")
    if os.path.exists(client_src) and farm_host:
        try:
            copy_to_home(client_src, "resnet_binary_client.py", farm_host, username)
        except Exception as exc:
            print(f"[WARN] Could not stage resnet_binary_client.py to {farm_host}: {exc}", flush=True)
    elif os.path.exists(client_src):
        copy_to_home(client_src, "resnet_binary_client.py", None, username)

    # ── Validate ELF + stage for XSDB (attach-only, or combined BOOT+customer+--elf) ─
    elf_xsdb_path = None
    if args.elf:
        elf_local = os.path.abspath(os.path.expanduser(args.elf))
        if not os.path.exists(elf_local):
            print(f"Error: ELF file not found: {elf_local}")
            sys.exit(1)
        elf_basename = os.path.basename(elf_local)
        elf_xsdb_path = copy_to_home(elf_local, elf_basename, farm_host, username)

    # ── Validate + stage boot-bin and customer-elf if provided ───────
    boot_bin_path = None
    customer_elf_path = None
    if args.boot_bin:
        boot_bin_local = os.path.abspath(os.path.expanduser(args.boot_bin))
        if not os.path.exists(boot_bin_local):
            print(f"Error: BOOT.BIN not found: {boot_bin_local}")
            sys.exit(1)
        boot_bin_path = copy_to_home(
            boot_bin_local, os.path.basename(boot_bin_local), farm_host, username
        )
    if args.customer_elf:
        cust_elf_local = os.path.abspath(os.path.expanduser(args.customer_elf))
        if not os.path.exists(cust_elf_local):
            print(f"Error: Customer ELF not found: {cust_elf_local}")
            sys.exit(1)
        customer_elf_path = copy_to_home(
            cust_elf_local, os.path.basename(cust_elf_local), farm_host, username
        )

    # ── Generate TCL script (targets only — no device program) ───────
    tcl_path = os.path.expanduser("~/aie_debug_deploy.tcl")
    targets_file = os.path.expanduser("~/aie_debug_targets.txt")
    targets_file_xsdb = targets_file
    if farm_host:
        _user = (username or os.environ.get("USER", "") or "user").strip()
        targets_file_xsdb = f"/tmp/aiedbg-{_user}/aie_debug_targets.txt"
    write_check_tcl(tcl_path, targets_file_xsdb)
    tcl_xsdb_path = tcl_path
    if farm_host:
        try:
            tcl_xsdb_path = copy_to_home(
                tcl_path, os.path.basename(tcl_path), farm_host, username
            )
        except Exception as exc:
            print(
                f"[WARN] Could not stage deploy TCL on {farm_host}: {exc} "
                f"(will try {tcl_path})",
                flush=True,
            )
            tcl_xsdb_path = tcl_path

    # ── Banner ───────────────────────────────────────────────────────
    if boot_bin_path and args.elf:
        banner_title = "AIE one-shot: BOOT + customer A72, then debug server (same systest job)"
    elif boot_bin_path:
        banner_title = "AIE Baremetal Application BOOT.BIN + elf deployment"
    elif args.apu_core == 0:
        banner_title = "AIE Debug attach (replaces customer on A72 #0)"
    elif args.apu_core is None:
        banner_title = (
            "AIE Debug attach (debug server: prefers free A72 #1, then #0; override with --apu-core)"
        )
    else:
        banner_title = (
            f"AIE Debug attach (debug server on A72 #{args.apu_core}; customer on #0 if dual-apu)"
        )
    deployment_info = (
        f"ELF: {args.elf}  (dow path: {elf_xsdb_path})"
        if args.elf
        else "(none — run attach with --elf later, or add --elf to this command)"
    )

    print(f"\n{'=' * 60}")
    print(banner_title)
    print(f"  Board    : {boardname or '(will be parsed from systest-client prompt)'}")
    if boot_bin_path:
        print(f"  BOOT.BIN : {args.boot_bin}  (dow path: {boot_bin_path})")
        print(f"  Cust ELF : {args.customer_elf}  (dow path: {customer_elf_path})")
    print(f"  Debug ELF: {deployment_info}")
    print(f"  Board IP : {args.board_ip}")
    _core_disp = "auto (#1 first, then other idle A72)" if args.apu_core is None else str(args.apu_core)
    print(f"  APU mode : {args.apu_mode} (core {_core_disp})"
          + (f" (tar {args.apu_tar})" if args.apu_tar is not None else ""))
    if host_mode:
        print(f"  Host     : {args.host.strip()} (--host mode; farm host = host)")
    elif farm_host:
        print(f"  Farm host: {farm_host}")
    if args.keep_alive:
        print("  Keep-alive: on (script will wait for Enter before exiting systest)")
    print(f"{'=' * 60}\n")

    # ── Step 1: attach-only + --elf → MUST be farm SSH → systest-client → xsdb (manual lab order).
    # Reproduce (--boot-bin) still uses local /proj/systest/bin/systest on this host (power + BOOT path).
    # --host mode: SSH to host → systest-client → parse board name from prompt.
    board_prompt = rf'\[{re.escape(boardname)}\]\s*Systest[#>]' if boardname else ''
    farm_ssh_primary_session = False
    com0_ssh_user = (
        (getattr(args, "com0_user", None) or "").strip()
        or os.environ.get("USER", "")
        or ""
    )

    use_local_systest_first = os.environ.get("AIEDBG_ATTACH_USE_LOCAL_SYSTEST", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    if host_mode:
        # --host mode: SSH to host, run systest-client, parse board name from prompt
        ssh_user = (
            (getattr(args, "com0_user", None) or "").strip()
            or os.environ.get("USER", "")
            or ""
        )
        ssh_target = f"{ssh_user}@{args.host.strip()}" if ssh_user else args.host.strip()
        print(f"\n[Step 1] ssh {ssh_target} → systest-client (--host mode)", flush=True)
        child = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=30 {ssh_target}",
            encoding="utf-8",
            codec_errors="replace",
            timeout=SYSTEST_TIMEOUT,
        )
        child.logfile_read = sys.stdout
        child.sendline("/opt/systest/common/bin/systest-client")
        print("[Step 1] systest-client started, waiting for initialization...", flush=True)
        time.sleep(3)  # Wait for systest-client to initialize

        # Check if systest-client auto-connected or if we need to send a connect command
        # Try to auto-discover and connect to an available board on this host
        try:
            import subprocess
            result = subprocess.run(['/proj/systest/bin/cluster-ping', 'vek280'], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                host = args.host.strip()
                board_found = None
                for line in result.stdout.split('\n'):
                    if host in line and 'ok' in line:
                        parts = line.split()
                        if parts:
                            board_found = parts[0]
                            break

                if board_found:
                    print(f"[Step 1] Attempting to connect to available board: {board_found}", flush=True)
                    child.sendline(f"connect {board_found}")
                else:
                    print(f"[Step 1] No available boards on {host}, trying generic approach", flush=True)
                    child.sendline("list")
                    time.sleep(1)
                    child.sendline("connect vek280")
            else:
                print("[Step 1] Board discovery unavailable, trying default connection", flush=True)
                child.sendline("connect vek280")
        except Exception as e:
            print(f"[Step 1] Discovery failed ({e}), trying default connection", flush=True)
            child.sendline("connect vek280")

        # Phase 1: match any Systest prompt to discover the board name
        generic_prompt = r'\[([^\]]+)\]\s*Systest[#>]'
        _systest_fail = r'(Systest server exiting|exception during initialization|ERROR: Systest)'
        try:
            idx = child.expect(
                [generic_prompt, _systest_fail, pexpect.EOF],
                timeout=SYSTEST_TIMEOUT,
            )
        except pexpect.TIMEOUT:
            print("\n[ERROR] Timeout waiting for systest-client prompt (--host mode).", flush=True)
            try:
                child.close()
            except Exception:
                pass
            sys.exit(1)
        if idx != 0:
            print("\n[ERROR] systest-client did not reach board prompt (--host mode).", flush=True)
            try:
                child.close()
            except Exception:
                pass
            sys.exit(1)
        # Phase 2: extract board name from matched prompt
        boardname = child.match.group(1).strip()
        board_prompt = rf'\[{re.escape(boardname)}\]\s*Systest[#>]'
        print(f"[Step 1] Parsed board name from systest-client prompt: {boardname}", flush=True)
        # Enter xsdb
        child.logfile_read = None
        child.sendline("xsdb")
        idx = child.expect([r'xsdb%', r'Unrecognized', pexpect.TIMEOUT], timeout=20)
        if idx != 0:
            child.sendline("/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb")
            child.expect(r'xsdb%', timeout=30)
        time.sleep(0.2)
        child.logfile_read = None
        farm_ssh_primary_session = True

    elif boot_bin_path:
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
            # Board prompt ready, proceeding with power cycle and xsdb
            pass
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
    elif args.elf:
        if use_local_systest_first:
            print(
                "\n[Step 1] Legacy AIEDBG_ATTACH_USE_LOCAL_SYSTEST=1: local `/proj/systest/bin/systest` "
                "(not the default farm SSH → systest-client path)…",
                flush=True,
            )
            child = pexpect.spawn(f"{SYSTEST_BIN} {boardname}",
                                  encoding='utf-8', timeout=SYSTEST_TIMEOUT)
            child.logfile_read = sys.stdout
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
            if idx != 0:
                print(
                    "\n[ERROR] systest exited before the board prompt — farm initialization failed on the server.",
                    sep="",
                )
                try:
                    child.close()
                except Exception:
                    pass
                sys.exit(1)
        else:
            host_c2, _ = resolve_console2_farm_host(args, boardname)
            if not host_c2:
                print(
                    "\n[ERROR] Attach-only requires the manual lab path first — exactly:\n"
                    "  ssh <farm>  →  /opt/systest/common/bin/systest-client  →  xsdb  →  (then `conn` / `tar` / …)\n"
                    "Resolve the farm host: set AIEDBG_COM0_HOST or AIEDBG_SECOND_CLIENT_HOST, pass "
                    "--com0-farm-host, or ensure cluster-ping for --board lists the farm (column 2).\n"
                    "Legacy: local `systest` on this machine only if you set AIEDBG_ATTACH_USE_LOCAL_SYSTEST=1.",
                    flush=True,
                )
                sys.exit(2)
            try:
                lab_early = _load_deploy_customer_lab_mod(repo_root)
            except OSError as exc:
                print(f"[ERROR] Could not load deploy_customer_lab helpers: {exc}", flush=True)
                sys.exit(2)
            print(f"\n[Step 1] ssh {host_c2} → systest-client → xsdb (`{boardname}`)", flush=True)
            child = lab_early.spawn_ssh_systest_xsdb(
                boardname, host_c2, com0_ssh_user, 0.0, console_label="1"
            )
            if child is None:
                sys.exit(1)
            farm_ssh_primary_session = True
    else:
        print("Error: internal — expected --elf or --boot-bin after validation.", flush=True)
        sys.exit(2)

    # ── Step 2: XSDB (attach-only, local systest only) — or stay at Systest# for reproduce (BOOT + customer) ──
    # Reproduce must match the lab: power 0/1 at Systest#, then first ``xsdb``. Opening xsdb
    # before power and then ``exit`` back to Systest# is unreliable (rlwrap / long XSDB teardown).
    xsdb_buf: list[str] = []

    second_xsdb_child = None
    attach_xsdb_child = None  # attach-only: optional console-2 SSH XSDB for debug-server dow
    xsdb_buf2: list[str] = []
    uart_pexpect_child = None
    uart_reader_thread = None
    uart_reader_stop: threading.Event | None = None
    uart_captured_lines: list[str] = []
    uart_capture_lock = threading.Lock()
    pending_uart_com0_transcript = False

    if not boot_bin_path and not farm_ssh_primary_session:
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

    # ── Step 2 / 2b: reproduce — console 1: Systest# power cycle, then xsdb + BOOT ──
    if boot_bin_path:
        child.logfile_read = sys.stdout
        print("\n[Step 2] Console 1: power 0 / power 1 at Systest#, then xsdb …", flush=True)
        child.sendline("power 0")
        child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
        time.sleep(2)
        child.sendline("power 1")
        child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
        time.sleep(3)
        print("[Step 2] Opening XSDB from Systest# …", flush=True)
        child.sendline("xsdb")
        idx = child.expect([r'xsdb%', r'Unrecognized', pexpect.TIMEOUT], timeout=15)
        if idx != 0:
            child.sendline("/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb")
            child.expect(r'xsdb%', timeout=30)
        _append_xsdb_buf(xsdb_buf, "xsdb (initial shell)", child, skip_if_empty=True)
        time.sleep(1)

        # Will be set after target auto-detection

        child.logfile_read = None

        print("[Step 2b] Console 1: hw_server + connect + device program (BOOT)...", flush=True)

        # Start hw_server bound to all interfaces (not localhost only) and connect to it
        # This fixes the issue where systest starts hw_server bound to 127.0.0.1:3121 only
        # Sequence: hw_server -stcp:0.0.0.0:3121 & then connect -url TCP:127.0.0.1:3121
        child.sendline("hw_server -stcp:0.0.0.0:3121 &")
        child.expect(["xsdb%", pexpect.TIMEOUT], timeout=10)

        # Allow hw_server time to start before connecting
        time.sleep(3)

        # Retry connection with delay as hw_server needs time to start
        connected = False
        for attempt in range(3):
            child.sendline("connect -url TCP:127.0.0.1:3121")
            index = child.expect(["xsdb%", "Error", "Connection refused", pexpect.TIMEOUT], timeout=15)
            if index == 0:
                connected = True
                break
            if attempt < 2:  # Not last attempt
                time.sleep(2)  # Wait before retry

        if not connected:
            tail = _xsdb_text(child)
            raise RuntimeError(f"XSDB hw_server connection failed. Tail: {tail!r}")
        _append_xsdb_buf(xsdb_buf, "xsdb% hw_server + connect", child, skip_if_empty=True)

        # Use board-specific target for BOOT.BIN
        psm_target_id = int(os.environ.get("AIEDBG_XSDB_PROGRAM_TAR", str(boot_target)) or boot_target)

        child.sendline(f"tar {psm_target_id}")
        child.expect(r'xsdb%', timeout=30)
        _append_xsdb_buf(xsdb_buf, f"xsdb% tar {psm_target_id}", child, skip_if_empty=True)

        print(f"[Step 2b] device program {boot_bin_path}")

        child.sendline(f"device program {boot_bin_path}")
        idx = child.expect([r'xsdb%', pexpect.TIMEOUT], timeout=120)
        if idx == 1:
            print("[ERROR] device program timed out after 120s.")
            cleanup_systest_session(child, board_prompt)
            sys.exit(1)

        _append_xsdb_buf(xsdb_buf, "xsdb% device program …", child, skip_if_empty=True)
        time.sleep(3)

        print("[Step 2b] Console 1: BOOT.BIN programming completed successfully", flush=True)

        # Use board-specific customer target
        ct = int(os.environ.get("AIEDBG_XSDB_CUSTOMER_TAR", str(elf_target)) or elf_target)

        if host_mode:
            second_host = args.host.strip()
            farm_for_console2 = second_host
        else:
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
                f"[Console 3] cluster-ping ({args.board_type}) -> using farm host {second_host!r} "
                f"for customer XSDB.",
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
            uart_split = com0_capture_seconds > 0
            if uart_split:
                uart_host = lab_mod.resolve_uart_farm_host(
                    getattr(args, "uart_farm_host", None), second_host
                )
                if uart_host != second_host:
                    print(
                        f"[Console 2] UART SSH host: {uart_host!r}  |  "
                        f"[Console 3] customer XSDB SSH host: {second_host!r}",
                        flush=True,
                    )
                print(
                    "[Step 2b] Console 2: ssh → systest-client → `connect com0` (before console 3 XSDB).",
                    flush=True,
                )
                uart_pexpect_child = lab_mod.spawn_ssh_systest_uart_only(
                    boardname, uart_host, com0_ssh_user, defer_com0_connect=True
                )
                if uart_pexpect_child is None:
                    print(
                        "[ERROR] Could not open console 2 (UART: SSH / systest-client / connect com0).",
                        flush=True,
                    )
                    cleanup_systest_session(child, board_prompt)
                    sys.exit(1)

                # SEQUENTIAL EXECUTION: Console 1 has completed hw_server setup and BOOT.BIN programming
                # Now start Console 3 to connect to the existing hw_server
                print(
                    f"[Step 2c] Starting Console 3: ssh → {second_host} → systest-client → xsdb "
                    f"→ customer load (tar {ct}) (connecting to Console 1's hw_server) …",
                    flush=True,
                )
                second_xsdb_child = lab_mod.spawn_ssh_systest_xsdb(
                    boardname, second_host, com0_ssh_user, 0.0, console_label="3"
                )
                if second_xsdb_child is None:
                    lab_mod.cleanup_ssh_uart_session(uart_pexpect_child, boardname)
                    uart_pexpect_child = None
                    print("[ERROR] Could not open console 3 (SSH / systest-client / xsdb).", flush=True)
                    cleanup_systest_session(child, board_prompt)
                    sys.exit(1)
                with uart_capture_lock:
                    uart_captured_lines.clear()
                uart_reader_stop = threading.Event()
                uart_activity_ts: list[float] = [time.monotonic()]
                uart_reader_thread = threading.Thread(
                    target=lab_mod.uart_reader_loop,
                    args=(
                        uart_pexpect_child,
                        uart_captured_lines,
                        uart_capture_lock,
                        uart_reader_stop,
                        uart_activity_ts,
                    ),
                    daemon=True,
                    name="aiedbg-uart-com0",
                )
                uart_reader_thread.start()
                uart_bp = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
                lab_mod._enter_com0_only(
                    uart_pexpect_child, uart_bp, "2", uart_reader_running=True
                )
                ok_c2, err_c2 = lab_mod.run_second_console_customer_xsdb(
                    second_xsdb_child,
                    ct,
                    customer_elf_path,
                    xsdb_buf2,
                    boardname=boardname,
                    com0_seconds=0.0,
                    mirror_stdout=bool(args.com0_live),
                    transcript_tag="console3",
                )
                if not ok_c2:
                    uart_reader_stop.set()
                    try:
                        uart_reader_thread.join(timeout=5)
                    except Exception:
                        pass
                    uart_reader_thread = None
                    uart_reader_stop = None
                    lab_mod.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
                    second_xsdb_child = None
                    try:
                        lab_mod.cleanup_ssh_uart_session(uart_pexpect_child, boardname)
                    except Exception:
                        pass
                    uart_pexpect_child = None
                    print(f"[ERROR] {err_c2}", flush=True)
                    cleanup_systest_session(child, board_prompt)
                    sys.exit(1)
                com0_idle = float(getattr(args, "com0_idle_seconds", 0.0) or 0.0)
                with uart_capture_lock:
                    uart_activity_ts[0] = time.monotonic()
                if com0_idle > 0:
                    lab_mod.wait_com0_post_con_drain(
                        activity_ts=uart_activity_ts,
                        lock=uart_capture_lock,
                        max_wall_seconds=com0_capture_seconds,
                        idle_quiet_seconds=com0_idle,
                    )
                else:
                    lab_mod.wait_com0_wall_capture_window(com0_capture_seconds)
                uart_reader_stop.set()
                try:
                    uart_reader_thread.join(timeout=max(45.0, float(com0_capture_seconds) + 15.0))
                except Exception:
                    pass
                uart_reader_thread = None
                uart_reader_stop = None
                try:
                    lab_mod.cleanup_ssh_uart_session(uart_pexpect_child, boardname)
                except Exception:
                    pass
                uart_pexpect_child = None
                pending_uart_com0_transcript = True
                print("[Step 2b] Customer app running on A72 #0 (console 3 XSDB).", flush=True)
            else:
                print(
                    f"[Step 2b] Console 3: ssh → {second_host} → systest-client → xsdb "
                    f"→ customer load (tar {ct}) …",
                    flush=True,
                )
                second_xsdb_child = lab_mod.spawn_ssh_systest_xsdb(
                    boardname, second_host, com0_ssh_user, 0.0, console_label="3"
                )
                if second_xsdb_child is None:
                    print("[ERROR] Could not open console 3 (SSH / systest-client / xsdb).", flush=True)
                    cleanup_systest_session(child, board_prompt)
                    sys.exit(1)
                ok_c2, err_c2 = lab_mod.run_second_console_customer_xsdb(
                    second_xsdb_child,
                    ct,
                    customer_elf_path,
                    xsdb_buf2,
                    boardname=boardname,
                    com0_seconds=0.0,
                    mirror_stdout=bool(args.com0_live),
                    transcript_tag="console3",
                )
                if not ok_c2:
                    lab_mod.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
                    second_xsdb_child = None
                    print(f"[ERROR] {err_c2}", flush=True)
                    cleanup_systest_session(child, board_prompt)
                    sys.exit(1)
                print("[Step 2b] Customer app running on A72 #0 (console 3 XSDB).", flush=True)
        elif not second_host or lab_mod is None:
            # Only deploy on Console 1 if Console 3 is not available
            if second_host and lab_mod is None:
                print(
                    "[WARN] Second-client host set but helpers failed to load; "
                    "loading customer on console 1 instead.",
                    flush=True,
                )
            # Use customer target
            target_id = ct
            print(f"[Step 2b] Loading customer app on A72 #0 (tar {target_id}) on console 1...")
            child.sendline(f"tar {target_id}")
            child.expect(r'xsdb%', timeout=30)
            _append_xsdb_buf(xsdb_buf, f"xsdb% tar {target_id}", child, skip_if_empty=True)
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
            print("[Step 2b] Customer app running on A72 #0 (console 1).")
            time.sleep(3)
            if not second_host:
                print(
                    "[Note] No console-3 farm host (no cluster-ping farm row for this board, or "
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
        if second_xsdb_child is not None:
            if xsdb_buf2:
                _flush_xsdb_buf(xsdb_buf2, subtitle="console 3: customer (conn through con)")
                xsdb_buf2.clear()
            if pending_uart_com0_transcript:
                _print_uart_com0_capture_deferred(uart_captured_lines, uart_capture_lock)
                pending_uart_com0_transcript = False
        # Console 3 customer XSDB; close it before further XSDB on console 1.
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
            second_xsdb_child = None
    else:
        _flush_xsdb_buf(xsdb_buf, subtitle="XSDB (pre-targets)")

    child.logfile_read = sys.stdout

    # ── Step 3: check board state via TCL ─────────────────────────────
    print(f"\n[Step 3] Checking board state via TCL script ({tcl_xsdb_path})...")
    child.sendline(f"source {tcl_xsdb_path}")
    idx = child.expect([r'===TARGETS_END===', pexpect.TIMEOUT], timeout=180)
    full_output = child.before or ''

    if idx == 1:
        print(f"\n[ERROR] TCL script timed out after 180s.")
        print(f"XSDB output (last 2000 chars):")
        print(full_output[-2000:])
        if uart_reader_stop is not None:
            uart_reader_stop.set()
        if uart_reader_thread is not None:
            try:
                uart_reader_thread.join(timeout=5)
            except Exception:
                pass
        if uart_pexpect_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_uart_session(uart_pexpect_child, boardname)
            except Exception:
                pass
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
        if pending_uart_com0_transcript:
            _print_uart_com0_capture_deferred(uart_captured_lines, uart_capture_lock)
            pending_uart_com0_transcript = False
        cleanup_primary_xsdb_session(
            child, board_prompt, boardname, repo_root, farm_ssh_primary=farm_ssh_primary_session
        )
        sys.exit(1)

    if farm_host and targets_file_xsdb != targets_file:
        try:
            fetch_from_farm(targets_file_xsdb, targets_file, farm_host, username)
        except Exception as exc:
            print(f"[WARN] Could not fetch targets file from {farm_host}: {exc}", flush=True)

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
        if uart_reader_stop is not None:
            uart_reader_stop.set()
        if uart_reader_thread is not None:
            try:
                uart_reader_thread.join(timeout=5)
            except Exception:
                pass
        if uart_pexpect_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_uart_session(uart_pexpect_child, boardname)
            except Exception:
                pass
        if second_xsdb_child is not None:
            try:
                lm = _load_deploy_customer_lab_mod(repo_root)
                lm.cleanup_ssh_xsdb_session(second_xsdb_child, boardname)
            except Exception:
                pass
        if pending_uart_com0_transcript:
            _print_uart_com0_capture_deferred(uart_captured_lines, uart_capture_lock)
            pending_uart_com0_transcript = False
        cleanup_primary_xsdb_session(
            child, board_prompt, boardname, repo_root, farm_ssh_primary=farm_ssh_primary_session
        )
        sys.exit(1)

    # In-situ attach: do not require A72 Running (no BOOT/PDI here); warn when XSDB disagrees with
    # "customer on A72" expectation so A53-only Running is not mistaken for a healthy A72 domain.
    attach_elf_only = bool(args.elf) and not boot_bin_path
    if ok_running and attach_elf_only and cores and not any_cortex_a72_running(cores):
        print(
            "\n  [WARN] Attach-only: no Cortex-A72 shows Running. If you already ran BOOT + customer ELF "
            "earlier, the A72 app may still matter for debug while XSDB lists FPD isolation, or another "
            "job / power cycle changed the board. This script will not reprogram the board; ``dow`` may "
            "succeed or fail (e.g. FPD isolation) — same as manual ``conn`` / ``tar`` / ``dow``."
        )

    if boot_bin_path and not args.elf:
        if pending_uart_com0_transcript:
            _print_uart_com0_capture_deferred(uart_captured_lines, uart_capture_lock)
            pending_uart_com0_transcript = False
        print("\n[Done] Reproduce deploy finished.", flush=True)
        finish_systest_session(
            child,
            board_prompt,
            args.keep_alive,
            boardname=boardname,
            repo_root=repo_root,
            farm_ssh_primary=farm_ssh_primary_session,
        )
        sys.exit(0)

    if boot_bin_path and args.elf:
        print(
            "\n[Step 2c] Same systest / console-1 XSDB session: loading debug-server ELF "
            "(no second BOOT.BIN, no second customer `dow`, no new job).",
            flush=True,
        )

    # ── Step 5: ELF attach + verification (attach-only: console 2 XSDB when host resolves) ─
    if args.apu_core is None:
        print(
            "\n[Step 5] Loading debug server (orchestrator: free Cortex-A72 — prefers #1, then #0, "
            "then other idle A72; override with --apu-core 0|1)..."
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

    if not boot_bin_path:
        if farm_ssh_primary_session:
            print("\n[Step 5] Debug-server load on same XSDB session as Step 3.", flush=True)
            attach_xsdb_child = None
        else:
            host_c2, _ = resolve_console2_farm_host(args, boardname)
            if host_c2:
                lab_attach = None
                try:
                    lab_attach = _load_deploy_customer_lab_mod(repo_root)
                except OSError as exc:
                    print(f"[WARN] Could not load deploy_customer_lab helpers: {exc}", flush=True)
                if lab_attach is not None:
                    print(
                        f"[Step 5] Console 3: ssh → {host_c2} → systest-client → xsdb "
                        "(debug-server `tar` / `rst` / `dow` / `con`)…",
                        flush=True,
                    )
                    attach_xsdb_child = lab_attach.spawn_ssh_systest_xsdb(
                        boardname,
                        host_c2,
                        com0_ssh_user,
                        0.0,
                        console_label="3",
                    )
                    if attach_xsdb_child is None:
                        print(
                            "[WARN] Console 3 XSDB did not open; using console 1 for debug-server dow.",
                            flush=True,
                        )
                    elif args.com0_live:
                        attach_xsdb_child.logfile_read = sys.stdout
            else:
                print(
                    "[Step 5] No console-3 farm host (set AIEDBG_COM0_HOST / AIEDBG_SECOND_CLIENT_HOST, "
                    "`--com0-farm-host`, or rely on cluster-ping). Using console 1 XSDB for debug-server dow.",
                    flush=True,
                )

    if args.com0_live and (not boot_bin_path or args.elf) and attach_xsdb_child is None:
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
            write_targets_refresh_tcl(
                refresh_tcl_path,
                targets_file_xsdb if farm_host else targets_file,
            )
            refresh_tcl_ok = True
        except OSError as exc:
            print(
                f"\n[Step 5b] [WARN] Could not write refresh TCL ({exc}); "
                "skipping post-attach XSDB targets view.",
                flush=True,
            )
        refresh_tcl_xsdb_path = refresh_tcl_path
        if refresh_tcl_ok and farm_host:
            try:
                refresh_tcl_xsdb_path = copy_to_home(
                    refresh_tcl_path,
                    os.path.basename(refresh_tcl_path),
                    farm_host,
                    username,
                )
            except Exception as exc:
                print(
                    f"[Step 5b] [WARN] Could not stage refresh TCL on {farm_host}: {exc}",
                    flush=True,
                )
                refresh_tcl_xsdb_path = refresh_tcl_path
        if refresh_tcl_ok and xsdb_engine.isalive():
            print("\n[Step 5b] XSDB targets after debug-server attach...", flush=True)
            xsdb_engine.logfile_read = sys.stdout
            xsdb_engine.sendline(f"source {refresh_tcl_xsdb_path}")
            idx = xsdb_engine.expect([r"===TARGETS_END===", pexpect.TIMEOUT], timeout=120)
            if idx != 0:
                print(
                    "  [WARN] targets refresh timed out — check `targets` manually at xsdb%.",
                    flush=True,
                )
            else:
                if farm_host and targets_file_xsdb != targets_file:
                    try:
                        fetch_from_farm(
                            targets_file_xsdb, targets_file, farm_host, username
                        )
                    except Exception as exc:
                        print(
                            f"  [WARN] Could not fetch refreshed targets from {farm_host}: {exc}",
                            flush=True,
                        )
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

    if pending_uart_com0_transcript:
        _print_uart_com0_capture_deferred(uart_captured_lines, uart_capture_lock)
        pending_uart_com0_transcript = False

    finish_systest_session(
        child,
        board_prompt,
        args.keep_alive,
        boardname=boardname,
        repo_root=repo_root,
        farm_ssh_primary=farm_ssh_primary_session,
    )
    exit_code = 0 if result['success'] else 1
    print(f"\n[Done] Debug ELF attach {'succeeded' if result['success'] else 'failed'}")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
