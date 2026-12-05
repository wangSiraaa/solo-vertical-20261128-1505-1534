#!/usr/bin/env python3
"""Convenience entry point: python3 main.py demo|query|late|...

Equivalent to ``python3 -m renovote.cli`` when run from the repository root.
"""
import sys

from renovote.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
