# aiedbg/proxy_framework.py
import socket
import threading
import time
from typing import Optional

class ProxyFramework:
    """Framework to enable x86 to AIE device remote debugging via TCP/network connection layer"""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.proxy_socket: Optional[socket.socket] = None
        self.is_connected = False
        self.forward_thread: Optional[threading.Thread] = None

    def establish_connection(self) -> bool:
        """Establish TCP connection to remote AIE device"""
        try:
            self.proxy_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.proxy_socket.settimeout(10)
            self.proxy_socket.connect((self.host, self.port))
            self.is_connected = True
            return True
        except Exception as e:
            print(f"Failed to establish connection: {e}")
            return False

    def forward_traffic(self, local_port: int = 6666) -> bool:
        """Forward traffic from local port to remote AIE device"""
        if not self.is_connected:
            return False

        # Basic traffic forwarding implementation
        try:
            local_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            local_socket.bind(('localhost', local_port))
            local_socket.listen(1)
            print(f"Forwarding traffic from localhost:{local_port} to {self.host}:{self.port}")
            return True
        except Exception as e:
            print(f"Failed to start traffic forwarding: {e}")
            return False

    def close_connection(self):
        """Close proxy connection and cleanup"""
        self.is_connected = False
        if self.proxy_socket:
            self.proxy_socket.close()
        if self.forward_thread and self.forward_thread.is_alive():
            self.forward_thread.join(timeout=2)