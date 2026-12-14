"""AIE schedule debug UI, live diagnostics, MCP/LLM integration, producer adapters.

Modules import their siblings absolutely (``from aiedbg.debugui import aiediag``),
so a module is never loaded twice under two names.

The one exception is ``runners/``: the daemon launches those by absolute file
path (and ``hw_run_script`` may point at a producer repo's runner outside this
package), so they also work as plain scripts that rely on ``sys.path[0]``.

Entry points are the individual modules, e.g.::

    aiedbg-view <workdir>          # python3 -m aiedbg.debugui.schedule_view
    aiedbg-ui <workdir> --open     # python3 -m aiedbg.debugui.schedule_debug_server
"""
