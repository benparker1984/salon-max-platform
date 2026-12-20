param([string]$BackupRoot = (Join-Path $env:USERPROFILE 'SalonMaxBackups'))
$ErrorActionPreference='Stop'
$tools=Join-Path $BackupRoot 'tools'
if(-not (Test-Path -LiteralPath $tools)){throw 'Install the protected daily backup task first'}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'pc_privacy_journal.ps1') -Destination (Join-Path $tools 'privacy-journal.ps1') -Force
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$executable=Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$worker=Join-Path $tools 'privacy-journal.ps1'
$action=New-ScheduledTaskAction -Execute $executable -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$worker+'" -BackupRoot "'+$BackupRoot+'"')
$triggers=@((New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)),(New-ScheduledTaskTrigger -AtLogOn -User $identity.Name))
$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
try {
    $principal=New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType S4U -RunLevel Limited
    Register-ScheduledTask -TaskName 'Salon Max Privacy Journal' -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Persist deletion tombstones independently of application backups and acknowledge only after saving.' -Force | Out-Null
} catch {
    $principal=New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName 'Salon Max Privacy Journal' -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Persist deletion tombstones while signed in; catch up at sign-in.' -Force | Out-Null
}
Start-ScheduledTask -TaskName 'Salon Max Privacy Journal'
Write-Output 'Registered privacy recovery journal: every five minutes and at sign-in.'
