"""aiedbg-deploy console script entry point.

This module provides the main entry point for the aiedbg-deploy console script,
which wraps the lab_deploy_cli.py script for easier deployment workflows.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    """Entry point for aiedbg-deploy console script."""
    # Find the scripts directory relative to this module
    aiedbg_dir = Path(__file__).parent
    repo_root = aiedbg_dir.parent
    lab_deploy_script = repo_root / "scripts" / "lab_deploy_cli.py"

    if not lab_deploy_script.exists():
        print(
            f"aiedbg-deploy: lab deployment script not found at {lab_deploy_script}",
            file=sys.stderr
        )
        print(
            "This script requires the full aiedbg package with scripts/ directory.",
            file=sys.stderr
        )
        return 2

    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "lab_deploy_cli", lab_deploy_script
        )
        if spec is None or spec.loader is None:
            print("aiedbg-deploy: could not load lab_deploy_cli.py", file=sys.stderr)
            return 2
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return int(mod.main())
    except ImportError as e:
        print(f"aiedbg-deploy: failed to load lab deployment script: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"aiedbg-deploy: deployment failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())