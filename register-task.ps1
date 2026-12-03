# 注册每日定时任务（Windows 任务计划程序）
#
# 用法（PowerShell）：
#   powershell -ExecutionPolicy Bypass -File .\register-task.ps1
# 取消：
#   Unregister-ScheduledTask -TaskName "DouyinAutoFire" -Confirm:$false
#
# 优先使用打包后的 exe（同目录，或 dist\抖音自动续火花-桌面\ 下），
# 找不到 exe 时回退源码方式（.venv + run-task.bat）。

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path

$Candidates = @(
    (Join-Path $ProjectDir "抖音自动续火花-桌面.exe"),
    (Join-Path $ProjectDir "dist\抖音自动续火花-桌面\抖音自动续火花-桌面.exe")
)
$Exe = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
$Bat = Join-Path $ProjectDir "run-task.bat"

if ($Exe) {
    Write-Host "使用打包版 exe：$Exe"
    $Action = New-ScheduledTaskAction -Execute $Exe -Argument "--run" -WorkingDirectory (Split-Path -Parent $Exe)
} elseif (Test-Path $Bat) {
    Write-Host "未找到 exe，回退源码方式：$Bat"
    $Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument ('/c ""{0}""' -f $Bat) -WorkingDirectory $ProjectDir
} else {
    throw "既没有找到 exe，也没有 run-task.bat，请在项目目录或打包产物目录里运行本脚本。"
}

$Trigger = New-ScheduledTaskTrigger -Daily -At "00:01"
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName "DouyinAutoFire" -Action $Action -Trigger $Trigger -Settings $Settings -Description "抖音每日自动续火花" -Force

Write-Host "已注册：每天 00:01 自动运行（错过会补跑）。日志见 artifacts\task.log"
