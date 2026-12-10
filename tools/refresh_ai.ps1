<#
  ADMIN TOOL (your own PC only) - refresh the AI-written suggestions for the Fleet CSPs in ONE command.

    powershell -ExecutionPolicy Bypass -File tools\refresh_ai.ps1 [-Model claude-fable-5-2] [-Limit 2]

  Steps it runs for you: export the numbers on the server (no names, codes or contacts), copy them here, ask your signed-in Claude CLI to write
  a suggested action and an explanation for each CSP (every answer is checked), copy the result back, and import it (the server checks it again).
  Run it AFTER loading the latest Calling Sheet (push_sheet.ps1): the texts only fit the data they were written for.
  Use -Limit 2 to try two CSPs first. It will ask for your server password and sudo password a few times.
#>
param(
    [string]$Model = "claude-fable-5-2",
    [int]$Limit = 0,
    [string]$Server = "kapil@indev.eko.in",
    [int]$Port = 2222
)
$ErrorActionPreference = "Stop"
$env:Path += ";$env:USERPROFILE\.local\bin"
$repo = Split-Path $PSScriptRoot -Parent
$work = Join-Path $env:TEMP "growth-ai"
New-Item -ItemType Directory -Force $work | Out-Null
$facts = Join-Path $work "facts.json"
$notes = Join-Path $work "notes.json"

Write-Host "1/4 Exporting the numbers on the server..."
ssh -t -p $Port $Server "cd ~/csp-heartbeat-v2 && sudo docker compose exec app python -m growth_intel.notes_cli export --out /tmp/facts.json && sudo docker compose cp app:/tmp/facts.json ~/facts.json && sudo chmod 644 ~/facts.json"
if ($LASTEXITCODE -ne 0) { throw "The export failed. Is the Calling Sheet loaded?" }
scp -P $Port "${Server}:~/facts.json" $facts
if ($LASTEXITCODE -ne 0) { throw "Copying the numbers down failed." }

Write-Host "2/4 Writing with the Claude CLI ($Model). This takes a few minutes..."
$pyArgs = @((Join-Path $repo "tools\growth_ai_wording.py"), $facts, "--out", $notes, "--model", $Model)
if ($Limit -gt 0) { $pyArgs += @("--limit", "$Limit") }
python @pyArgs
if ($LASTEXITCODE -ne 0) { throw "Writing stopped. Nothing was sent to the server." }

Write-Host "3/4 Sending the result to the server..."
scp -P $Port $notes "${Server}:~/notes.json"
if ($LASTEXITCODE -ne 0) { throw "Copying the result up failed." }

Write-Host "4/4 Importing (the server checks every text again)..."
ssh -t -p $Port $Server "cd ~/csp-heartbeat-v2 && sudo docker compose cp ~/notes.json app:/tmp/notes.json && sudo docker compose exec app python -m growth_intel.notes_cli import /tmp/notes.json; sudo docker compose exec app rm -f /tmp/facts.json /tmp/notes.json; sudo rm -f ~/facts.json ~/notes.json"
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Done. Refresh Diagnosis Outcomes -> Business growth."
