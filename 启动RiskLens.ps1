$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$risklensPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $risklensPython)) {
    throw '未找到项目虚拟环境，请先按 README.md 创建 .venv 并安装 requirements.txt。'
}
& $risklensPython -X utf8 (Join-Path $PSScriptRoot 'scripts\start_local.py') @args
if ($LASTEXITCODE -ne 0) { throw 'RiskLens failed to start. See runtime\risklens-server.log.' }
