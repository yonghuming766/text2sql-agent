param(
    [string]$Python = "D:\python\python.exe"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONUTF8 = "1"
& $Python -m unittest discover -s tests -v
exit $LASTEXITCODE
