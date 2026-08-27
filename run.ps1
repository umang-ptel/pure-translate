<#
.SYNOPSIS
    Start the Pure Translate.

.DESCRIPTION
    Checks the prerequisites, then serves the console on localhost. Without
    -AllowPush the console cannot change your repository: Submit builds the real
    commit in a temporary worktree, shows you the patch, and discards it.

.EXAMPLE
    .\run.ps1
    Dry-run mode on http://127.0.0.1:8787

.EXAMPLE
    .\run.ps1 -AllowPush
    Permit branch creation, push and `gh pr create`.
#>
[CmdletBinding()]
param(
    [int]$Port = 8787,
    [switch]$AllowPush,
    [switch]$NoOpen,
    [switch]$Reload,
    [string]$Line
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'No virtualenv found. Creating one...' -ForegroundColor Yellow
    python -m venv .venv
    & $python -m pip install -U pip --quiet
    & $python -m pip install -e ".[dev]" --quiet
}

# Confirm the package is importable; an editable install can go stale if the
# venv was rebuilt or the folder moved.
& $python -c 'import pure_translate' 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Installing the console into the virtualenv...' -ForegroundColor Yellow
    & $python -m pip install -e ".[dev]" --quiet
}

if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'web\dist\index.html'))) {
    Write-Host 'The UI is not built. Building it now (one-off, needs Node)...' -ForegroundColor Yellow
    Push-Location (Join-Path $PSScriptRoot 'web')
    try {
        if (-not (Test-Path 'node_modules')) { npm install --no-audit --no-fund }
        npm run build
    }
    finally { Pop-Location }
}

foreach ($tool in 'git', 'gh') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        $note = if ($tool -eq 'gh') { 'pull requests will be unavailable' } else { 'this will not work' }
        Write-Warning "$tool is not on PATH - $note."
    }
}

$env:PYTHONUTF8 = '1'
if ($Line) { $env:PURE_TRANSLATE_LINE = $Line }

$argv = @('-m', 'pure_translate', '--port', $Port)
if ($AllowPush) { $argv += '--allow-push' }
if ($NoOpen) { $argv += '--no-open' }
if ($Reload) { $argv += '--reload' }

if (-not $AllowPush) {
    Write-Host 'Dry-run mode: the console cannot modify the repository. Use -AllowPush to enable pull requests.' -ForegroundColor DarkGray
}

& $python @argv
