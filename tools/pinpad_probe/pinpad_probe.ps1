# Read-only. Collects WHERE the micro-ATM software runs and WHICH Windows events / files it touches. No file contents, no event messages.
$ErrorActionPreference = 'SilentlyContinue'
$out = Join-Path $PSScriptRoot 'pinpad-probe.txt'
$pat = '\bperi|pinpad|ingenico|\bllt\b|telium|\btcs'
$lines = New-Object System.Collections.Generic.List[string]
function Add-Line($t) { $lines.Add([string]$t) }

Add-Line ("Vaidya pinpad probe, " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Add-Line ""
Add-Line "== 1. Services that look related (name, state, program path)"
$svc = Get-CimInstance Win32_Service | Where-Object { $_.Name -match $pat -or $_.DisplayName -match $pat }
foreach ($s in $svc) { Add-Line ("{0} | {1} | {2}" -f $s.Name, $s.State, $s.PathName) }
if (-not $svc) { Add-Line "(none)" }

Add-Line ""
Add-Line "== 2. Running programs that look related (name, path)"
$procs = Get-Process | Where-Object { $_.Name -match $pat } | Select-Object Name, Path -Unique
foreach ($p in $procs) { Add-Line ("{0} | {1}" -f $p.Name, $p.Path) }
if (-not $procs) { Add-Line "(none)" }

Add-Line ""
Add-Line "== 3. Windows Application-log entries in the last 6 hours that mention these programs (source, event id, level, count - no text)"
$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; StartTime=(Get-Date).AddHours(-6)} -MaxEvents 3000 |
      Where-Object { $_.ProviderName -match $pat -or $_.Message -match $pat }
$g = $ev | Group-Object ProviderName, Id, LevelDisplayName | Sort-Object Count -Descending | Select-Object -First 15
foreach ($x in $g) { Add-Line ("{0} | count {1}" -f $x.Name, $x.Count) }
if (-not $g) { Add-Line "(none)" }

Add-Line ""
Add-Line "== 4. Recently changed .log / .txt files (last 6 hours) in the programs' folders and common data folders: path, time, size only"
$dirs = @()
foreach ($s in $svc) { if ($s.PathName -match '"?([A-Za-z]:\[^"]+\)[^\\"]*"?') { $dirs += $Matches[1] } }
foreach ($p in $procs) { if ($p.Path) { $dirs += (Split-Path $p.Path) } }
$dirs += 'C:\ProgramData'
$dirs += (Get-ChildItem 'C:\' -Directory | Where-Object { $_.Name -match 'tcs|ingenico|peri' } | ForEach-Object { $_.FullName })
$dirs = $dirs | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique
$files = foreach ($d in $dirs) {
  Get-ChildItem $d -Recurse -Depth 4 -File -Include *.log,*.txt | Where-Object { $_.LastWriteTime -gt (Get-Date).AddHours(-6) }
}
$files | Sort-Object LastWriteTime -Descending | Select-Object -First 40 | ForEach-Object { Add-Line ("{0} | {1:yyyy-MM-dd HH:mm} | {2} bytes" -f $_.FullName, $_.LastWriteTime, $_.Length) }
if (-not $files) { Add-Line "(none)" }

$lines | Set-Content -Path $out -Encoding UTF8
Write-Host ("Wrote " + $out)
