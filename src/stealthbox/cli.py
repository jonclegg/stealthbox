"""`python -m stealthbox.cli` and the `stealthbox-client` entry point."""

import sys

from stealthbox.client import main

if __name__ == "__main__":
    sys.exit(main())
