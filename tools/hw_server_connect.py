#!/usr/bin/env python3
"""Test script to connect to a remote Vitis hw_server via xsdb.

Usage:
    python tools/hw_server_connect.py --host <IP> --port <PORT>
    python tools/hw_server_connect.py --host 10.23.224.213 --port 3122
    python tools/hw_server_connect.py --host 10.23.224.213 --port 3122 --mrd-addr 0x20000000
"""

import argparse
import re
import shutil
import subprocess
import sys


def find_xsdb() -> str:
    """Locate the xsdb binary. Exit if not found."""
    path = shutil.which("xsdb")
    if not path:
        print("ERROR: xsdb not found in PATH. Ensure Vitis/Vivado is sourced.")
        sys.exit(1)
    return path


def run_xsdb_test(host: str, port: int, mrd_addr: str) -> bool:
    """Run a single xsdb session that connects, lists targets, and does mrd.

    Returns True on success, False on failure.
    """
    xsdb_path = find_xsdb()

    # Build a Tcl script that does all three steps
    tcl_script = f"""
set url TCP:{host}:{port}
puts "STEP1_BEGIN"
if {{[catch {{connect -url $url}} result]}} {{
    puts "CONNECT_ERROR: $result"
    exit 1
}}
puts "CONNECT_OK: $result"
puts "STEP1_END"

puts "STEP2_BEGIN"
if {{[catch {{targets}} result]}} {{
    puts "TARGETS_ERROR: $result"
    disconnect
    exit 1
}}
puts $result
puts "STEP2_END"

puts "STEP3_BEGIN"
# Find first Cortex-A7x or Cortex-A78AE target
set lines [split $result "\\n"]
set found 0
foreach line $lines {{
    if {{[regexp {{^\\s*(\\d+)\\*?\\s+.*Cortex-A7}} $line _ tid]}} {{
        puts "SELECTING_TARGET: $tid"
        ta $tid
        set found 1
        break
    }}
    if {{[regexp {{^\\s*(\\d+)\\*?\\s+.*Cortex-A78AE}} $line _ tid]}} {{
        puts "SELECTING_TARGET: $tid"
        ta $tid
        set found 1
        break
    }}
}}
if {{!$found}} {{
    puts "WARNING: No Cortex-A7x/A78AE target found, selecting first target"
    ta 1
}}
if {{[catch {{mrd -force {mrd_addr}}} result]}} {{
    puts "MRD_ERROR: $result"
    disconnect
    exit 1
}}
puts "MRD_OK: $result"
puts "STEP3_END"

disconnect
exit
"""

    print(f"Testing hw_server at {host}:{port} via xsdb")
    print("=" * 50)

    try:
        result = subprocess.run(
            [xsdb_path, "-eval", tcl_script],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        print("FAILED: xsdb timed out after 60s.")
        return False
    except Exception as e:
        print(f"FAILED: {e}")
        return False

    stdout = result.stdout
    stderr = result.stderr.strip()

    # --- Step 1: Connect ---
    print("[1/3] Connecting ...")
    if "CONNECT_ERROR" in stdout:
        msg = _extract(stdout, "CONNECT_ERROR:")
        print(f"      FAILED: {msg}")
        if stderr:
            print(f"      stderr: {stderr}")
        return False
    if "CONNECT_OK" in stdout:
        msg = _extract(stdout, "CONNECT_OK:")
        print(f"      Connected to TCP:{host}:{port}")
    else:
        print(f"      FAILED: No connection result from xsdb.")
        if stderr:
            print(f"      stderr: {stderr}")
        return False

    # --- Step 2: List targets ---
    print("[2/3] Listing targets ...")
    targets_block = _between(stdout, "STEP2_BEGIN", "STEP2_END")
    if targets_block is None:
        print("      FAILED: Could not retrieve target list.")
        if stderr:
            print(f"      stderr: {stderr}")
        return False

    target_lines = [l for l in targets_block.splitlines() if l.strip()]
    print(f"      {'─' * 44}")
    for line in target_lines:
        print(f"      {line}")
    print(f"      {'─' * 44}")
    count = _count_targets(targets_block)
    print(f"      Total targets: {count}")

    # --- Step 3: Memory read ---
    print(f"[3/3] Memory read test (mrd {mrd_addr}) ...")
    if "MRD_ERROR" in stdout:
        msg = _extract(stdout, "MRD_ERROR:")
        print(f"      FAILED: {msg}")
        return False
    if "MRD_OK" in stdout:
        mrd_result = _extract(stdout, "MRD_OK:")
        print(f"      {mrd_result}")
    else:
        print("      FAILED: No mrd result from xsdb.")
        if stderr:
            print(f"      stderr: {stderr}")
        return False

    print("=" * 50)
    print("Result: PASS")
    return True


# ── helpers ────────────────────────────────────────────────────────────────


def _extract(text: str, prefix: str) -> str:
    """Extract the rest of the line after *prefix*."""
    for line in text.splitlines():
        idx = line.find(prefix)
        if idx != -1:
            return line[idx + len(prefix) :].strip()
    return ""


def _between(text: str, begin_marker: str, end_marker: str) -> str | None:
    """Return text between two marker lines (exclusive)."""
    lines = text.splitlines()
    start = end = None
    for i, line in enumerate(lines):
        if begin_marker in line:
            start = i + 1
        elif end_marker in line and start is not None:
            end = i
            break
    if start is not None and end is not None:
        return "\n".join(lines[start:end])
    return None


def _count_targets(targets_text: str) -> int:
    """Count the number of target entries in xsdb `targets` output."""
    pattern = re.compile(r"^\s*\d+\*?\s+\S", re.MULTILINE)
    return len(pattern.findall(targets_text))


# ── main ───────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test connection to a remote Vitis hw_server via xsdb."
    )
    parser.add_argument(
        "--host", required=True, help="IP address or hostname of the hw_server"
    )
    parser.add_argument(
        "--port", type=int, default=3121, help="hw_server port (default: 3121)"
    )
    parser.add_argument(
        "--mrd-addr",
        default="0x20000000",
        help="Hex address for test memory read (default: 0x20000000, AIE MMIO base)",
    )
    args = parser.parse_args()

    success = run_xsdb_test(args.host, args.port, args.mrd_addr)
    if not success:
        print("=" * 50)
        print("Result: FAIL")
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
