#!/usr/bin/env python3
"""便捷入口：等价于 python -m forced_exit。

示例：
    python main.py demo
    python main.py run switch_c1_compare
    python main.py scenarios
"""
import sys

from forced_exit.cli import main

if __name__ == "__main__":
    sys.exit(main())
