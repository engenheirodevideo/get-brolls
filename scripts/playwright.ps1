$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Split-Path -Parent $PSScriptRoot
$Gb = Join-Path $Root 'scripts\gb.py'
# `setup --where tools` says which one is in use: $GB_HOME\runtime, GB_RUNTIME_DIR or the PATH.
# A GB_PROFILE inherited from getbrolls is kept; run by hand, no workspace profile applies.
$WhereArgs = @('setup', '--where', 'tools')
if (-not $env:GB_PROFILE) { $WhereArgs = @('--profile', 'off') + $WhereArgs }
# The CLI writes UTF-8; without this, Windows PowerShell 5.1 would decode it with the OEM code page.
$ConsoleEncoding = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $WhereOutput = (& python $Gb @WhereArgs | Out-String)
} finally {
    [Console]::OutputEncoding = $ConsoleEncoding
}
if (-not $WhereOutput.Trim()) {
    throw 'getbrolls setup --where tools did not return JSON; check the installation with doctor.'
}
$Where = $WhereOutput | ConvertFrom-Json
$Cli = $null
if ($Where.PSObject.Properties['in_use'] -and $Where.in_use.executable) {
    $Cli = [string]$Where.in_use.executable
}
# npm ci leaves playwright-cli.cmd in node_modules\.bin; that is the one Windows runs.
if (-not $Cli -or -not (Test-Path -LiteralPath $Cli -PathType Leaf)) {
    throw "The Playwright CLI (playwright-cli.cmd) is missing. Run python `"$Gb`" setup."
}
& $Cli @args
exit $LASTEXITCODE
