#!/usr/bin/env python3
"""AIE Debug Setup - Simplified Single-Mode Setup.

Automates proxy setup and debug server deployment for AIE debugging.
Uses proper hw_server configuration (hw_server -stcp:0.0.0.0:3121) via aiedbg-deploy.
Shows all commands and output so users can see exactly what's happening.

Usage: aiedbg-setup --board vek280-4

Note: For XSDB-only access, simply set environment variables manually:
  export AIEDBG_TARGET=xsdb://farm_host:3121
  source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
"""


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import socket
import subprocess
import sys
import os
import time

try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Reinstall aiedbg: pip install --user .")
    sys.exit(1)


def _info(msg=""):
    """Print informational output to stderr (keeps stdout clean for eval)."""
    print(msg, file=sys.stderr)


def print_step(description):
    """Print formatted step header"""
    _info(f"\n{description}")


def run_command_verbose(cmd, description, check=True, timeout=None):
    """Run command and show both command and output to user"""
    _info(f"\n>>> {description}")
    _info(f"Running: {' '.join(cmd) if isinstance(cmd, list) else cmd}")
    _info("-" * 40)

    try:
        if timeout:
            result = subprocess.run(cmd, text=True, timeout=timeout)
        else:
            result = subprocess.run(cmd, text=True)

        if check and result.returncode != 0:
            _info(f"ERROR: Command failed with return code {result.returncode}")
            return result

        _info(f"Command completed successfully (return code: {result.returncode})")
        return result

    except subprocess.TimeoutExpired:
        _info(f"ERROR: Command timed out after {timeout} seconds")
        raise
    except Exception as e:
        _info(f"ERROR: Command failed: {e}")
        raise


def create_verbose_ssh_session(host, description):
    """Create SSH session"""
    _info(f"{description}")

    ssh_cmd = f"ssh -o StrictHostKeyChecking=no {host}"
    session = pexpect.spawn(ssh_cmd, timeout=30)

    return session


def _print_success_info(farm_host, device_type=None):
    """Print environment setup information after successful deployment."""
    _info("\nSETUP COMPLETE!")
    _info("=" * 50)
    _info("Environment configured for TCP debugging via proxy:")
    _info(f"  AIEDBG_PROXY_HOST={farm_host}")
    _info("  AIEDBG_PROXY_PORT=15555")
    _info("\nUsage:")
    device_example = device_type or "<device_type>"
    _info(f"  aiedbg --json -d {device_example} scan cores")
    _info(f"  aiedbg --json -d {device_example} tile list")
    _info("\nFor XSDB access (if needed):")
    _info(f"  export AIEDBG_TARGET=xsdb://{farm_host}:3121")
    _info("  source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh")


def _test_tcp_connection(host, port, timeout=5):
    """Test TCP connectivity to host:port. Returns True if reachable."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, port))
        sock.close()
        return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False




def main():
    parser = argparse.ArgumentParser(description="AIE debug setup: proxy + debug server deployment with proper hw_server configuration")
    parser.add_argument("--board", default=None, help="Board name (e.g., vek280-4, vek385-12)")
    parser.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help="SSH host running systest-client (alternative to --board). "
             "Skips cluster-ping; board name is parsed from systest-client prompt by aiedbg-deploy. "
             "Mutually exclusive with --board.",
    )
    args = parser.parse_args()

    if args.host and args.board:
        parser.error("--host and --board are mutually exclusive.")
    if not args.host and not args.board:
        parser.error("one of --board or --host is required.")

    host_mode = bool(args.host)
    board_name = args.board or ""

    # Extract device type for aiedbg commands (e.g., "vek280-4" -> "vek280")
    device_type = None
    if board_name:
        device_type = board_name.split('-')[0] if '-' in board_name else board_name
    elif host_mode:
        # For host mode, default to vek280 (most common) - user can override if needed
        device_type = "vek280"

    if host_mode:
        _info(f"\nAIE DEBUG SETUP - Host: {args.host}")
    else:
        _info(f"\nAIE DEBUG SETUP - Board: {board_name}")
    _info('='*50)

    # ===================================================================
    # STEP 1: Board Resolution
    # ===================================================================
    if host_mode:
        farm_host = args.host.strip()
        print_step("Using --host as farm host (skipping cluster-ping)")
        _info(f"Farm host: {farm_host}")
    else:
        print_step("Resolving Farm Host")

        # Extract board type from board name (e.g., "vek385-2" -> "vek385")
        board_type = board_name.split('-')[0] if '-' in board_name else board_name
        cluster_cmd = ["/proj/systest/bin/cluster-ping", board_type]
        _info(f"Looking up farm host for board '{board_name}'...")
        _info(f"Running: {' '.join(cluster_cmd)}")

        try:
            _info(f"Executing cluster-ping for board type '{board_type}'...")
            result = subprocess.run(cluster_cmd, capture_output=True, text=True, timeout=60)
            _info(f"cluster-ping completed with return code: {result.returncode}")

            farm_host = None
            _info(f"Searching for '{board_name}' in cluster-ping output...")
            for line in result.stdout.splitlines():
                if line.strip().startswith(board_name):
                    parts = line.strip().split()
                    if len(parts) >= 2:
                        farm_host = parts[1]
                        _info(f"Found match: {line.strip()}")
                        break

            if not farm_host:
                _info(f"ERROR: Board {board_name} not found")
                _info("Available boards:")
                for line in result.stdout.splitlines():
                    if board_type in line:
                        _info(f"  {line.strip()}")
                sys.exit(1)

            _info(f"Found board {board_name} on farm host: {farm_host}")

        except Exception as e:
            _info(f"\n ERROR: Failed to resolve farm host: {e}")
            sys.exit(1)

    # ===================================================================
    # STEP 2: Console Monitoring Setup
    # ===================================================================
    print_step("Setting up Console Monitoring (COM0)")


    try:
        com0_session = create_verbose_ssh_session(farm_host, "Connecting to farm host for COM0 monitoring")

        com0_session.expect([r'\$', r'#', r'>', pexpect.TIMEOUT])

        com0_session.sendline("/opt/systest/common/bin/systest-client")
        com0_session.expect([r'Systest#', pexpect.TIMEOUT], timeout=10)

        com0_session.sendline("connect com0")
        com0_session.expect([r'Systest#', pexpect.TIMEOUT])

        _info("COM0 console monitoring established")

    except Exception as e:
        _info(f"\n ERROR: Failed to setup COM0 monitoring: {e}")
        sys.exit(1)

    # ===================================================================
    # STEP 3: Proxy Building & Deployment
    # ===================================================================
    print_step("Building and Deploying TCP Proxy")

    # Ships inside the package, so this resolves from an install as well as a
    # checkout and no longer depends on the caller's working directory.
    proxy_source = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "proxy", "proxy.c")
    if not os.path.exists(proxy_source):
        _info(f" ERROR: Proxy source not found: {proxy_source}")
        _info("Reinstall aiedbg — the packaged proxy source is missing")
        sys.exit(1)


    # Copy proxy source
    _info("Copying proxy source to farm host...")
    copy_cmd = ["scp", "-o", "StrictHostKeyChecking=no", proxy_source, f"{farm_host}:~/aiedbg_proxy.c"]
    result = subprocess.run(copy_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        _info("ERROR: Failed to copy proxy source")
        sys.exit(1)

    # Build and start proxy
    _info("Setting up TCP proxy...")
    try:
        proxy_session = create_verbose_ssh_session(farm_host, "Connecting to farm host for proxy setup")

        proxy_session.expect([r'\$', r'#', r'>', pexpect.TIMEOUT])

        proxy_session.sendline("pkill -f aiedbg-tcp-forward 2>/dev/null || true")
        proxy_session.expect([r'\$', r'#', r'>'])

        proxy_session.sendline("gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c")
        proxy_session.expect([r'\$', r'#', r'>'])

        proxy_session.sendline("~/aiedbg-tcp-forward 15555 10.10.70.10 5555 &")
        proxy_session.expect([r'\$', r'#', r'>'])

        time.sleep(2)

        proxy_session.sendline("nc -z localhost 15555 && echo 'Proxy OK' || echo 'Proxy FAILED'")
        index = proxy_session.expect([r'Proxy OK', r'Proxy FAILED', pexpect.TIMEOUT])

        if index != 0:
            _info("ERROR: Proxy failed to start")
            sys.exit(1)

        proxy_session.expect([r'\$', r'#', r'>'])
        _info("TCP proxy started successfully")

    except Exception as e:
        _info(f"\n ERROR: Failed to setup proxy: {e}")
        sys.exit(1)

    # ===================================================================
    # STEP 4: Debug Server Deployment
    # ===================================================================
    print_step("Deploying Debug Server to Board")

    env = os.environ.copy()
    env['AIEDBG_PROXY_HOST'] = farm_host
    env['AIEDBG_PROXY_PORT'] = '15555'


    if host_mode:
        deploy_cmd = ["aiedbg-deploy", "--host", args.host.strip()]
    else:
        deploy_cmd = ["aiedbg-deploy", "--board", board_name]
    _info("Deploying debug server (this may take several minutes)...")

    deploy_failed = False
    try:
        result = subprocess.run(deploy_cmd, env=env, text=True, timeout=300)

        if result.returncode != 0:
            _info(f"\n ERROR: Deploy failed with return code {result.returncode}")
            deploy_failed = True

    except subprocess.TimeoutExpired:
        _info(f"\n ERROR: Deploy timed out after 300 seconds")
        deploy_failed = True
    except Exception as e:
        _info(f"\n ERROR: Deploy failed: {e}")
        deploy_failed = True

    if deploy_failed:
        _info("\nELF deploy failed. For XSDB access, set up your environment manually:")
        _info(f"  export AIEDBG_TARGET=xsdb://{farm_host}:3121")
        _info("  source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh")
        device_example = device_type or "<device_type>"
        _info(f"  aiedbg --json -d {device_example} scan cores")
        _info("\nNote: aiedbg-deploy automatically sets up proper hw_server configuration")
        sys.exit(1)

    # ===================================================================
    # STEP 5: Network Verification
    # ===================================================================
    print_step("Monitoring Console for Network Setup")

    _info("Monitoring console for network setup...")

    try:
        start_time = time.time()
        network_ready = False

        while time.time() - start_time < 20:
            try:
                com0_session.expect([r'.+'], timeout=1)
                if isinstance(com0_session.after, bytes):
                    output = com0_session.after.decode('utf-8', errors='ignore').strip()
                    if output and any(msg in output for msg in ["Board IP:", "TCP echo server", "binary debug: connection accepted", "state->file_size"]):
                        _info(output)
                        if "TCP echo server started" in output or "binary debug: connection accepted" in output:
                            network_ready = True
                            break
            except pexpect.TIMEOUT:
                continue
            except:
                break

        _info()
        if network_ready:
            _info(" Network setup complete")
        else:
            _info(" Network status unclear, proceeding to test connection...")

    except KeyboardInterrupt:
        _info("\n\nSetup interrupted by user.")
        return

    # ===================================================================
    # STEP 6: Connection Check
    # ===================================================================
    print_step("Testing Connection")

    # Set up environment for testing
    test_env = os.environ.copy()
    test_env['AIEDBG_PROXY_HOST'] = farm_host
    test_env['AIEDBG_PROXY_PORT'] = '15555'

    # Final connection test - only show success if aiedbg command works
    # Include device type for proper aiedbg operation
    if device_type:
        test_cmd = ["python3", "-m", "aiedbg", "--json", "-d", device_type, "tile", "list"]
    else:
        test_cmd = ["python3", "-m", "aiedbg", "--json", "tile", "list"]
    try:
        result = subprocess.run(test_cmd, env=test_env, capture_output=True, text=True, timeout=15)

        if result.returncode == 0:
            _info("Connection successful")
            _print_success_info(farm_host, device_type)
        else:
            _info("Connection test failed, but deployment may still be functional")

    except subprocess.TimeoutExpired:
        _info("Connection test timed out, but deployment may still be functional")
    except Exception as e:
        _info(f"Connection test error: {e}, but deployment may still be functional")


if __name__ == "__main__":
    main()