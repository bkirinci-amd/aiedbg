#!/usr/bin/env python3
"""Complete AIE Debug Setup with Full Transparency.

Automates proxy setup and debug server deployment for AIE debugging.
Shows all commands and output so users can see exactly what's happening.

Usage: aiedbg-setup --board vek280-4
"""

import argparse
import subprocess
import sys
import os
import time

try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Install with: pip install 'aiedbg[attach]'")
    sys.exit(1)


def print_step(description):
    """Print formatted step header"""
    print(f"\n{description}")


def run_command_verbose(cmd, description, check=True, timeout=None):
    """Run command and show both command and output to user"""
    print(f"\n>>> {description}")
    print(f"Running: {' '.join(cmd) if isinstance(cmd, list) else cmd}")
    print("-" * 40)

    try:
        if timeout:
            result = subprocess.run(cmd, text=True, timeout=timeout)
        else:
            result = subprocess.run(cmd, text=True)

        if check and result.returncode != 0:
            print(f"ERROR: Command failed with return code {result.returncode}")
            return result

        print(f"Command completed successfully (return code: {result.returncode})")
        return result

    except subprocess.TimeoutExpired:
        print(f"ERROR: Command timed out after {timeout} seconds")
        raise
    except Exception as e:
        print(f"ERROR: Command failed: {e}")
        raise


def create_verbose_ssh_session(host, description):
    """Create SSH session"""
    print(f"{description}")

    ssh_cmd = f"ssh -o StrictHostKeyChecking=no {host}"
    session = pexpect.spawn(ssh_cmd, timeout=30)

    return session


def main():
    parser = argparse.ArgumentParser(description="Debug setup: proxy + debug server + network verification")
    parser.add_argument("--board", default=None, help="Board name (e.g., vek280-4)")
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

    if host_mode:
        print(f"\nAIE DEBUG SETUP - Host: {args.host}")
    else:
        print(f"\nAIE DEBUG SETUP - Board: {board_name}")
    print('='*50)

    # ===================================================================
    # STEP 1: Board Resolution
    # ===================================================================
    if host_mode:
        farm_host = args.host.strip()
        print_step("Using --host as farm host (skipping cluster-ping)")
        print(f"Farm host: {farm_host}")
    else:
        print_step("Resolving Farm Host")

        cluster_cmd = ["/proj/systest/bin/cluster-ping", "vek280"]
        print(f"Looking up farm host for board '{board_name}'...")

        try:
            result = subprocess.run(cluster_cmd, capture_output=True, text=True, timeout=60)

            farm_host = None
            for line in result.stdout.splitlines():
                if line.strip().startswith(board_name):
                    parts = line.strip().split()
                    if len(parts) >= 2:
                        farm_host = parts[1]
                        break

            if not farm_host:
                print(f"ERROR: Board {board_name} not found")
                sys.exit(1)

            print(f"Found board {board_name} on farm host: {farm_host}")

        except Exception as e:
            print(f"\n ERROR: Failed to resolve farm host: {e}")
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

        print("COM0 console monitoring established")

    except Exception as e:
        print(f"\n ERROR: Failed to setup COM0 monitoring: {e}")
        sys.exit(1)

    # ===================================================================
    # STEP 3: Proxy Building & Deployment
    # ===================================================================
    print_step("Building and Deploying TCP Proxy")

    proxy_source = "proxy/proxy.c"
    if not os.path.exists(proxy_source):
        print(f" ERROR: Proxy source not found: {proxy_source}")
        print("Make sure you're running from the aiedbg repository root")
        sys.exit(1)


    # Copy proxy source
    print("Copying proxy source to farm host...")
    copy_cmd = ["scp", "-o", "StrictHostKeyChecking=no", proxy_source, f"{farm_host}:~/aiedbg_proxy.c"]
    result = subprocess.run(copy_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print("ERROR: Failed to copy proxy source")
        sys.exit(1)

    # Build and start proxy
    print("Setting up TCP proxy...")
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
            print("ERROR: Proxy failed to start")
            sys.exit(1)

        proxy_session.expect([r'\$', r'#', r'>'])
        print("TCP proxy started successfully")

    except Exception as e:
        print(f"\n ERROR: Failed to setup proxy: {e}")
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
    print("Deploying debug server (this may take several minutes)...")

    try:
        result = subprocess.run(deploy_cmd, env=env, text=True, timeout=300)

        if result.returncode != 0:
            print(f"\n ERROR: Deploy failed with return code {result.returncode}")
            sys.exit(1)

    except subprocess.TimeoutExpired:
        print(f"\n ERROR: Deploy timed out after 300 seconds")
        sys.exit(1)
    except Exception as e:
        print(f"\n ERROR: Deploy failed: {e}")
        sys.exit(1)

    # ===================================================================
    # STEP 5: Network Verification
    # ===================================================================
    print_step("Monitoring Console for Network Setup")

    print("Monitoring console for network setup...")

    try:
        start_time = time.time()
        network_ready = False

        while time.time() - start_time < 20:
            try:
                com0_session.expect([r'.+'], timeout=1)
                if isinstance(com0_session.after, bytes):
                    output = com0_session.after.decode('utf-8', errors='ignore').strip()
                    if output and any(msg in output for msg in ["Board IP:", "TCP echo server", "binary debug: connection accepted", "state->file_size"]):
                        print(output)
                        if "TCP echo server started" in output or "binary debug: connection accepted" in output:
                            network_ready = True
                            break
            except pexpect.TIMEOUT:
                continue
            except:
                break

        print()
        if network_ready:
            print(" Network setup complete")
        else:
            print(" Network status unclear, proceeding to test connection...")

    except KeyboardInterrupt:
        print("\n\nSetup interrupted by user.")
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
    test_cmd = ["python3", "-m", "aiedbg", "--json", "tile", "list"]
    try:
        result = subprocess.run(test_cmd, env=test_env, capture_output=True, text=True, timeout=15)

        if result.returncode == 0:
            print("Connection successful")

    except subprocess.TimeoutExpired:
        pass
    except Exception as e:
        pass


if __name__ == "__main__":
    main()