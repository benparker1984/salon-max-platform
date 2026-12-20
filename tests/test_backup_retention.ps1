$ErrorActionPreference='Stop'
$folder=Join-Path ([IO.Path]::GetTempPath()) ('salonmax-retention-'+[Guid]::NewGuid())
[IO.Directory]::CreateDirectory($folder) | Out-Null
$testNow=[DateTime]::SpecifyKind([DateTime]'2026-12-20T12:00:00',[DateTimeKind]::Utc)
$source=Join-Path $PSScriptRoot '../pi/pc_backup.ps1'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Resolve-Path $source),[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Backup script parse failure'}
foreach($function in $ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst]},$false)){Invoke-Expression $function.Extent.Text}
$names=@()
foreach($age in @(91,90,89,0)){
 $name='salonmax-'+$testNow.AddDays(-$age).ToString('yyyy-MM-ddTHH-mm-ssZ')+'.smbak';$names+=$name
 [IO.File]::WriteAllText((Join-Path $folder $name),'test')
}
try {
 Remove-ExpiredBackups $folder $testNow
 if((Get-ChildItem -LiteralPath $folder -File).Count -ne 2){throw 'Retention boundary failed'}
 if(Test-Path -LiteralPath (Join-Path $folder $names[0])){throw 'Expired file remained'}
 if(-not (Test-Path -LiteralPath (Join-Path $folder $names[2]))){throw 'Unexpired file was removed'}
 $copies=Join-Path $folder 'copies'
 foreach($age in @(91,89)){
  $copy=Join-Path $copies ('copy-'+$age);[IO.Directory]::CreateDirectory($copy) | Out-Null
  @{created_at=$testNow.AddDays(-$age).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $copy 'snapshot-retention.json')
 }
 Remove-ExpiredRecoveryCopies $copies $testNow
 if(Test-Path -LiteralPath (Join-Path $copies 'copy-91')){throw 'Expired recovery copy remained'}
 if(-not (Test-Path -LiteralPath (Join-Path $copies 'copy-89'))){throw 'Unexpired recovery copy was removed'}
 Write-Output 'Passed: 90-day calendar boundary, old timestamps and preservation of unexpired backups.'
} finally {
 $resolved=[IO.Path]::GetFullPath($folder)
 if([IO.Path]::GetDirectoryName($resolved) -ne [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')){throw 'Unsafe test cleanup'}
 Remove-Item -LiteralPath $resolved -Recurse -Force
}
