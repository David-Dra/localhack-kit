<#
localhack-kit Windows setup. Mirrors scripts/setup-mac.sh. Safe to run again: every step checks before it acts.

  powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 [-Profile ryzen|cpu|mac] [-Yes] [-Bench] [-Big]

-Profile  which profiles\<name>.yaml to pull models for (default: ryzen; use cpu on a laptop without a Ryzen AI NPU)
-Yes      answer "y" to install prompts (git, Python, gh, Lemonade via winget)
-Bench    also pull the profile's `bench:` models (extra chat models for the benchmark page); ones this Lemonade
          doesn't list are skipped
-Big      also pull `big:` and `extra:` (bigger chat models, better speech and image models), skipped the same way

Profile `custom:` models (ones Lemonade doesn't list here) are registered as user.<name> from their checkpoints.

Needs: Windows 10/11 with winget. No admin rights needed (Lemonade installs per user).
Works in Windows PowerShell 5.1 and PowerShell 7.
#>
param(
  [Alias('Profile')][ValidateSet('ryzen', 'cpu', 'mac')][string]$MachineProfile = 'ryzen',
  [switch]$Yes,
  [switch]$Bench,
  [switch]$Big
)
# 'Continue', not 'Stop': in Windows PowerShell 5.1, 'Stop' turns any stderr line of a native command (git, py, gh)
# into a terminating error. Native exit codes are checked by hand; web calls use -ErrorAction Stop.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'  # Invoke-RestMethod is very slow with the progress bar on in 5.1
$PSDefaultParameterValues['Invoke-RestMethod:ErrorAction'] = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Ok([string]$m) { Write-Host '  ok   ' -ForegroundColor Green -NoNewline; Write-Host $m }
function Info([string]$m) { Write-Host "  ..   $m" }
function Fail([string]$m) { Write-Host '  FAIL ' -ForegroundColor Red -NoNewline; Write-Host $m; exit 1 }
function Ask([string]$m) {
  if ($Yes) { return $true }
  $r = Read-Host "  ??   $m [y/N]"
  return ($r -match '^[Yy]$')
}
function Have([string]$cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path {
  # winget installs update the registry PATH, not this session's.
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Winget-Install([string]$id, [string]$what) {
  if (-not (Have winget)) { Fail "winget missing. Install 'App Installer' from the Microsoft Store, or install $what by hand." }
  & winget install --id $id -e --silent --accept-source-agreements --accept-package-agreements
  if ($LASTEXITCODE -ne 0) { Fail "winget install $id failed (exit $LASTEXITCODE)." }
  Refresh-Path
}

Write-Host '== base tools'
if (-not (Have git)) {
  if (Ask 'git not found. Install Git for Windows with winget?') { Winget-Install 'Git.Git' 'Git' } else { Fail 'git required.' }
}
Ok (& git --version)
$gitName = (& git config user.name) 2>$null
if (-not $gitName) { Fail "git user.name not set. Run: git config --global user.name 'Your Name' (and user.email)" }
Ok "git user: $gitName"

# Python 3.11+ through the py launcher (python.exe on PATH is often the Microsoft Store stub).
function Find-Python {
  if (Have py) {
    foreach ($v in '3.13', '3.12', '3.11') {
      & py "-$v" -c 'import sys' 2>$null
      if ($LASTEXITCODE -eq 0) { return @('py', "-$v") }
    }
  }
  return $null
}
$Py = Find-Python
if (-not $Py) {
  if (Ask 'Python 3.11+ not found. Install Python 3.12 with winget?') { Winget-Install 'Python.Python.3.12' 'Python 3.12'; $Py = Find-Python }
  if (-not $Py) { Fail 'Python 3.11+ required (https://www.python.org/downloads/, tick "py launcher").' }
}
$PyExe = $Py[0]; $PyArgs = @($Py[1])
Ok ("python " + (& $PyExe @PyArgs -c 'import platform; print(platform.python_version())'))

if (-not (Have gh)) {
  if (Ask 'GitHub CLI (gh) not found. Install it with winget?') { Winget-Install 'GitHub.cli' 'GitHub CLI' } else { Fail 'gh required.' }
}
& gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Fail 'gh not logged in. Run: gh auth login' }
Ok ("gh logged in as " + (& gh api user -q .login))

Write-Host '== Lemonade'
function Find-Lemonade {
  $c = Get-Command lemonade -ErrorAction SilentlyContinue
  if ($c) { return $c.Source }
  $dir = Join-Path $env:LOCALAPPDATA 'lemonade_server'
  if (Test-Path $dir) {
    $exe = Get-ChildItem $dir -Recurse -Filter 'lemonade.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($exe) { return $exe.FullName }
  }
  return $null
}
$Lemonade = Find-Lemonade
$installedDir = Join-Path $env:LOCALAPPDATA 'lemonade_server'
if (-not $Lemonade -and -not (Test-Path $installedDir)) {
  if (Ask 'Lemonade not installed. Install AMD.LemonadeServer with winget (per user, no admin)?') {
    Winget-Install 'AMD.LemonadeServer' 'Lemonade (https://lemonade-server.ai)'
    $Lemonade = Find-Lemonade
  } else {
    Fail 'Lemonade required. Get it from https://lemonade-server.ai'
  }
}
if ($Lemonade) { Ok "lemonade CLI: $Lemonade" } else { Info 'lemonade CLI not found; using the server API instead' }

Write-Host '== Python venv'
$VenvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
  & $PyExe @PyArgs -m venv .venv
  if ($LASTEXITCODE -ne 0) { Fail 'could not create .venv' }
  Info 'created .venv'
}
& $VenvPy -m pip install -q --upgrade pip
& $VenvPy -m pip install -q -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { Fail 'pip install -r requirements-dev.txt failed' }
Ok 'requirements (+ dev: pytest, ruff) installed in .venv'

Write-Host '== browser files (web\vendor, each checked against a pinned SHA-256)'
& $VenvPy scripts\fetch_vendor.py
if ($LASTEXITCODE -ne 0) { Fail 'scripts\fetch_vendor.py failed (see above)' }

& git config core.hooksPath .githooks
Ok 'git hooks on (.githooks: ruff on commit, no co-author lines)'

# Read the profile with the venv's PyYAML so PowerShell never parses YAML.
$ProfileFile = "profiles\$MachineProfile.yaml"
if (-not (Test-Path $ProfileFile)) { Fail "no such profile: $ProfileFile" }
$Url = (& $VenvPy -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))[''lemonade_url''].rstrip(''/''))' $ProfileFile).Trim()
$Models = @(& $VenvPy -c 'import sys, yaml; print(chr(10).join(dict.fromkeys(yaml.safe_load(open(sys.argv[1]))[''models''].values())))' $ProfileFile | Where-Object { $_ })
# name -> {recipe, checkpoints}: models setup registers as user.<name> (see `custom:` in the profile)
$CustomJson = (& $VenvPy -c 'import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1])).get(''custom'') or {}))' $ProfileFile) -join ''
$Custom = $CustomJson | ConvertFrom-Json
$CustomNames = @($Custom.PSObject.Properties | ForEach-Object { $_.Name })

Write-Host "== Lemonade server ($Url)"
function Test-Health { try { Invoke-RestMethod "$Url/health" -TimeoutSec 3 | Out-Null; return $true } catch { return $false } }
$up = $false
for ($i = 0; $i -lt 20 -and -not $up; $i++) { $up = Test-Health; if (-not $up) { Start-Sleep -Seconds 2 } }
if (-not $up) { Fail "Lemonade server not answering at $Url/health. Start 'Lemonade Server' from the Start menu, then re-run." }
Ok 'server up'

# Backends (llama.cpp, Ryzen AI, whisper.cpp, ...) normally install on first use; do it now so the event needs no
# internet. Only the recipes this profile's models use. Needs the lemonade CLI.
$all = (Invoke-RestMethod "$Url/models?show_all=true").data
$recipes = @($all | Where-Object { $Models -contains $_.id } | ForEach-Object { $_.recipe } | Sort-Object -Unique)
if ($Lemonade) {
  $table = & $Lemonade backends 2>$null
  foreach ($r in $recipes) {
    $row = $table | Where-Object { $f = ($_.Trim() -split '\s+'); $f[0] -eq $r -and $f.Count -ge 5 -and $f[4] -eq 'installable' } | Select-Object -First 1
    if ($row) {
      $f = $row.Trim() -split '\s+'
      Info "installing backend $($f[0]):$($f[1])"
      & $Lemonade backends install "$($f[0]):$($f[1])"
    }
  }
  Ok ("backends ready: " + ($recipes -join ' '))
} else {
  Info ("backends install on first use: " + ($recipes -join ' ') + " (run each app once before the event)")
}

Write-Host "== models for profile '$MachineProfile' (pulled now so the event needs no internet)"
$known = @($all | ForEach-Object { $_.id })
foreach ($m in $Models) {
  if ($known -notcontains $m -and $CustomNames -notcontains $m) { Fail "model '$m' from $ProfileFile is not in Lemonade's model list. Fix the profile (see: lemonade list)." }
}
$lists = @()
if ($Bench) { $lists += 'bench' }
if ($Big) { $lists += 'big', 'extra' }
foreach ($list in $lists) {
  $extra = @(& $VenvPy -c 'import sys, yaml; print(chr(10).join(yaml.safe_load(open(sys.argv[1])).get(sys.argv[2]) or []))' $ProfileFile $list | Where-Object { $_ })
  foreach ($m in $extra) {
    if ($Models -contains $m) { continue }
    if ($known -notcontains $m -and $CustomNames -notcontains $m) { Info "$list model '$m' is not in this Lemonade's list, skipped"; continue }
    $Models += $m
  }
}
$downloaded = @((Invoke-RestMethod "$Url/models").data | ForEach-Object { $_.id })
foreach ($m in $Models) {
  if ($downloaded -contains $m) { Ok "$m (already downloaded)"; continue }
  Info "pulling $m"
  $c = if ($CustomNames -contains $m) { $Custom.$m } else { $null }
  if ($Lemonade) {
    if ($c) {
      $pullArgs = @("user.$m", '--recipe', $c.recipe)
      foreach ($p in $c.checkpoints.PSObject.Properties) { $pullArgs += '--checkpoint', $p.Name, $p.Value }
      foreach ($l in @($c.labels)) { if ($l) { $pullArgs += '--label', $l } }
      & $Lemonade pull @pullArgs
    } else {
      & $Lemonade pull $m
    }
    if ($LASTEXITCODE -ne 0) { Fail "lemonade pull $m failed" }
  } else {
    $req = if ($c) { @{ model_name = "user.$m"; recipe = $c.recipe; checkpoints = $c.checkpoints; labels = @($c.labels | Where-Object { $_ }) } } else { @{ model_name = $m } }
    $body = $req | ConvertTo-Json -Depth 4
    Invoke-RestMethod "$Url/pull" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 7200 | Out-Null
  }
  Ok $m
}

Write-Host '== check'
(Invoke-RestMethod "$Url/models").data | ForEach-Object { Write-Host "  - $($_.id)" }

Write-Host '== Lemonade router (user.Kit-Router: registers a definition, downloads nothing)'
& .venv\Scripts\python -m kit.router --profile $MachineProfile
if ($LASTEXITCODE -ne 0) { Info 'router not registered (see above); the kit works without it' }

Write-Host '== next'
Write-Host "  .venv\Scripts\python -m kit.smoke --profile $MachineProfile"
Write-Host "  .venv\Scripts\python -m kit --profile $MachineProfile      (then open http://127.0.0.1:8000)"
Write-Host 'setup ok'
