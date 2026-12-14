"""Wire protocols for reaching AIE hardware.

Backends with the same read/write surface:

- :mod:`aiedbg.transport.baremetal` — binary protocol v1.2 over TCP to a debug
  server ELF running on the board.
- :mod:`aiedbg.transport.xsdb` — JTAG via a Vitis ``hw_server``, driven by
  scripted ``xsdb``. Parsing of its ``mrd`` output lives in
  :mod:`aiedbg.transport.mrd_parser`.
- :mod:`aiedbg.transport.sim` — a running simulator's debug socket (``sim://``).
- :mod:`aiedbg.transport.replay` — a captured board state, read-only and
  offline (``replay://<run_dir>``).

This layer depends only on :mod:`aiedbg.device`; it does no interpretation of
register contents (see :mod:`aiedbg.decode`).
"""
