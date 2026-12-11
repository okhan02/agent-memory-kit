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
$HookPattern = "(?s)\s*" + [regex]::Escape($StartMarker) + ".*?" + [regex]::Escape($EndMarker) + "\s*"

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
    $existing = if (Test-Path -LiteralPath $file) { ([string](Get-Content -LiteralPath $file -Raw)) + "" } else { "" }
    $cleaned = ([regex]::Replace($existing, $HookPattern, "`n`n")).Trim()
    $next = if ($cleaned) { "$hookBlock`n`n$cleaned`n" } else { "$hookBlock`n" }
    Set-Content -LiteralPath $file -Value $next -Encoding UTF8
    Write-Output "Synced hook: $file"
  }
}

function Invoke-UninstallHooks {
  foreach ($file in ($Targets | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $file)) { continue }
    $existing = ([string](Get-Content -LiteralPath $file -Raw)) + ""
    $cleaned = ([regex]::Replace($existing, $HookPattern, "`n`n")).Trim()
    if ($cleaned -ne $existing.Trim()) {
      $out = if ($cleaned) { "$cleaned`n" } else { "" }
      Set-Content -LiteralPath $file -Value $out -Encoding UTF8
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
    $content = ([string](Get-Content -LiteralPath $file -Raw)) + ""
    $hooked = $content.Contains($StartMarker) -and $content.Contains($EndMarker)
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