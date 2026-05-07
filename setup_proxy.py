#!/usr/bin/env python3
"""
AIE Debug Proxy Setup Script - Following ResNet Application Flow

Exactly matches ResNet flow steps a-c:
a. Connect to board (resolve farm host)
b. SSH to farm host, monitor com0 console
c. SSH to farm host, build and run proxy

Steps d-e are manual:
d. Deploy debug server (aiedbg-deploy)
e. Verify network setup and proxy connectivity

Usage: python3 setup_proxy.py --board vek280-4
"""

import argparse
import subprocess
import sys
import os

try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Install with: pip install pexpect")
    sys.exit(1)

def log(message):
    """Print log message with board name."""
    print(f"[{BOARD_NAME}] {message}")

def step_a_resolve_farm_host(board_name):
    """Step a: Resolve farm host for board (like connecting to XSDB)."""
    log("Step a: Resolving farm host...")

    try:
        result = subprocess.run(
            ["/proj/systest/bin/cluster-ping", "vek280"],
            capture_output=True, text=True, timeout=60
        )
        for line in result.stdout.splitlines():
            if line.strip().startswith(board_name):
                parts = line.strip().split()
                if len(parts) >= 2:
                    farm_host = parts[1]
                    log(f"Farm host resolved: {farm_host}")
                    return farm_host

        raise Exception(f"Board {board_name} not found")

    except Exception as e:
        log(f"ERROR: Failed to resolve farm host: {e}")
        sys.exit(1)

def step_b_monitor_com0(farm_host):
    """Step b: SSH to farm host and connect to com0 (like ResNet console monitoring)."""
    log("Step b: Setting up com0 console monitoring...")

    ssh_cmd = f"ssh -o StrictHostKeyChecking=no {farm_host}"
    session = pexpect.spawn(ssh_cmd, timeout=30)

    # Wait for shell prompt
    session.expect([r'\$', r'#', r'>', pexpect.TIMEOUT])

    # Start systest-client and connect com0 in background
    session.sendline("/opt/systest/common/bin/systest-client")
    session.expect([r'Systest#', pexpect.TIMEOUT], timeout=10)

    session.sendline(f"connect com0 &")
    session.expect([r'Systest#', pexpect.TIMEOUT])

    log("com0 console monitoring ready")
    return session

def step_c_build_run_proxy(farm_host):
    """Step c: Second SSH to farm host, build and run proxy (like ResNet proxy setup)."""
    log("Step c: Building and running proxy...")

    # Copy proxy source first
    proxy_source = "proxy/proxy.c"
    if not os.path.exists(proxy_source):
        log(f"ERROR: Proxy source not found: {proxy_source}")
        sys.exit(1)

    scp_result = subprocess.run([
        "scp", "-o", "StrictHostKeyChecking=no",
        proxy_source, f"{farm_host}:~/aiedbg_proxy.c"
    ], capture_output=True)

    if scp_result.returncode != 0:
        log(f"ERROR: Failed to copy proxy source")
        sys.exit(1)

    # SSH and build/run proxy
    ssh_cmd = f"ssh -o StrictHostKeyChecking=no {farm_host}"
    proxy_session = pexpect.spawn(ssh_cmd, timeout=30)

    # Wait for shell prompt
    proxy_session.expect([r'\$', r'#', r'>', pexpect.TIMEOUT])

    # Clean up any existing proxy
    proxy_session.sendline("pkill -f aiedbg-tcp-forward 2>/dev/null || true")
    proxy_session.expect([r'\$', r'#', r'>'])

    # Build proxy (like ResNet: gcc -o ./proxy /home/huaj/proxy.c)
    log("Building proxy...")
    proxy_session.sendline("gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c")
    proxy_session.expect([r'\$', r'#', r'>'])

    # Check if build succeeded
    proxy_session.sendline("ls -la ~/aiedbg-tcp-forward")
    index = proxy_session.expect([r'aiedbg-tcp-forward', pexpect.TIMEOUT])
    if index == 1:
        log("ERROR: Proxy build failed")
        sys.exit(1)

    proxy_session.expect([r'\$', r'#', r'>'])

    # Run proxy directly (like ResNet: ./proxy)
    log("Starting proxy: 15555 -> 10.10.70.10:5555")
    log("Proxy will run in foreground - press Ctrl+C to stop proxy when done")
    log("")
    log("After proxy starts, run these commands in another terminal:")
    log("  export AIEDBG_PROXY_HOST=" + FARM_HOST)
    log("  export AIEDBG_PROXY_PORT=15555")
    log("  aiedbg-deploy --board " + BOARD_NAME)
    log("")
    log("Verify success by checking com0 console for:")
    log("  Board IP: 10.10.70.1 (or .10)")
    log("  TCP echo server started @ port 7")
    log("")
    log("Then test aiedbg commands:")
    log("  python3 -m aiedbg --json tile list")
    log("")
    log("Starting proxy now...")

    # Run proxy in foreground (like ResNet)
    proxy_session.sendline("~/aiedbg-tcp-forward 15555 10.10.70.10 5555")

    # Proxy will run in foreground, so script ends here like ResNet
    log("Proxy running - use Ctrl+C in proxy session to stop")

    # Keep session alive so user can see proxy output
    try:
        while True:
            proxy_session.expect([r'WILL_NEVER_MATCH'], timeout=1)
    except:
        pass

    log("Proxy running successfully")
    return proxy_session

def main():
    global BOARD_NAME, FARM_HOST

    parser = argparse.ArgumentParser(description="AIE Debug Proxy Setup (ResNet Flow)")
    parser.add_argument("--board", required=True, help="Board name (e.g., vek280-4)")
    args = parser.parse_args()

    BOARD_NAME = args.board

    print(f"=== AIE Debug Proxy Setup - ResNet Flow ===")
    print(f"Board: {BOARD_NAME}")

    try:
        # Step a: Resolve farm host for board
        FARM_HOST = step_a_resolve_farm_host(BOARD_NAME)

        # Step b: Monitor com0 console
        step_b_monitor_com0(FARM_HOST)

        # Step c: Build and run proxy (script ends here)
        step_c_build_run_proxy(FARM_HOST)

    except KeyboardInterrupt:
        log("Setup interrupted by user")
        sys.exit(1)
    except Exception as e:
        log(f"Setup failed: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()