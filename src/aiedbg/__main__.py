"""Entry point for ``python -m aiedbg``; the implementation is aiedbg.cli.main."""

import sys

from aiedbg.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
