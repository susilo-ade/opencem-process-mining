#!/usr/bin/env bash
# Mengunduh simulator OpenCEM ke ext/opencem_simulator (dipakai tahap "simulate").
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p ext
if [ -d ext/opencem_simulator/.git ]; then
  git -C ext/opencem_simulator pull --ff-only
else
  git clone --depth 1 https://github.com/OpenCEM-platform/opencem_simulator.git ext/opencem_simulator
fi
python -c "import sys; sys.path.insert(0, 'ext/opencem_simulator/src'); import opencem.simulator; print('Simulator OpenCEM siap.')"
