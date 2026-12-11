"""Compatibility entry point: `python -m coolpyterm.cpt` (the 0.2.x launch command)."""
import sys

from .app import main

if __name__ == "__main__":
    sys.exit(main())
