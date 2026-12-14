#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
python_exec="${PYTHON:-python3}"
case "$python_exec" in
  /*) ;;
  */*) python_exec="$repo/$python_exec" ;;
  *) python_exec="$(command -v "$python_exec")" ;;
esac
scratch="$(mktemp -d /tmp/interviewtutor-rag-check.XXXXXX)"
trap 'rm -rf -- "$scratch"' EXIT
report=()
if [[ -n "${RAG_EVAL_REPORT:-}" ]]; then
  case "$RAG_EVAL_REPORT" in
    /*) report=(--out "$RAG_EVAL_REPORT") ;;
    *) report=(--out "$repo/$RAG_EVAL_REPORT") ;;
  esac
fi
cd "$scratch"
# Tests import application settings in a synthetic CWD, without repo .env or inherited secrets.
clean=(env -i PATH="$PATH" HOME="$scratch" TMPDIR="$scratch" PYTHONPATH="$repo" PYTHONUTF8=1)
"${clean[@]}" "$python_exec" -B -m pytest -q -p no:cacheprovider -k 'not disjoint_fixture' \
  "$repo/tests/test_eval_rag_three_arm.py" "$repo/tests/test_rag_eval_transport.py"
"${clean[@]}" "$python_exec" -B "$repo/scripts/eval_rag_three_arm.py" --split dev --backend replay --check "${report[@]}"
