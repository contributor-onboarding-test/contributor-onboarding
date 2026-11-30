#!/usr/bin/env bash
# Install the dependencies used by CI and review experiments.
set -euo pipefail

python -m pip install --upgrade pip
python -m pip install --upgrade -r requirements-test.txt
