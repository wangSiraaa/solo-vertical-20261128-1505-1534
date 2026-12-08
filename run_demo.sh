#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

echo "== Running classroom exit registry demo =="
python3 -m exit_registry.cli demo --out "$ROOT/output"

echo
echo "== Running unittest suite =="
python3 -m unittest discover -s "$ROOT/tests" -v
