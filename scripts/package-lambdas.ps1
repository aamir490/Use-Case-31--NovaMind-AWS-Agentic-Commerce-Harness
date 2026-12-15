param(
  [string]$Python = "python",
  [string]$Architecture = "x86_64"
)
$ErrorActionPreference = "Stop"
$project = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$stageRoot = Join-Path $project ".package-stage"
$artifactRoot = Join-Path $project "dist\packages"
$manifestPath = Join-Path $project "_audit\deployment\phase03f_packaging_manifest.json"
if ($Architecture -ne "x86_64") { throw "Only the reviewed Lambda x86_64 package target is configured." }
$workspacePrefix = $project.TrimEnd('\') + '\'
if (-not ([IO.Path]::GetFullPath($stageRoot)).StartsWith($workspacePrefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Refusing to clear staging path outside project workspace." }
if (Test-Path -LiteralPath $stageRoot) { Remove-Item -LiteralPath $stageRoot -Recurse -Force }
New-Item -ItemType Directory -Path $stageRoot,$artifactRoot -Force | Out-Null
$target = Join-Path $stageRoot "site"
New-Item -ItemType Directory -Path $target -Force | Out-Null
& $Python -m pip install --quiet --progress-bar off --no-compile --disable-pip-version-check --only-binary=:all: --platform manylinux2014_x86_64 --implementation cp --python-version 3.12 --abi cp312 --target $target --requirement (Join-Path $project "backend\requirements-lambda.lock")
if ($LASTEXITCODE -ne 0) { throw "Linux dependency installation failed with exit code $LASTEXITCODE" }
Copy-Item -LiteralPath (Join-Path $project "backend\commerce") -Destination $target -Recurse
$caches = Get-ChildItem -LiteralPath $target -Directory -Filter "__pycache__" -Recurse
foreach ($cache in $caches) { Remove-Item -LiteralPath $cache.FullName -Recurse -Force }
$bytecode = Get-ChildItem -LiteralPath $target -File -Recurse | Where-Object { $_.Extension -in @(".pyc", ".pyo") }
foreach ($file in $bytecode) { Remove-Item -LiteralPath $file.FullName -Force }
foreach ($module in @("api","worker","tools","hooks")) {
    if (-not (Test-Path (Join-Path $target "commerce\$module.py") -PathType Leaf)) {
        throw "Missing required module: $module"
    }
}
if (-not (Test-Path (Join-Path $target "boto3\__init__.py") -PathType Leaf)) {
    throw "Missing packaged boto3 dependency"
}
Write-Host "Staging content verification: PASS"
$entries = @()
foreach ($name in @("api","worker","tools","hooks")) {
  $zipPath = Join-Path $artifactRoot "novamind-commerce-dev-$name.zip"
  if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
  & $Python (Join-Path $PSScriptRoot "build_lambda_zip.py") $target $zipPath
  if ($LASTEXITCODE -ne 0) { throw "ZIP build failed for $name with exit code $LASTEXITCODE" }
  $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
  $entries += [pscustomobject]@{name=$name;handler="commerce.$name.lambda_handler";runtime="python3.12";architecture="x86_64";path=(Resolve-Path $zipPath).Path;bytes=(Get-Item $zipPath).Length;sha256=$hash;dependencies=(Get-Content (Join-Path $project "backend\requirements-lambda.lock"))}
}
New-Item -ItemType Directory -Path (Split-Path $manifestPath) -Force | Out-Null
[pscustomobject]@{generated_at_utc=[DateTime]::UtcNow.ToString("o");target="manylinux2014_x86_64 CPython 3.12";packages=$entries;excludes=@("_audit", "source secrets", "frontend artifacts")} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding utf8
Write-Output "Created $($entries.Count) Linux Lambda packages."

