#!/usr/bin/env python3
"""Complete AIE Debug Setup with Full Transparency.

Automates proxy setup and debug server deployment for AIE debugging.
Shows all commands and output so users can see exactly what's happening.

Usage: aiedbg-setup --board vek280-4
"""

import argparse
import socket
import subprocess
import sys
import os
import time

try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Install with: pip install 'aiedbg[attach]'")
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


_ENV_FILE = os.path.expanduser("~/.aiedbg_env")


def _write_env_file(farm_host, port=3121):
    """Write a sourceable shell file and emit export to stdout for eval."""
    target = f"xsdb://{farm_host}:{port}"
    with open(_ENV_FILE, "w") as f:
        f.write(f"export AIEDBG_TARGET={target}\n")
    os.environ["AIEDBG_TARGET"] = target
    # stdout: consumed by eval $(aiedbg-setup ...)
    print(f"export AIEDBG_TARGET={target}")
    # stderr: visible to user
    _info(f"AIEDBG_TARGET={target}")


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


def _setup_xsdb_mode(farm_host):
    """Initialise JTAG on farm host for XSDB backend access.

    Assumes hw_server is already running and reachable.
    This function uses systest/xsdb ``conn`` to ensure the JTAG chain
    is initialised, then prints usage instructions.
    """

    # ------------------------------------------------------------------
    # Step 1: SSH → systest-client → xsdb → conn  (initialise JTAG)
    # ------------------------------------------------------------------
    print_step("Connecting to farm host → systest-client → xsdb")
    try:
        systest_session = create_verbose_ssh_session(
            farm_host, "Connecting to farm host for JTAG initialisation"
        )
        systest_session.expect([r'\$', r'#', r'>', pexpect.TIMEOUT])

        systest_session.sendline("/opt/systest/common/bin/systest-client")
        systest_session.expect([r'Systest#', pexpect.TIMEOUT], timeout=30)

        systest_session.sendline("xsdb")
        systest_session.expect([r'xsdb%', pexpect.TIMEOUT], timeout=20)

        systest_session.sendline("conn")
        systest_session.expect([r'xsdb%', pexpect.TIMEOUT], timeout=30)
        _info("XSDB connected to internal hw_server (JTAG initialised)")

        # Exit xsdb back to Systest# — we only needed conn to bring JTAG up
        systest_session.sendline("exit")
        systest_session.expect([r'Systest#', pexpect.TIMEOUT], timeout=10)
    except Exception as e:
        _info(f"\nERROR: Failed to initialise JTAG via systest/xsdb: {e}")
        sys.exit(1)

    # ------------------------------------------------------------------
    # Step 2: Set AIEDBG_TARGET and print usage
    # ------------------------------------------------------------------
    _write_env_file(farm_host, port=3121)

    _info(f"\nJTAG initialised on {farm_host}")
    _info("=" * 50)
    _info(f"Use:    aiedbg --json scan cores")

    return systest_session


def main():
    parser = argparse.ArgumentParser(description="Debug setup: proxy + debug server + network verification")
    parser.add_argument("--board", default=None, help="Board name (e.g., vek280-4, vek385-12)")
    parser.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help="SSH host running systest-client (alternative to --board). "
             "Skips cluster-ping; board name is parsed from systest-client prompt by aiedbg-deploy. "
             "Mutually exclusive with --board.",
    )
    parser.add_argument(
        "--mode",
        choices=["elf", "xsdb"],
        default="elf",
        help="Setup mode: 'elf' (default) deploys debug ELF + proxy; "
             "'xsdb' starts hw_server on farm host for direct xsdb:// access.",
    )
    args = parser.parse_args()

    if args.host and args.board:
        parser.error("--host and --board are mutually exclusive.")
    if not args.host and not args.board:
        parser.error("one of --board or --host is required.")

    host_mode = bool(args.host)
    board_name = args.board or ""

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
    # MODE BRANCH: xsdb mode skips steps 2-5
    # ===================================================================
    if args.mode == "xsdb":
        _setup_xsdb_mode(farm_host)
        return

    # ===================================================================
    # STEP 2: Console Monitoring Setup (elf mode only)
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

    proxy_source = "proxy/proxy.c"
    if not os.path.exists(proxy_source):
        _info(f" ERROR: Proxy source not found: {proxy_source}")
        _info("Make sure you're running from the aiedbg repository root")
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
        _info("\nELF deploy failed. Falling back to xsdb mode...")
        _write_env_file(farm_host, port=3121)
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
    test_cmd = ["python3", "-m", "aiedbg", "--json", "tile", "list"]
    try:
        result = subprocess.run(test_cmd, env=test_env, capture_output=True, text=True, timeout=15)

        if result.returncode == 0:
            _info("Connection successful")

    except subprocess.TimeoutExpired:
        pass
    except Exception as e:
        pass


if __name__ == "__main__":
    main()