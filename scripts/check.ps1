# The same quality checks that CI runs in the `quality` job, to run before a commit.
# Install the tools once: python -m pip install -r requirements-dev.txt
#requires -Version 5.1
$ErrorActionPreference = 'Stop'

Set-Location (Join-Path $PSScriptRoot '..')

function Invoke-Step {
    param([string]$Name, [string]$Command, [string[]]$CommandArgs)
    Write-Host "==> $Name"
    & $Command @CommandArgs
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit $LASTEXITCODE)" }
}

Invoke-Step 'ruff check' 'ruff' @('check', '.')
Invoke-Step 'ruff format --check' 'ruff' @('format', '--check', '.')
# Both systems by name: without the option, pyright checks only the system it runs on.
Invoke-Step 'pyright (Linux)' 'pyright' @('--pythonplatform', 'Linux')
Invoke-Step 'pyright (Windows)' 'pyright' @('--pythonplatform', 'Windows')
Invoke-Step 'pylint' 'pylint' @('scripts', 'plugins/examples')

$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = 'scripts;tests'
try {
    Invoke-Step 'pylint tests' 'pylint' @('--rcfile', 'tests/pylintrc', 'tests')
} finally {
    $env:PYTHONPATH = $previousPythonPath
}

if (Get-Command gitleaks -ErrorAction SilentlyContinue) {
    Invoke-Step 'gitleaks (every commit)' 'gitleaks' @('git', '--redact=100', '--no-banner', '--log-opts=--remerge-diff HEAD', '.')
} else {
    Write-Host '==> gitleaks is not installed here; the quality job of CI runs it'
}
Invoke-Step 'gen_skill_mirror --check' 'python' @('scripts/gen_skill_mirror.py', '--check')
Invoke-Step 'check_anchors' 'python' @('scripts/check_anchors.py')
# First what depends on the network: a service that is down shows before the long suite.
Invoke-Step 'unittest (PyPI, npm and YouTube)' 'python' @('tests/run_suite.py', 'network')
Invoke-Step 'unittest' 'python' @('-m', 'unittest', 'discover', '-s', 'tests')

Write-Host 'OK'
