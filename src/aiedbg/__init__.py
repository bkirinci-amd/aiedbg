"""AIEdbg package: TCP CLI (`__main__.py`), protocol client (`baremetal.py`), tile/core helpers.

Install exposes ``aiedbg`` and ``aiedbg-deploy`` (full deploy in README; ``--customer-only`` in docs/deploy/build-from-source.md section 2).
Overview: README.md · docs/aie-debug-framework/README.md

Programmatic usage::

    from aiedbg import api
    result = api.scan_cores(target="baremetal://10.10.70.10")
    print(result.to_dict())
"""

__version__ = "0.2.0"

from aiedbg import api as api  # noqa: F401 — public re-export
