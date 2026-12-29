#!/bin/sh
# ./run.sh [slurm] [pbs] [sge] [htcondor] [oar] [--keep] [--only <check>]: see README.md
cd "$(dirname "$0")" && exec uv run --no-project --python '>=3.11' python run.py "$@"
