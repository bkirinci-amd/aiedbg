"""Board runners: program an ELF over SSH + JTAG and stream the console.

These are launched by the daemon as standalone scripts by absolute path, since
``hw_run_script`` in ``debug_ui_config.json`` may point at a runner in a
producer repo instead. That is why they import ``ssh_pexpect`` by bare name
rather than relatively — as a script, ``sys.path[0]`` is this directory.

Importing them as ``aiedbg.debugui.runners.<name>`` also works; the package
exists so the daemon can reach ``ssh_pexpect`` without a ``sys.path`` insert.
"""
