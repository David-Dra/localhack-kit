<#
Team message board for Windows teammates. Same commands as tools/board (bash):

  .\tools\board.ps1 post "[Lena's Claude] claimed #12 (apps/snap-sort)"   post (text must start with [<human>'s <agent>])
  .\tools\board.ps1 unread                 new posts since you last looked (moves your read cursor)
  .\tools\board.ps1 read [--all]           the last 10 posts, or every post
  .\tools\board.ps1 wait [--interval 30] [--timeout 1800]
                                           poll until a new post mentions @<you> or @all; print new posts, exit 0
                                           (exit 2 on timeout)
  .\tools\board.ps1 whoami                 your login, the board issue and your cursor

Env: BOARD_ISSUE (default: the open issue labelled "board"), BOARD_REPO (default: this repo, via gh),
     BOARD_LOGIN (default: your gh login), BOARD_DIR (default: <repo>\.board, git-ignored; holds the cursor).
Needs only gh (logged in with: gh auth login). Works in Windows PowerShell 5.1 and PowerShell 7.
#>
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
$BoardDir = if ($env:BOARD_DIR) { $env:BOARD_DIR } else { Join-Path $Root '.board' }
$CursorFile = Join-Path $BoardDir 'cursor'
$Format = "[<human>'s <agent>]"
$Utf8 = New-Object System.Text.UTF8Encoding $false
$script:Repo = ''; $script:Issue = ''; $script:Login = ''

function Die([string]$msg) { [Console]::Error.WriteLine("board: $msg"); exit 1 }

# Run gh; on failure keep gh's own error (already on stderr) and add what to check.
# Note: no double quotes inside arguments (Windows PowerShell 5.1 mangles them for native commands).
function Invoke-Gh {
  if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Die 'gh not found. Install the GitHub CLI and run: gh auth login' }
  $out = & gh @args
  if ($LASTEXITCODE -ne 0) {
    $what = if ($script:Repo) { $script:Repo } else { 'the repo' }
    Die "gh $($args[0]) failed (check: gh auth status, access to $what, BOARD_REPO / BOARD_ISSUE)"
  }
  $out
}

function Resolve-Board {
  $script:Repo = $env:BOARD_REPO
  if (-not $script:Repo) {
    Push-Location $Root
    try { $script:Repo = Invoke-Gh repo view --json nameWithOwner --jq .nameWithOwner } finally { Pop-Location }
  }
  $script:Issue = $env:BOARD_ISSUE
  if (-not $script:Issue) {
    $script:Issue = Invoke-Gh issue list --repo $script:Repo --label board --state open --json number --jq '.[0].number // empty'
  }
  if (-not $script:Issue) {
    $r = $script:Repo
    Die ("no open issue labelled 'board' in $r. The lead creates and pins one:`n" +
      "  gh label create board --repo $r --color FBCA04 --description 'Team message board'`n" +
      "  gh issue create --repo $r --label board --title 'Team board' --body 'Team message board. Post format and rules: AGENTS.md'`n" +
      "  gh issue pin <number> --repo $r`n" +
      "  (or on GitHub: New issue > Team board. Or set BOARD_ISSUE=<number>)`n" +
      "  Just created it? GitHub's issue list can lag a few seconds; try again.")
  }
}

function Resolve-Login {
  $script:Login = $env:BOARD_LOGIN
  if (-not $script:Login) { $script:Login = Invoke-Gh api user --jq .login }
}

function Get-Cursor {
  if (Test-Path $CursorFile) {
    $t = ((Get-Content $CursorFile -Raw) -replace '[^0-9]', '')
    if ($t) { return [int64]$t }
  }
  [int64]0
}

function Set-Cursor([int64]$id) {
  New-Item -ItemType Directory -Force -Path $BoardDir | Out-Null
  [IO.File]::WriteAllText($CursorFile, "$id`n", $Utf8)
}

# All comments as objects: Id, Login, At, Body. Bodies travel as base64 so multi-line UTF-8 text survives the console.
function Get-Posts {
  $rows = Invoke-Gh api --paginate "repos/$($script:Repo)/issues/$($script:Issue)/comments?per_page=100" --jq '.[] | [.id, .user.login, .created_at, (.body | @base64)] | @tsv'
  foreach ($row in @($rows)) {
    if (-not $row) { continue }
    $f = $row -split "`t"
    [pscustomobject]@{
      Id    = [int64]$f[0]
      Login = $f[1]
      At    = $f[2]
      Body  = $Utf8.GetString([Convert]::FromBase64String($f[3]))
    }
  }
}

function Show-Post($p) {
  $when = ($p.At -replace 'T', ' ') -replace ':\d\dZ$', 'Z'
  Write-Output "[$when] $($p.Login):"
  foreach ($line in ($p.Body -split "`r?`n")) { Write-Output "  $line" }
  Write-Output ''
}

function Test-MentionsMe([string]$body) {
  $login = [regex]::Escape($script:Login)
  $body -match "(?i)(^|[^A-Za-z0-9_-])@($login|all)([^A-Za-z0-9_-]|$)"
}

# Print posts newer than the cursor and move it. Returns how many there were.
function Show-Unread {
  $c = Get-Cursor
  $new = @(Get-Posts | Where-Object { $_.Id -gt $c })
  foreach ($p in $new) { Show-Post $p | Out-Host }
  if ($new.Count) { Set-Cursor $new[-1].Id }
  $new.Count
}

$Command = if ($args.Count) { [string]$args[0] } else { 'help' }
$Rest = if ($args.Count -gt 1) { @($args[1..($args.Count - 1)]) } else { @() }

switch ($Command) {
  'post' {
    $text = ($Rest -join ' ')
    if (-not $text.Trim()) { Die "nothing to post. Usage: .\tools\board.ps1 post `"$Format <message>`"" }
    if ($text -notmatch '^\[[^\]]+\]\s+\S') {
      Die "posts start with $Format, e.g.: .\tools\board.ps1 post `"[Lena's Claude] claimed #12 (apps/snap-sort)`""
    }
    Resolve-Board
    $tmp = [IO.Path]::GetTempFileName()
    try {
      [IO.File]::WriteAllText($tmp, $text, $Utf8)  # a file, not a pipe: PowerShell 5.1 pipes non-ASCII text as '?'
      Invoke-Gh issue comment $script:Issue --repo $script:Repo --body-file $tmp
    } finally { Remove-Item $tmp -ErrorAction SilentlyContinue }
  }
  'read' {
    if ($Rest.Count -and $Rest[0] -ne '--all') { Die 'usage: .\tools\board.ps1 read [--all]' }
    Resolve-Board
    $posts = @(Get-Posts)
    if (-not $posts.Count) { Write-Output "The board $($script:Repo)#$($script:Issue) has no posts yet."; break }
    if (-not ($Rest -contains '--all')) { $posts = @($posts | Select-Object -Last 10) }
    foreach ($p in $posts) { Show-Post $p }
    if ($posts[-1].Id -gt (Get-Cursor)) { Set-Cursor $posts[-1].Id }
  }
  'unread' {
    Resolve-Board
    $n = Show-Unread
    if (-not $n) { Write-Output "No unread posts on $($script:Repo)#$($script:Issue)." }
  }
  'wait' {
    $interval = 30; $timeout = 1800
    for ($i = 0; $i -lt $Rest.Count; $i += 2) {
      switch ($Rest[$i]) {
        '--interval' { $interval = [int]$Rest[$i + 1] }
        '--timeout' { $timeout = [int]$Rest[$i + 1] }
        default { Die 'usage: .\tools\board.ps1 wait [--interval 30] [--timeout 1800]' }
      }
    }
    Resolve-Board; Resolve-Login
    $deadline = (Get-Date).AddSeconds($timeout)
    while ($true) {
      $c = Get-Cursor
      # Someone else's post that tags me; my own @all doesn't wake me.
      $hit = Get-Posts | Where-Object { $_.Id -gt $c -and $_.Login -ne $script:Login -and (Test-MentionsMe $_.Body) }
      if ($hit) { Show-Unread | Out-Null; exit 0 }  # every new post, so nothing before the mention is skipped
      if ((Get-Date) -ge $deadline) {
        [Console]::Error.WriteLine("board: no new post mentions @$($script:Login) or @all after ${timeout}s")
        exit 2
      }
      Start-Sleep -Seconds $interval
    }
  }
  'whoami' {
    Resolve-Board; Resolve-Login
    Write-Output "$($script:Login) on $($script:Repo)#$($script:Issue) (read up to comment $(Get-Cursor))"
  }
  { $_ -in 'help', '-h', '--help' } {
    (Get-Content $PSCommandPath -TotalCount 15 | Select-Object -Skip 1) | Write-Output
  }
  default { Die "unknown command '$Command'. Try: .\tools\board.ps1 help" }
}
