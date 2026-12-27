#!/usr/bin/env bash
# Run the A/B power flow (power_flow.py) inside the LibreLane nix shell.
#   test/power/power.sh [--layout runs/wokwi] [scenario ...]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
VENV="${VENV:-$HOME/ttsetup/test-venv}"
ARGS=""
[[ $# -gt 0 ]] && ARGS=$(printf '%q ' "$@")
cd "${LIBRELANE_DIR:-$HOME/librelane-3.1}"
exec nix-shell --run "
  export PATH=\"$VENV/bin:\$PATH\" PDK_ROOT=\${PDK_ROOT:-\$HOME/ttsetup/pdk}
  cd '$HERE' && python3 power_flow.py $ARGS
"
