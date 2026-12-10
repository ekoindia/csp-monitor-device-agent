<#
  ADMIN TOOL (your own PC) - load a downloaded Calling Sheet into the dashboard in ONE command.

    powershell -ExecutionPolicy Bypass -File tools\push_sheet.ps1 "C:\Users\ASUS\Downloads\Calling Sheet.xlsx"

  Steps it runs for you: copy the file to the server, import it inside the container, delete the copies. The sheet itself is never
  changed. It will ask for your server password and your sudo password (the same ones you type by hand today).
  -Server and -Port can be changed if the server address changes.
#>
param(
    [Parameter(Mandatory = $true)][string]$File,
    [string]$Server = "kapil@indev.eko.in",
    [int]$Port = 2222
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $File)) { throw "File not found: $File" }
$ext = [IO.Path]::GetExtension($File).ToLower()
if ($ext -ne ".xlsx" -and $ext -ne ".ods") { throw "The file must be .xlsx or .ods" }
$remote = "CallingSheet$ext"

Write-Host "1/2 Copying the file to the server..."
scp -P $Port $File "${Server}:~/$remote"
if ($LASTEXITCODE -ne 0) { throw "Copying failed." }

Write-Host "2/2 Importing it (checks the file first; a bad file is refused and the old data stays)..."
$cmd = "cd ~/csp-heartbeat-v2 && sudo docker compose cp ~/$remote app:/tmp/$remote && sudo docker compose exec app python -m growth_intel.cli /tmp/$remote; " +
       "sudo docker compose exec app rm -f /tmp/$remote; rm -f ~/$remote"
ssh -t -p $Port $Server $cmd
if ($LASTEXITCODE -ne 0) { Write-Warning "The import reported a problem. Read the message above; the previous data is unchanged." }
else { Write-Host "Done. Refresh Diagnosis Outcomes -> Business growth." }
