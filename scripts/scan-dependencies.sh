#!/usr/bin/env bash
# Scan the packages of a Python environment for known vulnerabilities.
# Usage: scripts/scan-dependencies.sh [extra safety check args...]
#
# The environment to scan is the one of the interpreter given by $PYTHON
# (default: "python" on PATH). safety runs from its own temporary virtual
# environment and only receives a frozen package list.
#
# Why: safety pins some of its own dependencies (e.g. filelock<4.0). Installed
# into the scanned environment it holds those packages back on vulnerable
# versions, and the scan then fails on the scanner's own dependencies instead
# of the project's.

set -euo pipefail

PYTHON="${PYTHON:-python}"

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT

# --all keeps pip/setuptools/wheel in the scan; the editable project itself
# is not a published package and is left out.
"$PYTHON" -m pip freeze --all --exclude-editable > "$work_dir/requirements.txt"

"$PYTHON" -m venv "$work_dir/safety-venv"
"$work_dir/safety-venv/bin/python" -m pip install --quiet --upgrade pip safety

"$work_dir/safety-venv/bin/safety" check -r "$work_dir/requirements.txt" "$@"
