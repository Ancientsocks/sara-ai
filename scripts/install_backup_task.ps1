# Register a daily 02:00 backup task for SARA AI on Windows.
# Run this script in an elevated PowerShell session.

$projectDir = "C:\Users\sam\Downloads\ai adventure\sara_ai"
$bashExe = "C:\Program Files\Git\bin\bash.exe"

$command = 'cd /c/Users/sam/Downloads/ai\ adventure/sara_ai && BACKUP_ROOT=/c/Users/sam/Downloads/ai\ adventure/sara_ai/backups/prod RETENTION_DAYS=14 bash scripts/backup.sh >> /c/Users/sam/Downloads/ai\ adventure/sara_ai/backups/prod/backup.log 2>&1'

$action = New-ScheduledTaskAction -Execute $bashExe -Argument "-c `"$command`""
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd -AllowStartIfOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest

Register-ScheduledTask -TaskName "SARA-AI-Daily-Backup" `
    -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "SARA AI daily production backup (PostgreSQL + uploads + secrets)" -Force

Write-Host "Registered scheduled task 'SARA-AI-Daily-Backup' (daily 02:00)."
Write-Host "Verify with: schtasks /Query /TN SARA-AI-Daily-Backup"
