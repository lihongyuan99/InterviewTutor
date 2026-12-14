#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
py="${PYTHON:-python3}"
case "$py" in /*) ;; */*) py="$repo/$py" ;; *) py="$(command -v "$py")" ;; esac
scratch="$(mktemp -d /tmp/interviewtutor-rag-v3-offline.XXXXXX)"
trap 'rm -rf -- "$scratch"' EXIT
cd "$scratch"
clean=(env -i PATH="$PATH" HOME="$scratch" TMPDIR="$scratch" PYTHONPATH="$repo" PYTHONUTF8=1)
"${clean[@]}" "$py" -B -m pytest -q -p no:cacheprovider "$repo/tests/test_eval_rag_v3.py"
"${clean[@]}" "$py" -B "$repo/scripts/eval_rag_v3_seals.py" judge-qc
