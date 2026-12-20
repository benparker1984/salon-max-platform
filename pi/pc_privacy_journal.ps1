param([string]$BackupRoot = (Join-Path $env:USERPROFILE 'SalonMaxBackups'), [string]$PiHost='benparker1984@100.71.173.23')
$ErrorActionPreference='Stop'
$journalPath=Join-Path $BackupRoot 'current-erasure-journal.json'
function Invoke-Journal([string]$Action,[string]$Packet='') {
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'
    $start.Arguments='-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10 '+$PiHost+' python3 /home/benparker1984/Salon-Max/ops/privacy_journal.py '+$Action
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardInput=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $process=[Diagnostics.Process]::new();$process.StartInfo=$start
    try {
        $process.Start() | Out-Null
        $process.StandardInput.Write($Packet);$process.StandardInput.Close()
        $output=$process.StandardOutput.ReadToEndAsync();$errorText=$process.StandardError.ReadToEndAsync()
        if(-not $process.WaitForExit(90000)){$process.Kill();throw 'Deletion journal exchange timed out'}
        $result=$output.GetAwaiter().GetResult();$errorText.GetAwaiter().GetResult() | Out-Null
        if($process.ExitCode -ne 0){throw 'Deletion journal exchange failed'}
        return $result
    } finally {$process.Dispose()}
}
try {
    $raw=Invoke-Journal 'export'
    $journal=$raw | ConvertFrom-Json
    if($journal.format -ne 'salonmax-erasure-journal' -or $journal.version -ne 1){throw 'Invalid journal format'}
    # Merge, never replace newer tombstones with an older server snapshot.
    $entries=@{}
    if(Test-Path -LiteralPath $journalPath){
        $previous=Get-Content -LiteralPath $journalPath -Raw | ConvertFrom-Json
        if($previous.format -ne 'salonmax-erasure-journal'){throw 'Invalid existing journal; preserving it'}
        foreach($entry in $previous.erasures){$entries[$entry.request_id]=$entry}
    }
    foreach($entry in $journal.erasures){
        if($entries.ContainsKey($entry.request_id) -and ($entries[$entry.request_id] | ConvertTo-Json -Compress) -ne ($entry | ConvertTo-Json -Compress)){throw 'Deletion journal identity changed; review required'}
        $entries[$entry.request_id]=$entry
    }
    $journal.erasures=@($entries.Values)
    $packet=$journal | ConvertTo-Json -Depth 8
    $temporary=$journalPath+'.next'
    $bytes=[Text.UTF8Encoding]::new($false).GetBytes($packet)
    $stream=[IO.File]::Open($temporary,[IO.FileMode]::Create,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {$stream.Write($bytes,0,$bytes.Length);$stream.Flush($true)}finally{$stream.Dispose()}
    if(Test-Path -LiteralPath $journalPath){
        # Windows PowerShell 5 can coerce a null string argument to an invalid
        # empty path. A named previous copy also preserves one rollback journal.
        $previousPath=$journalPath+'.previous'
        if(Test-Path -LiteralPath $previousPath){Remove-Item -LiteralPath $previousPath}
        [IO.File]::Replace($temporary,$journalPath,$previousPath)
    }else{[IO.File]::Move($temporary,$journalPath)}
    Invoke-Journal 'ack' $packet | Out-Null
    @{state='ok';checked_at=[DateTime]::UtcNow.ToString('o');requests=@($entries.Values).Count} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $BackupRoot 'privacy-journal-status.json') -Encoding UTF8
    Write-Output 'Independent deletion journal saved and acknowledged.'
} catch {
    @{state='error';checked_at=[DateTime]::UtcNow.ToString('o');message=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $BackupRoot 'privacy-journal-status.json') -Encoding UTF8
    throw
}
