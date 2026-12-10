param([string]$ApiBase='http://127.0.0.1:8765',[string]$StatePath=(Join-Path $PSScriptRoot 'runtime\desktop-state.json'),[switch]$SelfTest)
$ErrorActionPreference='Stop'
$script:fixedApiBase=$PSBoundParameters.ContainsKey('ApiBase') -and $ApiBase
function Update-LocalApiBase {
    if ($script:fixedApiBase) { return }
    $port=8765
    try {
        $savedPort=(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'runtime/server.json') -Raw | ConvertFrom-Json).port
        if (($savedPort -is [int] -or $savedPort -is [long]) -and $savedPort -ge 1024 -and $savedPort -le 65535) { $port=$savedPort }
    } catch {}
    $script:ApiBase='http://127.0.0.1:'+$port
}
Update-LocalApiBase
[System.Net.WebRequest]::DefaultWebProxy = New-Object System.Net.WebProxy
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$mutex=New-Object System.Threading.Mutex($false,'Local\StockAssistantDesktop')
if (-not $mutex.WaitOne(0)) { $mutex.Dispose();exit }
$icon=New-Object System.Windows.Forms.NotifyIcon
$icon.Icon=[System.Drawing.SystemIcons]::Information
$icon.Text='持序 · 正在连接'
$icon.Visible=$true
$menu=New-Object System.Windows.Forms.ContextMenuStrip
$open=$menu.Items.Add('打开持序')
$open.add_Click({Start-Process $ApiBase})
$test=$menu.Items.Add('测试桌面通知')
$test.add_Click({$icon.ShowBalloonTip(8000,'持序通知测试','这是测试消息，不是价格触发。',[System.Windows.Forms.ToolTipIcon]::Info)})
$restart=$menu.Items.Add('重新连接 / 启动服务')
$restart.add_Click({Start-Process powershell.exe -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+(Join-Path $PSScriptRoot 'Start.ps1')+'"')) -WindowStyle Hidden})
$exit=$menu.Items.Add('退出托盘（后台服务继续运行）')
$exit.add_Click({[System.Windows.Forms.Application]::ExitThread()})
$icon.ContextMenuStrip=$menu
$icon.add_DoubleClick({Start-Process $ApiBase})
$script:seen=@{}
if(Test-Path -LiteralPath $StatePath){try{foreach($id in (Get-Content -LiteralPath $StatePath -Raw | ConvertFrom-Json)){$script:seen[[string]$id]=$true}}catch{}}
$script:notificationsEnabled=$false
$script:offline=$false
$script:lastTick=Get-Date
$timer=New-Object System.Windows.Forms.Timer
$timer.Interval=15000
$tick={
    try{
        Update-LocalApiBase
        $health=Invoke-RestMethod ($ApiBase+'/api/health') -TimeoutSec 2
        if($health.application -ne 'stock-assistant'){throw 'Unexpected service'}
        Invoke-RestMethod ($ApiBase+'/api/desktop/heartbeat') -Method Post -Headers @{'X-Stock-Client'='local-ui'} -TimeoutSec 2 | Out-Null
        $preferences=Invoke-RestMethod ($ApiBase+'/api/desktop/status') -TimeoutSec 2
        $script:notificationsEnabled=[bool]$preferences.notifications_enabled
        $data=Invoke-RestMethod ($ApiBase+'/api/alerts') -TimeoutSec 3
        $new=@($data.events | Where-Object {-not $_.acknowledged -and -not $script:seen.ContainsKey([string]$_.id)})
        if($new.Count -gt 0){
            $latest=$new[0]
            if($script:notificationsEnabled){$icon.ShowBalloonTip(10000,'持序 · '+$new.Count+'条待处理价格提醒',($latest.name+' '+$latest.code+' 价格 '+$latest.price+'；请打开页面查看时间及详情。'),[System.Windows.Forms.ToolTipIcon]::Info)}
            foreach($event in $data.events){$script:seen[[string]$event.id]=$true}
            @($script:seen.Keys | Select-Object -Last 500) | ConvertTo-Json -Compress | Set-Content -LiteralPath $StatePath -Encoding UTF8
        }
        $recaps=Invoke-RestMethod ($ApiBase+'/api/desktop/recaps') -TimeoutSec 2
        foreach($recap in $recaps){
            $key='recap:'+ $recap.id
            if(-not $script:seen.ContainsKey($key)){
                $label=if($recap.result_status -eq 'partial'){'每日复盘部分完成'}elseif($recap.result_status -eq 'stale'){'每日复盘需按新账户复核'}elseif($recap.status -eq 'completed'){'每日复盘已生成'}else{'每日复盘未完成'}
            if($script:notificationsEnabled){$icon.ShowBalloonTip(8000,'持序 · '+$label,'请打开每日复盘查看结果或失败原因。',[System.Windows.Forms.ToolTipIcon]::Info)}
                $script:seen[$key]=$true
            }
        }
        @($script:seen.Keys | Select-Object -Last 500) | ConvertTo-Json -Compress | Set-Content -LiteralPath $StatePath -Encoding UTF8
        if($script:offline -or ((Get-Date)-$script:lastTick).TotalSeconds -gt 90){
            if($script:notificationsEnabled){$icon.ShowBalloonTip(8000,'持序 · 已恢复连接','中断或休眠期间无法保证监控；已重新连接，请检查提醒与复盘。',[System.Windows.Forms.ToolTipIcon]::Info)}
        }
        $script:offline=$false;$icon.Text='持序 · 后台已连接'
    }catch{
        $icon.Text='持序 · 后台连接中断'
        if($script:notificationsEnabled -and -not $script:offline){$icon.ShowBalloonTip(10000,'持序 · 后台连接中断','请使用托盘菜单重新连接；中断期间无法持续监控。',[System.Windows.Forms.ToolTipIcon]::Warning)}
        $script:offline=$true
    }
    $script:lastTick=Get-Date
}
$timer.add_Tick($tick)
try{
    if($SelfTest){
        if($menu.Items.Count -ne 4){throw 'Menu construction failed'}
        'Native tray initialized successfully'
    }else{
        & $tick
        $timer.Start()
        [System.Windows.Forms.Application]::Run()
    }
}finally{$timer.Stop();$timer.Dispose();$icon.Visible=$false;$icon.Dispose();$menu.Dispose();$mutex.ReleaseMutex();$mutex.Dispose()}
