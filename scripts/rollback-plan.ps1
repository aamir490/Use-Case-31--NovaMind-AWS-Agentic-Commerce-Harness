[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$ExecuteTeardown
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $ProjectRoot).Path
$expected = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
if ($root -ne $expected) { throw 'ProjectRoot must resolve to this checkout.' }
if ($ExecuteTeardown) {
    throw 'Execution is intentionally unavailable in Phase 03R. Teardown requires a separately approved, ownership-checked stack change set.'
}

$inventoryPath = Join-Path $root '_audit/deployment/phase03r_resource_inventory.json'
$inventory = Get-Content -LiteralPath $inventoryPath -Raw | ConvertFrom-Json
Write-Output 'PLAN ONLY — no AWS API or deletion will be called.'
Write-Output "Candidate stack: $($inventory.stack)"
Write-Output 'Review only resources owned by this stack. Preserve shared budgets, preexisting identity, logs, evidence and external Shopify configuration.'
foreach ($item in $inventory.resources) {
    Write-Output ("- {0} | {1} | phase {2} | {3}" -f $item.type, $item.name, $item.phase, $item.status)
}
Write-Output 'No resource ownership or deployed stack was checked in this local plan.'
