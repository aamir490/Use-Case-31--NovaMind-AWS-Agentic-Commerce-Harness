[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$ExecuteChangeSet
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $ProjectRoot).Path
$expected = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
if ($root -ne $expected) { throw 'ProjectRoot must resolve to this checkout.' }
if ($ExecuteChangeSet) {
    throw 'Execution is intentionally unavailable in Phase 03R. Review the change set and obtain separate deployment approval before using an approved deployment workflow.'
}

Write-Output 'PLAN ONLY — no AWS API or mutation will be called.'
Write-Output "Stack candidate: NovaMindCommerceDev"
Write-Output "Root: $root"
Write-Output 'Preflight: validate templates, verify package SHA-256/ownership, review exact AWS account and resource ownership, then create and review a named change set only after separate approval.'

$lint = Join-Path $root 'backend/.venv/Scripts/cfn-lint.exe'
if (-not (Test-Path -LiteralPath $lint)) { throw 'Local cfn-lint is not installed in the project environment.' }
& $lint (Join-Path $root 'infrastructure/template.yaml') (Join-Path $root 'infrastructure/phase-b-harness.yaml')
if ($LASTEXITCODE -ne 0) { throw 'CloudFormation static validation failed.' }

$manifestPath = Join-Path $root '_audit/deployment/phase03r_packaging_manifest.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$rootPrefix = $root.TrimEnd('\') + '\'
foreach ($item in $manifest.packages) {
    $zipPath = [System.IO.Path]::GetFullPath($item.path)
    if (-not $zipPath.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { throw 'Package path escapes the checkout.' }
    if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) { throw "Package missing: $($item.name)" }
    $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $item.sha256) { throw "Package hash mismatch: $($item.name)" }
}
Write-Output "PASS — $($manifest.packages.Count) package hashes match."
Write-Output 'Plan complete. AWS account identity, deployed ownership, service quotas, change set and budget are intentionally not queried here.'
