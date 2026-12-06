#!/usr/bin/env python3
"""便捷入口：python3 main.py [demo|batch|acceptance|convert]"""

import sys

from meal_vouchers.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["demo"]))
