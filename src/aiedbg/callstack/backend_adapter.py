from typing import Optional
from aiedbg.transport.baremetal import read_reg as tcp_read_reg, read_mem as tcp_read_mem
from aiedbg.transport.xsdb import XsdbBackend


class BackendAdapter:
    """Unified interface for TCP and XSDB register access."""

    def __init__(self, backend_type: str, host: str, port: int, device_type: str):
        self.backend_type = backend_type.lower()
        self.host = host
        self.port = port
        self.device_type = device_type

        # Initialize with proper typing
        self._xsdb_backend: Optional[XsdbBackend] = None

        if self.backend_type == 'xsdb':
            self._xsdb_backend = XsdbBackend(host, port, device_type=device_type)
        elif self.backend_type in ['tcp', 'baremetal']:
            self._xsdb_backend = None
        else:
            raise ValueError(f"Unsupported backend type: {backend_type}")

    def read_reg(self, col: int, row: int, addr: int) -> int:
        """Read register using appropriate backend."""
        if self.backend_type in ['tcp', 'baremetal']:
            return tcp_read_reg(self.host, self.port, col, row, addr)
        elif self.backend_type == 'xsdb':
            assert self._xsdb_backend is not None, "XSDB backend not properly initialized"
            return self._xsdb_backend.read_reg(col, row, addr)
        else:
            raise NotImplementedError(f"Backend {self.backend_type} not implemented")

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> list[int]:
        """Read memory using appropriate backend."""
        if self.backend_type in ['tcp', 'baremetal']:
            return tcp_read_mem(self.host, self.port, col, row, addr, nwords)
        elif self.backend_type == 'xsdb':
            assert self._xsdb_backend is not None, "XSDB backend not properly initialized"
            return self._xsdb_backend.read_mem(col, row, addr, nwords)
        else:
            raise NotImplementedError(f"Backend {self.backend_type} not implemented")