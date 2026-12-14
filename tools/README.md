# tools/

Developer and lab-operations scripts. Nothing here is packaged into the wheel and
nothing here is a test — these are run by hand.

| Script | Purpose |
|--------|---------|
| `hw_server_connect.py` | Probe a remote Vitis `hw_server` over `xsdb`; optionally read an address. Use when JTAG connectivity itself is in doubt. |
| `xsdb_py_worker.py` | Long-lived Vitis-Python worker (also at `src/aiedbg/transport/xsdb_py_worker.py`). Used by `XsdbPyClient`; not run by hand. |
| `xsdb_switch_probe.py` | Read and decode one tile's stream-switch block via the persistent xsdb Python session. |
| `routing_stub.py` | Swap `routingprovenancemap.json` for an empty stub so the debug UI must reconstruct routing from live switch registers, then restore it. Exercises the Static/Dynamic toggle. |
| `publish_release_elf.sh` | Publish a prebuilt debug-server ELF to the release location. |

Both Python scripts import `aiedbg`, so run them from an environment where the
package is installed (or with `PYTHONPATH=src`).
