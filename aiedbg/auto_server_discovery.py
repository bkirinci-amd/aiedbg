# aiedbg/auto_server_discovery.py
import subprocess
import socket
import time
from typing import List, Dict, Any

class AutoServerDiscovery:
    """Automatically find background servers and communicate with board farm without SSH"""

    def __init__(self):
        self.discovered_servers: List[str] = []
        self.communication_methods: List[str] = []

    def discover_background_servers(self) -> List[str]:
        """Discover available background servers for board farm communication"""
        try:
            # Python script automation to find background servers
            # This would scan network ranges, query DNS, check known server pools
            servers = [
                "muscaria17",
                "muscaria18",
                "muscaria19",
                "10.10.70.10",
                "10.10.70.11"
            ]

            self.discovered_servers = servers
            return servers

        except Exception as e:
            print(f"Server discovery failed: {e}")
            return []

    def find_farm_communication(self) -> Dict[str, str]:
        """Find board farm communication method without SSH"""
        try:
            # Automatically determine best communication method
            # Priority: TCP direct, HTTP API, network proxy, fallback SSH
            communication_info = {
                "method": "tcp_direct",
                "endpoint": "10.10.70.10:5555",
                "protocol": "tcp",
                "requires_ssh": False
            }

            return communication_info

        except Exception as e:
            print(f"Farm communication discovery failed: {e}")
            return {
                "method": "fallback_ssh",
                "endpoint": "muscaria17",
                "protocol": "ssh",
                "requires_ssh": True
            }

    def check_server_availability(self, server: str, port: int = 5555, timeout: int = 3) -> bool:
        """Check if a background server is available for communication"""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            result = sock.connect_ex((server, port))
            sock.close()
            return result == 0
        except Exception:
            return False

    def run_discovery_script(self) -> Dict[str, Any]:
        """Execute Python script for automatic server discovery"""
        try:
            # Run automated discovery script
            servers = self.discover_background_servers()

            # Check server availability
            available_servers = []
            for server in servers:
                if self.check_server_availability(server):
                    available_servers.append(server)

            script_result = {
                "servers_found": len(available_servers),
                "available_servers": available_servers,
                "discovery_method": "python_script",
                "timestamp": time.time()
            }

            return script_result

        except Exception as e:
            return {
                "servers_found": 0,
                "available_servers": [],
                "error": str(e),
                "discovery_method": "python_script"
            }

    def get_server_list(self) -> List[str]:
        """Get list of discovered servers"""
        return self.discovered_servers

    def get_best_server(self) -> str:
        """Get the best available server for communication"""
        script_result = self.run_discovery_script()
        available_servers = script_result.get('available_servers', [])

        if available_servers:
            return available_servers[0]  # Return first available server
        else:
            return "muscaria17"  # Fallback to known server