[CmdletBinding()]
param(
    [string] $Python,
    [switch] $FullSuite,
    [switch] $Installed,
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]] $PytestArgs = @()
)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $Python) {
    $venv = if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        Join-Path $repoRoot '.venv\Scripts\python.exe'
    } else { Join-Path $repoRoot '.venv/bin/python' }
    $Python = if (Test-Path -LiteralPath $venv) { $venv } else { 'python' }
}
if (-not $FullSuite -and $PytestArgs.Count -eq 0) {
    throw 'Select focused pytest paths or pass -FullSuite explicitly for release/environment diagnosis.'
}
$arguments = @((Join-Path $PSScriptRoot 'check.py'))
if ($FullSuite) { $arguments += '--full-suite' }
if ($Installed) { $arguments += '--installed' }
$arguments += '--'
$arguments += $PytestArgs
# The shared Python runner passes TEMP/TMP/TMPDIR and a fresh --basetemp only
# to its child, preflights I/O and removes only its owned tree in finally.
& $Python @arguments
exit $LASTEXITCODE
