# Launch deeptutor locally with MLflow tracing enabled (PowerShell).
#
#   powershell -File ops\mlflow\deeptutor-traced.ps1 start
#
# Credentials are read from ops\mlflow\local.env (gitignored, `*.env` pattern)
# or from already-set environment variables.
$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

$EnvFile = Join-Path $Here 'local.env'
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*#' -or $_ -notmatch '=') { return }
        $k, $v = $_ -split '=', 2
        [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), 'Process')
    }
}

if (-not $env:DEEPTUTOR_MLFLOW_ENABLED) { $env:DEEPTUTOR_MLFLOW_ENABLED = 'true' }
if (-not $env:MLFLOW_TRACKING_URI)     { $env:MLFLOW_TRACKING_URI = 'http://202.182.118.153:5000' }
if (-not $env:MLFLOW_EXPERIMENT_NAME)  { $env:MLFLOW_EXPERIMENT_NAME = 'deeptutor' }
if (-not $env:MLFLOW_TRACKING_USERNAME) { throw 'Set MLFLOW_TRACKING_USERNAME in ops\mlflow\local.env' }
if (-not $env:MLFLOW_TRACKING_PASSWORD) { throw 'Set MLFLOW_TRACKING_PASSWORD in ops\mlflow\local.env' }

# Prepend the bootstrap dir to PYTHONPATH; Python auto-imports
# sitecustomize.py at interpreter start in every spawned subprocess too.
$env:PYTHONPATH = "$Here$(if ($env:PYTHONPATH) { ";$env:PYTHONPATH" })"

# Prefer the project .venv launcher — that is the interpreter the backend
# actually runs under, and it must be the one with mlflow installed.
$VenvLauncher = Join-Path (Join-Path $Here '..\..') '.venv\Scripts\deeptutor.exe'
if (Test-Path $VenvLauncher) {
    & $VenvLauncher @args
} else {
    & deeptutor @args
}
exit $LASTEXITCODE
