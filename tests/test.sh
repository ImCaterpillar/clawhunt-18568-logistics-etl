#!/usr/bin/env bash
# Harbor verifier entry: run grading pytest against WORKSPACE (default /workspace or cwd).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export WORKSPACE="${WORKSPACE:-$(pwd)}"
export PYTHONDONTWRITEBYTECODE=1
python -m pytest "$SCRIPT_DIR/test_outputs.py" -p no:cacheprovider --junitxml="${TEST_OUTPUT_XML:-/tmp/test_results.xml}" -q
