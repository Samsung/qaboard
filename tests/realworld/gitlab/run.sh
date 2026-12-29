#!/usr/bin/env bash
# QA-Board on a real GitLab: README.md. All the options: run.sh --help
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
for tool in docker uv git openssl; do
  command -v "$tool" >/dev/null || { echo "$tool is needed" >&2; exit 1; }
done
# `qa` from this checkout, for what runs outside of the CI jobs
uv sync --quiet --inexact --project ../../..
exec uv run --quiet --no-project --python '>=3.11' python run.py "$@"
