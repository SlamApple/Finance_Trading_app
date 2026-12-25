$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

function Step($name, [scriptblock]$block) {
    Write-Host "== $name" -ForegroundColor Cyan
    & $block
    if ($LASTEXITCODE -ne 0) { throw "$name failed" }
}

Push-Location (Join-Path $root 'backend')
try {
    Step 'ruff check' { .venv\Scripts\python -m ruff check . }
    Step 'ruff format' { .venv\Scripts\python -m ruff format --check . }
    Step 'mypy' { .venv\Scripts\python -m mypy }
    Step 'pytest' { .venv\Scripts\python -m pytest tests }
} finally { Pop-Location }

Push-Location (Join-Path $root 'frontend')
try {
    Step 'tsc' { npx tsc --noEmit }
    Step 'vitest' { npm test }
    Step 'build' { npm run build }
} finally { Pop-Location }

Write-Host 'All checks passed.' -ForegroundColor Green
