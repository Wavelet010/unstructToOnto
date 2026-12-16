[CmdletBinding()]
param(
    [string]$BaseImage = "lightrag-base:latest",
    [string]$TargetImage = "unstruct-to-onto:b16ac4e-amd64",
    [string]$BundleName = "unstruct-to-onto-b16ac4e-linux-amd64-offline-v2",
    [string]$OutputRoot = "",
    [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$repoParent = Split-Path -Parent $repoRoot
if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
    $OutputRoot = Join-Path $repoParent "unstructToOnto-offline-dist"
}
$templateDir = Join-Path $PSScriptRoot "offline-docker24-amd64"
$bundleDir = Join-Path $OutputRoot $BundleName

function Invoke-Docker {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)

    & docker @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($Arguments -join ' ') failed with exit code $LASTEXITCODE."
    }
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker CLI was not found. Start Docker Desktop and rerun this script."
}

Invoke-Docker version

if (-not $SkipBuild) {
    Write-Host "Building the final Linux/amd64 runtime image from the current working tree..."
    Invoke-Docker build `
        --platform linux/amd64 `
        --provenance=false `
        --pull=false `
        --build-arg "BASE_IMAGE=$BaseImage" `
        --file (Join-Path $PSScriptRoot "Dockerfile.windows-local") `
        --tag $TargetImage `
        $repoRoot
}

$platform = (& docker image inspect --format "{{.Os}}/{{.Architecture}}" $TargetImage).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "Cannot inspect image '$TargetImage'. Build it first or omit -SkipBuild."
}
if ($platform -ne "linux/amd64") {
    throw "Image '$TargetImage' has platform '$platform'; expected linux/amd64."
}

Write-Host "Verifying the actual server with container networking disabled..."
$verifyContainer = "unstruct-to-onto-offline-verify-$PID"
$verifyReady = $false
try {
    Invoke-Docker run `
        --detach `
        --name $verifyContainer `
        --pull never `
        --network none `
        --tmpfs "/app/data/rag_storage:uid=1000,gid=1000" `
        --tmpfs "/app/data/inputs:uid=1000,gid=1000" `
        --tmpfs "/app/data/prompts:uid=1000,gid=1000" `
        --env HOST=127.0.0.1 `
        --env PORT=9621 `
        --env WORKING_DIR=/app/data/rag_storage `
        --env INPUT_DIR=/app/data/inputs `
        --env PROMPT_DIR=/app/data/prompts `
        --env LLM_BINDING=openai `
        --env LLM_BINDING_HOST=http://127.0.0.1:9/v1 `
        --env LLM_BINDING_API_KEY=offline-verification `
        --env LLM_MODEL=offline-verification `
        --env EMBEDDING_BINDING=openai `
        --env EMBEDDING_BINDING_HOST=http://127.0.0.1:9/v1 `
        --env EMBEDDING_BINDING_API_KEY=offline-verification `
        --env EMBEDDING_MODEL=offline-verification `
        --env EMBEDDING_DIM=1024 `
        --env RERANK_BINDING=null `
        --env RERANK_BY_DEFAULT=false `
        $TargetImage

    for ($attempt = 1; $attempt -le 90; $attempt++) {
        $savedProbeErrorAction = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & docker exec $verifyContainer python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9621/health', timeout=3).read()" 2>&1 | Out-Null
            $probeExit = $LASTEXITCODE
            $running = (& docker container inspect --format "{{.State.Running}}" $verifyContainer 2>$null).Trim()
            $inspectExit = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $savedProbeErrorAction
        }

        if ($probeExit -eq 0) {
            $verifyReady = $true
            break
        }

        if ($inspectExit -ne 0 -or $running -ne "true") {
            & docker container logs --tail 200 $verifyContainer
            throw "Offline verification container stopped during startup."
        }
        Start-Sleep -Seconds 2
    }

    if (-not $verifyReady) {
        & docker container logs --tail 200 $verifyContainer
        throw "Service did not become healthy with container networking disabled."
    }
    Write-Host "Offline server startup verification passed."
}
finally {
    $savedCleanupErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & docker container rm --force $verifyContainer 2>&1 | Out-Null
    }
    finally {
        $ErrorActionPreference = $savedCleanupErrorAction
    }
}

if (Test-Path -LiteralPath $bundleDir) {
    throw "Output directory already exists: $bundleDir`nUse a different -BundleName. Existing output was not changed."
}

New-Item -ItemType Directory -Path $bundleDir -Force | Out-Null

$filesToCopy = @(
    "start.sh",
    "stop.sh",
    "status.sh",
    "logs.sh",
    "verify-offline.sh",
    "README.md",
    "config.env.example"
)
foreach ($file in $filesToCopy) {
    Copy-Item -LiteralPath (Join-Path $templateDir $file) -Destination (Join-Path $bundleDir $file)
}
Copy-Item -LiteralPath (Join-Path $templateDir "config.env.example") -Destination (Join-Path $bundleDir "config.env")

$tarPath = Join-Path $bundleDir "image.tar"
$gzipPath = Join-Path $bundleDir "image.tar.gz"

Write-Host "Saving image '$TargetImage'..."
Invoke-Docker image save --output $tarPath $TargetImage

Write-Host "Compressing image archive..."
$inputStream = [System.IO.File]::OpenRead($tarPath)
$outputStream = [System.IO.File]::Create($gzipPath)
try {
    $gzipStream = New-Object System.IO.Compression.GZipStream(
        $outputStream,
        [System.IO.Compression.CompressionMode]::Compress
    )
    try {
        $inputStream.CopyTo($gzipStream)
    }
    finally {
        $gzipStream.Dispose()
    }
}
finally {
    $inputStream.Dispose()
    $outputStream.Dispose()
}
Remove-Item -LiteralPath $tarPath

$imageId = (& docker image inspect --format "{{.Id}}" $TargetImage).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "Cannot read image ID for '$TargetImage'."
}
$archiveHash = (Get-FileHash -LiteralPath $gzipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$archiveSize = (Get-Item -LiteralPath $gzipPath).Length

[System.IO.File]::WriteAllText(
    (Join-Path $bundleDir "SHA256SUMS"),
    "$archiveHash  image.tar.gz`n",
    [System.Text.Encoding]::ASCII
)

$imageInfo = @(
    "image=$TargetImage"
    "image_id=$imageId"
    "platform=$platform"
    "source_revision=b16ac4e5ffe41f1d1695aa73196fdd9f6c69056f"
    "offline_network_none_verified=true"
    "archive_bytes=$archiveSize"
    "archive_sha256=$archiveHash"
) -join "`n"
[System.IO.File]::WriteAllText(
    (Join-Path $bundleDir "image-info.txt"),
    "$imageInfo`n",
    [System.Text.Encoding]::UTF8
)

Write-Host ""
Write-Host "Offline bundle created successfully:"
Write-Host $bundleDir
Write-Host "Platform: $platform"
Write-Host "Archive size: $archiveSize bytes"
Write-Host "The target machine only needs Docker. Edit config.env, then run: sh ./start.sh"
