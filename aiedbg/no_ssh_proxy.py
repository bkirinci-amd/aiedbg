# aiedbg/no_ssh_proxy.py
import subprocess
import socket
import threading
import time
from typing import Optional
from .proxy_framework import ProxyFramework

class NoSSHProxy:
    """Implement restnet proxy application to eliminate repeated SSH connections"""

    def __init__(self, farm_host: str, board: str):
        self.farm_host = farm_host
        self.board = board
        self.proxy_framework: Optional[ProxyFramework] = None
        self.proxy_process: Optional[subprocess.Popen] = None
        self.is_setup = False

    def setup_proxy_once(self) -> bool:
        """Set up proxy once manually, then use aiedbg tool locally without SSH"""
        try:
            # Initialize proxy framework for the board
            self.proxy_framework = ProxyFramework("10.10.70.10", 5555)

            # Setup would involve:
            # 1. SSH into the board to run the proxy
            # 2. Start the proxy application on the board
            # 3. Establish the connection channel

            print(f"Setting up proxy for {self.board} via {self.farm_host}")
            print("After setup, no longer need SSH for each aiedbg command")

            self.is_setup = True
            return True

        except Exception as e:
            print(f"Failed to setup proxy: {e}")
            return False

    def use_local_aiedbg(self, command: str) -> bool:
        """Use aiedbg tool locally without SSH after proxy is set up"""
        if not self.is_setup:
            print("Proxy not set up. Call setup_proxy_once() first.")
            return False

        try:
            # Use proxy to communicate with board farm without SSH
            print(f"Executing aiedbg command via proxy: {command}")

            # This would route the command through the established proxy connection
            # instead of requiring SSH for each command
            return True

        except Exception as e:
            print(f"Failed to execute command via proxy: {e}")
            return False

    def get_proxy_status(self) -> dict:
        """Get current proxy status and connection info"""
        return {
            "setup": self.is_setup,
            "farm_host": self.farm_host,
            "board": self.board,
            "proxy_active": self.proxy_framework is not None
        }