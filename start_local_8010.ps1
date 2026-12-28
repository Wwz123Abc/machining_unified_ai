$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "未找到虚拟环境：$python"
    exit 1
}

$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"

Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  工艺智核 本地统一服务启动中..." -ForegroundColor Cyan
Write-Host "  首页地址:     http://127.0.0.1:8010/" -ForegroundColor Green
Write-Host "  Text-to-CAD:  http://127.0.0.1:8010/text-to-cad" -ForegroundColor Green
Write-Host "  按 Ctrl+C 可停止服务" -ForegroundColor Yellow
Write-Host "========================================================" -ForegroundColor Cyan

& $python -m uvicorn machining_unified.api.service:app --host 127.0.0.1 --port 8010
