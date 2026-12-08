[CmdletBinding()]
param(
    [string]$BaseImageTar = "D:\Code\2nine\lightrag-edp\fixed-pkg\images\lightrag-base_latest.tar",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $deployDir
$composeFile = Join-Path $deployDir "docker-compose.windows-local.yml"
$envFile = Join-Path $deployDir "windows-local.env"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker CLI was not found."
}

$savedErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
docker info *> $null
$dockerInfoExit = $LASTEXITCODE
$ErrorActionPreference = $savedErrorAction
if ($dockerInfoExit -ne 0) {
    throw "Docker Desktop Linux Engine is not available to this terminal. Start Docker Desktop and rerun this script."
}

try {
    $ollamaTags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
} catch {
    throw "Ollama is not reachable on http://127.0.0.1:11434. Start Ollama and rerun this script."
}

$modelNames = @($ollamaTags.models | ForEach-Object { $_.name })
foreach ($required in @("qwen3:8b", "bge-m3:latest")) {
    $baseName = $required -replace ":latest$", ""
    if (-not ($modelNames | Where-Object { $_ -eq $required -or $_ -eq $baseName -or $_ -like "${baseName}:*" })) {
        throw "Required Ollama model is missing: $required"
    }
}

$ErrorActionPreference = "Continue"
docker image inspect lightrag-base:latest *> $null
$imageInspectExit = $LASTEXITCODE
$ErrorActionPreference = $savedErrorAction
if ($imageInspectExit -ne 0) {
    $resolvedTar = [System.IO.Path]::GetFullPath($BaseImageTar)
    if (-not (Test-Path -LiteralPath $resolvedTar -PathType Leaf)) {
        throw "Offline base image was not found: $resolvedTar"
    }
    docker load --input $resolvedTar
    if ($LASTEXITCODE -ne 0) { throw "Failed to load lightrag-base:latest." }
}

foreach ($relative in @("data\rag_storage", "data\inputs", "data\prompts")) {
    New-Item -ItemType Directory -Path (Join-Path $projectRoot $relative) -Force | Out-Null
}

$composeArgs = @("compose", "--env-file", $envFile, "-f", $composeFile)
if (-not $SkipBuild) {
    & docker @composeArgs build --pull=false lightrag
    if ($LASTEXITCODE -ne 0) { throw "Docker image build failed." }
}

& docker @composeArgs up -d --no-build
if ($LASTEXITCODE -ne 0) { throw "Container startup failed." }

$healthUrl = "http://127.0.0.1:9623/health"
$ready = $false
for ($attempt = 1; $attempt -le 30; $attempt++) {
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 3
        if ($health.status -eq "healthy") { $ready = $true; break }
    } catch {
        Start-Sleep -Seconds 2
    }
}

if (-not $ready) {
    & docker @composeArgs logs --tail 120 lightrag
    throw "Service did not become healthy at $healthUrl."
}

Write-Host "unstructToOnto is running: http://127.0.0.1:9623/webui"
Write-Host "Health: $healthUrl"

