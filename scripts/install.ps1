param(
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-Native {
    param(
        [string]$Label,
        [string]$File,
        [string[]]$Arguments
    )
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with code $LASTEXITCODE."
    }
}

$Root = Split-Path -Parent $PSScriptRoot
# Python comes first: below 3.11 getbrolls cannot even be imported, so this exits with 4 (prerequisite)
# and a readable message.
if (Get-Command 'python' -CommandType Application -ErrorAction SilentlyContinue) {
    & python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>$null
    if ($LASTEXITCODE -ne 0) {
        $PythonVersion = (& python -c 'import sys; print(''%d.%d'' % sys.version_info[:2])' 2>$null | Out-String).Trim()
        if (-not $PythonVersion) { $PythonVersion = '?' }
        [Console]::Error.WriteLine("getbrolls needs Python 3.11 or newer; you have $PythonVersion.")
        exit 4
    }
    # setup refuses a Python above the range of the package (requires-python in pyproject.toml): say so here, before it.
    & python -c 'import sys; sys.exit(0 if sys.version_info < (3, 15) else 1)' 2>$null
    if ($LASTEXITCODE -ne 0) {
        $PythonVersion = (& python -c 'import sys; print(''%d.%d'' % sys.version_info[:2])' 2>$null | Out-String).Trim()
        if (-not $PythonVersion) { $PythonVersion = '?' }
        [Console]::Error.WriteLine("getbrolls runs on Python 3.11 to 3.14; you have $PythonVersion. Put a python in that range first on the PATH and try again.")
        exit 4
    }
}
$Missing = $false
foreach ($Tool in @('python', 'ffmpeg', 'ffprobe', 'curl', 'node', 'npm', 'npx')) {
    if (-not (Get-Command $Tool -CommandType Application -ErrorAction SilentlyContinue)) {
        Write-Host "MISSING: $Tool"
        $Missing = $true
    }
}
if ($Missing) {
    throw 'Install the executables as docs/GUIDE.md explains, and try again.'
}

$Filters = (& ffmpeg -hide_banner -filters 2>$null | Out-String)
if ($Filters -notmatch ' drawtext ') {
    Write-Host 'WARNING: this FFmpeg does not have the drawtext filter (libfreetype), so the contact sheet has no number or timecode in the cells. Install a build with freetype (gyan.dev or BtbN) and put it in PATH.'
}

$NodeVersion = (& node --version).Trim()
if ($LASTEXITCODE -ne 0) { throw 'Could not check the version of Node.' }
$NodeMajor = [int](($NodeVersion -replace '^v', '').Split('.')[0])
if ($NodeMajor -lt 22) { throw "Node 22+ is required (found $NodeVersion)." }

if ($Check) {
    Write-Host 'The prerequisites of the installer were found. The check does not install anything and does not test the network or any sign-in.'
    exit 0
}

$Gb = Join-Path $Root 'scripts\gb.py'
# The CLI writes UTF-8; without this, Windows PowerShell 5.1 would decode it with the OEM code page.
$ConsoleEncoding = [Console]::OutputEncoding
# setup installs in $GB_HOME\runtime (or GB_RUNTIME_DIR); it exits with 4 when a system item
# is missing (FFmpeg, Node...), and the runtime is built all the same.
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    & python $Gb 'setup'
    $SetupStatus = $LASTEXITCODE
} finally {
    [Console]::OutputEncoding = $ConsoleEncoding
}
if ($SetupStatus -ne 0 -and $SetupStatus -ne 4) {
    throw "setup failed (code $SetupStatus); see the message above."
}
if ($SetupStatus -eq 0) {
    Invoke-Native -Label 'Playwright CLI check' -File (Join-Path $PSScriptRoot 'playwright.ps1') -Arguments @('--version')
}
# doctor exits with 4 when summary.missing is not empty (items are missing), with the JSON on stdout.
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $DoctorOutput = & python $Gb 'doctor'
    $DoctorStatus = $LASTEXITCODE
} finally {
    [Console]::OutputEncoding = $ConsoleEncoding
}
$DoctorOutput | Write-Output
if ($DoctorStatus -eq 4) {
    Write-Host ''
    Write-Host 'doctor found open items (code 4: items are missing). What is missing and how to fix it, from summary.missing:'
    $Doctor = ($DoctorOutput | Out-String) | ConvertFrom-Json
    foreach ($Item in $Doctor.summary.missing) {
        Write-Host "- $($Item.item): $($Item.fix)"
    }
    exit 4
}
if ($DoctorStatus -ne 0) {
    throw "doctor failed with code $DoctorStatus."
}
if ($SetupStatus -ne 0) {
    Write-Host "`nsetup did not install everything (code $SetupStatus), even though doctor found the tools on the PATH; see the message of setup above."
    exit $SetupStatus
}

Write-Host "`nThe dependencies are in `$GB_HOME\runtime\ (or GB_RUNTIME_DIR), shared between installations and outside the repository."
Write-Host 'Existing browser: follow docs/GUIDE.md to reuse the authorized session.'
