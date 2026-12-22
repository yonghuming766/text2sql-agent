param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [string]$Python = "D:\python\python.exe"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
Write-Host "Campus Insight server: http://${BindHost}:${Port}/ (Ctrl+C to stop)"
& $Python -m uvicorn app.main:app --host $BindHost --port $Port
exit $LASTEXITCODE
