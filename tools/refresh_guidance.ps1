<#
  ADMIN TOOL (your own PC only) - refresh the AI guidance (how to resolve problems, and ideas for detecting more) in ONE command.

    powershell -ExecutionPolicy Bypass -File tools\refresh_guidance.ps1 [-Model claude-fable-5-2] [-Limit 2]

  Steps it runs for you: export the problem list on the server (no CSP codes, names or contacts), copy it here, ask your signed-in Claude CLI for
  guidance (every answer is checked), copy the result back, and import it (the server checks it again).
  Use -Limit 2 to try two problems first. It will ask for your server password and sudo password a few times.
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
$work = Join-Path $env:TEMP "guidance-ai"
New-Item -ItemType Directory -Force $work | Out-Null
$facts = Join-Path $work "guidance_facts.json"
$result = Join-Path $work "guidance_result.json"

Write-Host "1/4 Exporting the problem list on the server..."
ssh -t -p $Port $Server "cd ~/csp-heartbeat-v2 && sudo docker compose exec app python -m guidance export --out /tmp/guidance_facts.json && sudo docker compose cp app:/tmp/guidance_facts.json ~/guidance_facts.json && sudo chmod 644 ~/guidance_facts.json"
if ($LASTEXITCODE -ne 0) { throw "The export failed." }
scp -P $Port "${Server}:~/guidance_facts.json" $facts
if ($LASTEXITCODE -ne 0) { throw "Copying the problem list down failed." }

Write-Host "2/4 Asking the Claude CLI ($Model). This takes a few minutes..."
$pyArgs = @((Join-Path $repo "tools\guidance_ai.py"), $facts, "--out", $result, "--model", $Model)
if ($Limit -gt 0) { $pyArgs += @("--limit", "$Limit") }
python @pyArgs
if ($LASTEXITCODE -ne 0) { throw "Writing stopped. Nothing was sent to the server." }

Write-Host "3/4 Sending the result to the server..."
scp -P $Port $result "${Server}:~/guidance_result.json"
if ($LASTEXITCODE -ne 0) { throw "Copying the result up failed." }

Write-Host "4/4 Importing (the server checks everything again)..."
ssh -t -p $Port $Server "cd ~/csp-heartbeat-v2 && sudo docker compose cp ~/guidance_result.json app:/tmp/guidance_result.json && sudo docker compose exec app python -m guidance import /tmp/guidance_result.json; sudo docker compose exec app rm -f /tmp/guidance_facts.json /tmp/guidance_result.json; sudo rm -f ~/guidance_facts.json ~/guidance_result.json"
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "Done. Open Diagnosis Outcomes: the Problems tab shows 'How to resolve (AI)' and the Detection ideas tab lists the proposals."
