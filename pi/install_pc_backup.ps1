param([string]$BackupRoot = (Join-Path $env:USERPROFILE 'SalonMaxBackups'))
$ErrorActionPreference = 'Stop'
[IO.Directory]::CreateDirectory($BackupRoot) | Out-Null
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$allowed = @($identity.User.Value, 'S-1-5-18', 'S-1-5-32-544')
$acl = Get-Acl -LiteralPath $BackupRoot
$rules = $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
$safe = $acl.AreAccessRulesProtected -and -not @($rules | Where-Object {
    $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $allowed
}).Count
foreach($sid in $allowed){
    if(-not @($rules | Where-Object { $_.IdentityReference.Value -eq $sid -and $_.AccessControlType -eq 'Allow' -and
        ($_.FileSystemRights -band [Security.AccessControl.FileSystemRights]::FullControl) -eq [Security.AccessControl.FileSystemRights]::FullControl }).Count){$safe=$false}
}
if(-not $safe){
# Modify access rules only; a fresh security descriptor can unnecessarily request
# the audit/SACL privilege when an ordinary user updates an existing installation.
$acl.SetAccessRuleProtection($true, $false)
foreach($rule in $acl.GetAccessRules($true,$false,[Security.Principal.SecurityIdentifier])){$acl.RemoveAccessRuleSpecific($rule)}
foreach ($sid in $allowed) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        [Security.Principal.SecurityIdentifier]::new($sid), 'FullControl',
        'ContainerInherit,ObjectInherit', 'None', 'Allow')
    $acl.AddAccessRule($rule)
}
Set-Acl -LiteralPath $BackupRoot -AclObject $acl
}
$tools = Join-Path $BackupRoot 'tools'
[IO.Directory]::CreateDirectory($tools) | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'pc_backup.ps1') -Destination (Join-Path $tools 'backup.ps1') -Force
$privacyDoc=Join-Path (Split-Path $PSScriptRoot -Parent) 'PRIVACY.md'
if(Test-Path -LiteralPath $privacyDoc){Copy-Item -LiteralPath $privacyDoc -Destination (Join-Path $BackupRoot 'PRIVACY.md') -Force}
$worker = Join-Path $tools 'backup.ps1'
$powershell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$action = New-ScheduledTaskAction -Execute $powershell -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $worker + '" -BackupRoot "' + $BackupRoot + '"')
$triggers = @((New-ScheduledTaskTrigger -Daily -At '02:45'), (New-ScheduledTaskTrigger -AtLogOn -User $identity.Name))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 20)
$taskName = 'Salon Max Daily Database Backup'
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType S4U -RunLevel Limited
try {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings `
        -Principal $principal -Description 'Encrypted daily Pi and hosted account database recovery backup. Catches up after missed runs.' -Force | Out-Null
    $mode = 'S4U'
} catch {
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings `
        -Principal $principal -Description 'Encrypted daily Pi and hosted account database backup. Requires user signed in; catches up at sign-in.' -Force | Out-Null
    $mode = 'Interactive'
}
@{task=$taskName;logon_mode=$mode;daily_time='02:45';retention_days=90;backup_root=$BackupRoot} |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $BackupRoot 'schedule.json') -Encoding UTF8
Write-Output ('Registered daily backup at 02:45; logon mode: ' + $mode)
Start-ScheduledTask -TaskName $taskName
