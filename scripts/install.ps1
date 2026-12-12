param(
  [ValidateSet("init", "sync", "status", "uninstall", "help")]
  [string]$Command = "sync",
  [string[]]$ExtraPaths = @(),
  [switch]$CreateDirs,
  [switch]$Purge
)

$ErrorActionPreference = "Stop"
$RepoSlug = if ($env:AGENT_MEMORY_REPO) { $env:AGENT_MEMORY_REPO } else { "okhan02/agent-memory-kit" }
$Ref = if ($env:AGENT_MEMORY_REF) { $env:AGENT_MEMORY_REF } else { "main" }
$RawBase = "https://raw.githubusercontent.com/$RepoSlug/$Ref"
$HomeDir = [Environment]::GetFolderPath("UserProfile")
$MemRoot = Join-Path $HomeDir ".agent-memory"
$StartMarker = "<!-- AGENT-MEMORY:START -->"
$EndMarker = "<!-- AGENT-MEMORY:END -->"
$MarkerPattern = '(?m)^(?:(?<start>' + [regex]::Escape($StartMarker) + ')|' +
  [regex]::Escape($EndMarker) + ')(?:\r?\n|\z)'

$Targets = @(
  (Join-Path $HomeDir ".config\opencode\AGENTS.md"),
  (Join-Path $HomeDir ".gemini\GEMINI.md"),
  (Join-Path $HomeDir ".gemini\AGENTS.md"),
  (Join-Path $HomeDir ".gemini\config\AGENTS.md"),
  (Join-Path $HomeDir ".codex\AGENTS.md"),
  (Join-Path $HomeDir ".claude\CLAUDE.md"),
  (Join-Path $HomeDir ".pi\agent\AGENTS.md"),
  (Join-Path $HomeDir ".codeium\windsurf\memories\global_rules.md")
) + $ExtraPaths

function Ensure-Template([string]$Name, [string]$Dest) {
  if (-not (Test-Path -LiteralPath $Dest)) {
    $content = (Invoke-RestMethod -Uri "$RawBase/templates/$Name" -UseBasicParsing).Trim()
    Set-Content -LiteralPath $Dest -Value ($content + "`n") -Encoding UTF8
  }
}

function Invoke-InitStore {
  New-Item -ItemType Directory -Path (Join-Path $MemRoot "_global\cases") -Force | Out-Null
  Ensure-Template "README.md" (Join-Path $MemRoot "README.md")
  Ensure-Template "MEMORY_PROTOCOL.md" (Join-Path $MemRoot "MEMORY_PROTOCOL.md")
  $idx = Join-Path $MemRoot "_global\index.md"
  if (-not (Test-Path -LiteralPath $idx)) {
    Set-Content -LiteralPath $idx -Value "# Global Error Index`n# Format: ID | Tool/Code | Keywords | Short Symptom`n" -Encoding UTF8
  }
}

function Read-AgentConfig([string]$File) {
  $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($File)
  $encoding = [System.Text.UTF8Encoding]::new($false)
  if (-not (Test-Path -LiteralPath $File)) {
    return @{ Path = $path; Text = ""; Encoding = $encoding }
  }
  $reader = [System.IO.StreamReader]::new($path, $encoding)
  try {
    $text = $reader.ReadToEnd()
    return @{ Path = $path; Text = $text; Encoding = $reader.CurrentEncoding }
  }
  finally {
    $reader.Dispose()
  }
}

function Remove-HookBlocks([string]$Content) {
  $blocks = [System.Collections.Generic.List[object]]::new()
  $start = -1
  $firstUnmatched = -1
  $lastStray = -1
  foreach ($marker in [regex]::Matches($Content, $MarkerPattern)) {
    if ($marker.Groups["start"].Success) {
      if ($start -ge 0 -and $firstUnmatched -lt 0) { $firstUnmatched = $start }
      $start = $marker.Index
    } elseif ($start -ge 0) {
      $blocks.Add(@{ Start = $start; End = $marker.Index + $marker.Length })
      $start = -1
    } else {
      $lastStray = $marker.Index
    }
  }

  $cleaned = [System.Text.StringBuilder]::new()
  $cursor = 0
  foreach ($block in $blocks) {
    # Keep pairs that shield an unmatched start from a later unmatched end.
    if ($firstUnmatched -ge 0 -and $firstUnmatched -lt $block.Start -and $block.Start -lt $lastStray) {
      continue
    }
    [void]$cleaned.Append($Content, $cursor, ($block.Start - $cursor))
    $cursor = $block.End
    if ($block.Start -eq 0) {
      if ($Content.IndexOf("`r`n", $cursor, [StringComparison]::Ordinal) -eq $cursor) { $cursor += 2 }
      elseif ($Content.IndexOf("`n", $cursor, [StringComparison]::Ordinal) -eq $cursor) { $cursor += 1 }
    }
  }
  [void]$cleaned.Append($Content, $cursor, ($Content.Length - $cursor))
  return $cleaned.ToString()
}

function Invoke-SyncHooks {
  Invoke-InitStore
  Set-Content -LiteralPath (Join-Path $MemRoot "README.md") -Value ((Invoke-RestMethod -Uri "$RawBase/templates/README.md" -UseBasicParsing).Trim() + "`n") -Encoding UTF8
  Set-Content -LiteralPath (Join-Path $MemRoot "MEMORY_PROTOCOL.md") -Value ((Invoke-RestMethod -Uri "$RawBase/templates/MEMORY_PROTOCOL.md" -UseBasicParsing).Trim() + "`n") -Encoding UTF8
  $hookBlock = (Invoke-RestMethod -Uri "$RawBase/templates/hook-block.md" -UseBasicParsing).Trim()
  foreach ($file in ($Targets | Select-Object -Unique)) {
    $parent = Split-Path -Parent $file
    if (-not (Test-Path -LiteralPath $parent)) {
      if ($CreateDirs) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
      else { continue }
    }
    $config = Read-AgentConfig $file
    $cleaned = Remove-HookBlocks $config.Text
    $next = if ($cleaned) { "$hookBlock`n`n$cleaned" } else { "$hookBlock`n" }
    [System.IO.File]::WriteAllText($config.Path, $next, $config.Encoding)
    Write-Output "Synced hook: $file"
  }
}

function Invoke-UninstallHooks {
  foreach ($file in ($Targets | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $file)) { continue }
    $config = Read-AgentConfig $file
    $cleaned = Remove-HookBlocks $config.Text
    if ($cleaned -cne $config.Text) {
      [System.IO.File]::WriteAllText($config.Path, $cleaned, $config.Encoding)
      Write-Output "Removed hook from: $file"
    }
  }
  if ($Purge -and (Test-Path -LiteralPath $MemRoot)) {
    Remove-Item -LiteralPath $MemRoot -Recurse -Force
    Write-Output "Deleted memory store: $MemRoot"
  }
}

function Invoke-ShowStatus {
  $exists = Test-Path -LiteralPath $MemRoot
  Write-Output "Memory store exists: $exists ($MemRoot)"
  foreach ($file in ($Targets | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $file)) { continue }
    $config = Read-AgentConfig $file
    $hooked = (Remove-HookBlocks $config.Text) -cne $config.Text
    $tag = if ($hooked) { "HOOKED" } else { "PLAIN " }
    Write-Output "[$tag] $file"
  }
}

switch ($Command) {
  "init"      { Invoke-InitStore }
  "sync"      { Invoke-SyncHooks }
  "status"    { Invoke-ShowStatus }
  "uninstall" { Invoke-UninstallHooks }
  default     { Write-Output "Usage: install.ps1 -Command [init|sync|status|uninstall] [-Purge] [-CreateDirs] [-ExtraPaths <path[]>]" }
}
