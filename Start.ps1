param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
[System.Net.WebRequest]::DefaultWebProxy = New-Object System.Net.WebProxy
Set-Location -LiteralPath $PSScriptRoot
function Get-LocalApiBase {
    $port = 8765
    try {
        $savedPort = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'runtime/server.json') -Raw | ConvertFrom-Json).port
        if (($savedPort -is [int] -or $savedPort -is [long]) -and $savedPort -ge 1024 -and $savedPort -le 65535) { $port = $savedPort }
    } catch {}
    return 'http://127.0.0.1:' + $port
}
try {
    $health = $null
    $apiBase = Get-LocalApiBase
    try { $health = Invoke-RestMethod ($apiBase+'/api/health') -TimeoutSec 2 } catch {}
    if ($health.application -ne 'stock-assistant') {
        $pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $pythonPath)) { throw '项目环境缺失，请先完成安装。' }
        New-Item -ItemType Directory -Path (Join-Path $PSScriptRoot 'runtime') -Force | Out-Null
        Start-Process -FilePath $pythonPath -ArgumentList 'backend/main.py' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $PSScriptRoot 'runtime/service.stdout.log') -RedirectStandardError (Join-Path $PSScriptRoot 'runtime/service.stderr.log') | Out-Null
        for ($attempt=0; $attempt -lt 40; $attempt++) {
            Start-Sleep -Milliseconds 500
            $apiBase = Get-LocalApiBase
            try { $health = Invoke-RestMethod ($apiBase+'/api/health') -TimeoutSec 1; if ($health.application -eq 'stock-assistant') { break } } catch {}
        }
    }
    if ($health.application -ne 'stock-assistant') { throw '服务未启动或端口被其他程序占用，请查看 runtime/service.stderr.log。' }
    $tray = Join-Path $PSScriptRoot 'Desktop.ps1'
    Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-STA','-ExecutionPolicy','Bypass','-File',('"'+$tray+'"')) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    if (-not $NoBrowser) { Start-Process $apiBase }
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message,'持序启动失败') | Out-Null
    exit 1
}
