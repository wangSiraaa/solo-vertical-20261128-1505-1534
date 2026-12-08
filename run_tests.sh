#!/usr/bin/env bash
# 一键：运行测试套件并重新生成全部演示报告。
set -euo pipefail
cd "$(dirname "$0")"

echo "== 1/2 运行 unittest 测试 =="
python3 -m unittest discover -s tests -t . -v

echo
echo "== 2/2 生成 demo 报告 =="
python3 -m forced_exit demo

echo
echo "完成：报告见 output/forced_exit_report.md"
