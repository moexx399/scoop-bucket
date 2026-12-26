# Installs one manifest from this working copy with Scoop and runs the program.
#   scripts\test_package.ps1 TOOL VERSION
param([string]$Tool, [string]$Version)
$ErrorActionPreference = "Stop"
$bucket = Join-Path $PSScriptRoot "..\bucket" | Resolve-Path

# From a manifest file Scoop can't find dependencies in this bucket, so install them first.
$manifest = Get-Content "$bucket\$Tool.json" -Raw | ConvertFrom-Json
foreach ($name in @($manifest.depends | Where-Object { $_ }) + $Tool) {
  $file = "$bucket\$name.json"
  if ($name -eq $Tool -and $manifest.depends) {
    # the dependency is installed already; Scoop would look for it in its main bucket
    $manifest.PSObject.Properties.Remove("depends")
    $file = Join-Path $env:RUNNER_TEMP "$name.json"
    $manifest | ConvertTo-Json -Depth 10 | Set-Content $file
  }
  scoop install $file   # checks the hash
  if ($LASTEXITCODE) { throw "scoop install $name failed" }
}

$out = if ($Tool -eq "vaultui") { vaultui -version | Out-String } else { & $Tool version | Out-String }
$out
if ($LASTEXITCODE) { throw "$Tool doesn't run" }
if ($out -notmatch "(^|\s)v?$([regex]::Escape($Version))(\s|$)") { throw "$Tool isn't version $Version" }
