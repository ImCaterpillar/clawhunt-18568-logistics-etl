#!/usr/bin/env bash
# Apply the reference refactoring into the candidate workspace.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="${WORKSPACE:-$(pwd)}"
mkdir -p "$WORKSPACE/src"
rm -rf "$WORKSPACE/src"
cp -R "$SCRIPT_DIR/reference/src" "$WORKSPACE/src"
rm -rf "$WORKSPACE/src/__pycache__"
echo "[solve.sh] Applied reference pipeline into $WORKSPACE/src"
