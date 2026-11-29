# Registers the daily job in Windows Task Scheduler.
# Run once, after "run.py sheet-test" reports that the Google Sheet is connected:
#     powershell -ExecutionPolicy Bypass -File setup_daily_task.ps1
# To use another time:  ... -File setup_daily_task.ps1 -At "06:30"
# To remove the task:   Unregister-ScheduledTask -TaskName "Media Monitor Daily Scripts"

param([string]$At = "06:00")

$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$action = New-ScheduledTaskAction -Execute "$project\daily.bat" -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At $At
# WakeToRun: wake the computer from sleep at the start time.
# StartWhenAvailable: if the computer was off at the start time, run as soon as it is on.
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName "Media Monitor Daily Scripts" -Action $action `
    -Trigger $trigger -Settings $settings -Force `
    -Description "Collects Marathi news and delivers 10 reel scripts to the Google Sheet." | Out-Null

Write-Host "Scheduled: 'Media Monitor Daily Scripts' runs every day at $At."
Write-Host "The computer must be switched on (sleep is fine) and you must be signed in."
