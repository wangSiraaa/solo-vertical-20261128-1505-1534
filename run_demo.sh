#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

python3 scripts/build_demo_package.py
python3 -m unittest discover -s tests
python3 -m clay_mold demo

echo "All demo steps completed. Open $ROOT/output/index.html"
