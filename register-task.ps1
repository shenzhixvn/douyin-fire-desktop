$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Bat = Join-Path $ProjectDir "run-task.bat"

$Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument ('/c ""{0}""' -f $Bat)
$Trigger = New-ScheduledTaskTrigger -Daily -At "00:01"
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName "DouyinAutoFire" -Action $Action -Trigger $Trigger -Settings $Settings -Description "Douyin daily streak auto sender, 13:00 daily" -Force
