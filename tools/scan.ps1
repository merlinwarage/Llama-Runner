# Checks a release zip with Microsoft Defender BEFORE it is published: tools\scan.ps1 <zip>
# Unpacks it to a temp folder and scans the zip and its programs without removing anything. Exit code 1 = a threat was
# reported or a scan failed: don't publish, report the program at https://www.microsoft.com/wdsi/filesubmission
param([Parameter(Mandatory)][string]$Zip)
$ErrorActionPreference = 'Stop'
$Zip = (Resolve-Path $Zip).Path
$mp = Get-ChildItem "$env:ProgramData\Microsoft\Windows Defender\Platform\*\MpCmdRun.exe" -ErrorAction SilentlyContinue |
    Sort-Object { try { [version]($_.Directory.Name -replace '-', '.') } catch { [version]'0.0' } } | Select-Object -Last 1 -ExpandProperty FullName
if (!$mp) { $mp = "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" }
"Defender definitions $((Get-MpComputerStatus).AntivirusSignatureVersion)"
if ((Get-MpPreference).MAPSReporting -eq 0) { Write-Warning 'Cloud-delivered protection is off: users who have it on may see another result' }
$st = Join-Path ([IO.Path]::GetTempPath()) ('llamarunner-scan-' + [guid]::NewGuid().ToString('N'))
$bad = 0
try {
    [void](New-Item -ItemType Directory $st)
    & "$env:SystemRoot\System32\tar.exe" -xf $Zip -C $st
    if ($LASTEXITCODE) { throw 'cannot unpack the zip' }
    foreach ($f in @($Zip) + @(Get-ChildItem $st -Recurse -Filter *.exe | ForEach-Object FullName)) {
        if (!(Test-Path $f)) { "REMOVED  $(Split-Path -Leaf $f)  (real-time protection?)"; $bad = 1; continue }
        $sha = (Get-FileHash $f -Algorithm SHA256).Hash.ToLower()
        $o = & $mp -Scan -ScanType 3 -File $f -DisableRemediation
        $rc = $LASTEXITCODE
        $t = ($o | Select-String '^Threat\s+:\s*(.+)$' | ForEach-Object { $_.Matches[0].Groups[1].Value }) -join ', '
        if ($rc) { $bad = 1 }
        $r = if (!$rc) { 'clean   ' } elseif ($t) { "FLAGGED $t " } else { "SCAN FAILED ($rc) " }
        "$r $(Split-Path -Leaf $f)  $sha"
    }
}
finally { if (Test-Path $st) { Remove-Item -Recurse -Force $st } }
exit $bad
