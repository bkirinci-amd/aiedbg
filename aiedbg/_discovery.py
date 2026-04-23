"""Simple auto-discovery functionality for aiedbg command.

This module provides basic automatic discovery of debug servers without manual configuration.
It keeps it simple - just implement what's needed for basic auto-discovery.
"""

from __future__ import annotations

import logging
import os
import socket


def find_best_server() -> str | None:
    """Simple auto-discovery - try common locations.

    Returns:
        Server address as "host:port" string, or None if none found
    """
    logger = logging.getLogger(__name__)

    # Check environment first
    proxy_host = os.environ.get('AIEDBG_PROXY_HOST', 'muscaria18')
    proxy_port = os.environ.get('AIEDBG_PROXY_PORT', '15555')

    # Try proxy first
    logger.debug(f"Trying proxy server: {proxy_host}:{proxy_port}")
    if _test_connection(proxy_host, int(proxy_port)):
        logger.info(f"Found proxy server: {proxy_host}:{proxy_port}")
        return f"{proxy_host}:{proxy_port}"

    # Try direct board
    logger.debug("Trying direct board connection: 10.10.70.10:5555")
    if _test_connection('10.10.70.10', 5555):
        logger.info("Found direct board connection: 10.10.70.10:5555")
        return "10.10.70.10:5555"

    logger.warning("No debug servers found")
    return None


def _test_connection(host: str, port: int) -> bool:
    """Test if host:port is reachable.

    Args:
        host: Host to test
        port: Port to test

    Returns:
        True if connection succeeds, False otherwise
    """
    logger = logging.getLogger(__name__)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        result = sock.connect_ex((host, port))
        sock.close()
        return result == 0
    except OSError as e:
        logger.debug(f"Connection test failed for {host}:{port}: {e}")
        return False
    except Exception as e:
        logger.warning(f"Unexpected error testing {host}:{port}: {e}")
        return False


def main() -> int:
    """Simple CLI entry point for auto-discovery tool."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="aiedbg-discover-auto",
        description="Simple auto-discovery - finds proxy first, then direct board.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose logging",
    )

    args = parser.parse_args()

    # Set up logging
    if args.verbose:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s: %(message)s")
    else:
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")

    server = find_best_server()
    if server:
        print(f"baremetal://{server}")
        return 0
    else:
        print("No debug servers found", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())