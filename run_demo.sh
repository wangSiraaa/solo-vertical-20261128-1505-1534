#!/usr/bin/env bash
# 一键运行：先跑内置保证自检（临时账套），再跑完整剧情演练（demo_workspace/）。
# 全部数据只写本机仓库目录，不访问网络。
set -euo pipefail
cd "$(dirname "$0")"

export PYTHONIOENCODING=utf-8
export PYTHONPATH="$(pwd)${PYTHONPATH:+:$PYTHONPATH}"

echo "########################################################################"
echo "#  学徒工坊 · 练习链领料账 —— 内置自检"
echo "########################################################################"
python3 -m workshop.cli selfcheck 2>&1 | tee selfcheck_transcript.txt

echo
echo "########################################################################"
echo "#  学徒工坊 · 断网半班两站同券只兑一次 —— 端到端剧情演练"
echo "########################################################################"
python3 -m workshop.demo 2>&1 | tee demo_transcript.txt

echo
echo "全部完成。演练账套在 demo_workspace/，完整记录见 demo_transcript.txt。"
