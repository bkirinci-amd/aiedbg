#!/usr/bin/env python3
"""Compatibility shim — worker lives in the installed package."""

from aiedbg.transport.xsdb_py_worker import main

if __name__ == "__main__":
    raise SystemExit(main())
