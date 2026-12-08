#!/usr/bin/env bash
# Launch deeptutor locally with MLflow tracing enabled (Git Bash).
#
#   bash ops/mlflow/deeptutor-traced.sh start
#
# Credentials are read from ops/mlflow/local.env (gitignored, `*.env` pattern)
# or from already-exported environment variables.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && { pwd -W 2>/dev/null || pwd; })"

if [[ -f "$HERE/local.env" ]]; then
  set -a; source "$HERE/local.env"; set +a
fi

export DEEPTUTOR_MLFLOW_ENABLED="${DEEPTUTOR_MLFLOW_ENABLED:-true}"
export MLFLOW_TRACKING_URI="${MLFLOW_TRACKING_URI:-http://202.182.118.153:5000}"
export MLFLOW_EXPERIMENT_NAME="${MLFLOW_EXPERIMENT_NAME:-deeptutor}"
: "${MLFLOW_TRACKING_USERNAME:?Set MLFLOW_TRACKING_USERNAME in ops/mlflow/local.env}"
: "${MLFLOW_TRACKING_PASSWORD:?Set MLFLOW_TRACKING_PASSWORD in ops/mlflow/local.env}"

# Prepend the bootstrap dir to PYTHONPATH (';' is the Windows separator).
# Python auto-imports sitecustomize.py at interpreter start, in the CLI and
# every backend/worker subprocess it spawns (env is inherited).
export PYTHONPATH="$HERE${PYTHONPATH:+;$PYTHONPATH}"

# Prefer the project .venv launcher — that is the interpreter the backend
# actually runs under, and it must be the one with mlflow installed.
REPO_ROOT="$(cd "$HERE/../.." && { pwd -W 2>/dev/null || pwd; })"
if [[ -x "$REPO_ROOT/.venv/Scripts/deeptutor.exe" ]]; then
  exec "$REPO_ROOT/.venv/Scripts/deeptutor.exe" "$@"
fi
exec deeptutor "$@"
