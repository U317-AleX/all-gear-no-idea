<#
.SYNOPSIS
    一键安装依赖并启动差生文具检测仪（Windows PowerShell）
#>
param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$Demo
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "[1/2] 首次启动：正在创建本地虚拟环境 .venv ..." -ForegroundColor Cyan
    python -m venv .venv
    Write-Host "[2/2] 正在安装项目依赖 ..." -ForegroundColor Cyan
    & $VenvPython -m pip install -e . --quiet
}

$LaunchArgs = @("-m", "pencilcase_audit", "--port", "$Port")
if ($NoBrowser) { $LaunchArgs += "--no-browser" }
if ($Demo) { $LaunchArgs += "--demo" }

& $VenvPython @LaunchArgs
