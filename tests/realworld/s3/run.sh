#!/usr/bin/env bash
# QA-Board on real S3 servers: README.md. All the options: run.sh --help
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
for tool in docker uv git; do
  command -v "$tool" >/dev/null || { echo "$tool is needed" >&2; exit 1; }
done
# `qa` and the SDK from this checkout, in the project's venv and in the backend's (which has a copy)
uv sync --quiet --inexact --project ../../..
uv sync --quiet --inexact --project ../../../backend --reinstall-package qaboard
# never through the environment's proxy: everything is on this machine
export NO_PROXY="localhost,127.0.0.1,.test${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"
# MinIO's admin API, to make an account limited to a policy
exec uv run --quiet --project ../../../backend --with 'minio==7.2.20' python -W ignore run.py "$@"
