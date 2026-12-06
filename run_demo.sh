#!/usr/bin/env bash
# 一键生成夹具并运行全流程演示，产出 output/ 下的中文实录与 JSON 报告
set -euo pipefail
cd "$(dirname "$0")"
python3 scripts/build_fixtures.py
python3 -m meal_vouchers.cli demo
