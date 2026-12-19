#!/usr/bin/env python3
"""Run solo-baton from a clone of the repository, without installing it: python3 scripts/baton.py --help"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from solo_baton.baton import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main() or 0)
