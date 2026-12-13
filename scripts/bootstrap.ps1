param(
    [switch]$SkipWeb
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "[fow-bootstrap] Provisioning Python .venv..."
if (-not (Test-Path ".venv")) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv venv --python 3.12 .venv
    } else {
        python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
} else {
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $SkipWeb -and (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "[fow-bootstrap] Installing Next.js 15 web dependencies..."
    npm --prefix web install
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[fow-bootstrap] Running migration linter & unit tests..."
.\.venv\Scripts\fow.exe migrate --check-only
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

.\.venv\Scripts\pytest.exe tests/unit -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[fow-bootstrap] Ready. Next commands:"
Write-Host "  .\.venv\Scripts\fow.exe --help"
Write-Host "  docker compose up -d"
