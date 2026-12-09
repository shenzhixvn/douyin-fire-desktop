@echo off
chcp 65001 >nul
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
schtasks /create /tn "DouyinAutoFire" /tr "D:\project\douyin-auto-fire\run-task.bat" /sc daily /st 00:01 /f
echo.
echo Done. Task -> D:\project\douyin-auto-fire\run-task.bat (daily 00:01)
pause
