param(
    [string]$Python = "D:\python\python.exe",
    [int]$Repetitions = 5,
    [string]$Provider = "offline_rules"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONUTF8 = "1"
& $Python scripts\run_eval.py --provider $Provider --repetitions $Repetitions
exit $LASTEXITCODE
