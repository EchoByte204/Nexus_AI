param([switch]$CleanOnly)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$assets = Join-Path $project '.nexus\generation'

function Remove-UnusedRuntimeTools($Runtime) {
    if (-not (Test-Path -LiteralPath $Runtime -PathType Container)) { return }
    $resolved = (Resolve-Path -LiteralPath $Runtime).Path
    if ($resolved -ne $Runtime -or -not $resolved.StartsWith("$assets\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Unexpected inference runtime path.'
    }
    if ((Get-Item -LiteralPath $resolved -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The inference runtime directory is a reparse point.'
    }
    $unused = @(
        'ggml-rpc-server.exe', 'llama-batched-bench.exe', 'llama-bench.exe', 'llama-cli.exe',
        'llama-completion.exe', 'llama-connect.exe', 'llama-fit-params.exe', 'llama-gemma3-cli.exe',
        'llama-gguf-split.exe', 'llama-imatrix.exe', 'llama-llava-cli.exe', 'llama-minicpmv-cli.exe',
        'llama-mtmd-cli.exe', 'llama-mtmd-debug.exe', 'llama-perplexity.exe', 'llama-quantize.exe',
        'llama-qwen2vl-cli.exe', 'llama-results.exe', 'llama-tokenize.exe', 'llama-tts.exe', 'llama.exe',
        'llama-batched-bench-impl.dll', 'llama-bench-impl.dll', 'llama-cli-impl.dll',
        'llama-completion-impl.dll', 'llama-fit-params-impl.dll', 'llama-perplexity-impl.dll',
        'llama-quantize-impl.dll'
    )
    $count = 0
    $bytes = 0
    foreach ($name in $unused) {
        $file = Join-Path $resolved $name
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { continue }
        $item = Get-Item -LiteralPath $file -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $bytes += $item.Length
        Remove-Item -LiteralPath $file
        $count++
    }
    if ($count) { Write-Output "Removed $count unused runtime tools ($([Math]::Round($bytes / 1MB, 1)) MiB)." }
}

function Get-VerifiedAsset($Url, $Destination, $Sha256) {
    if ((Test-Path -LiteralPath $Destination) -and
        (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -eq $Sha256) {
        return
    }
    $partial = "$Destination.partial"
    curl.exe --fail --location --retry 1 --connect-timeout 20 --max-time 900 --output $partial $Url
    if ($LASTEXITCODE -ne 0) { throw "Download failed for $([IO.Path]::GetFileName($Destination))." }
    if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Checksum mismatch for $([IO.Path]::GetFileName($Destination))."
    }
    Move-Item -LiteralPath $partial -Destination $Destination -Force
}

$runtime = Join-Path $assets 'llama-b12359'
$server = Join-Path $runtime 'llama-server.exe'
$model = Join-Path $assets 'qwen2.5-0.5b-instruct-q4_k_m.gguf'
if ($CleanOnly) {
    Remove-UnusedRuntimeTools $runtime
    exit 0
}
New-Item -ItemType Directory -Path $assets -Force | Out-Null
if (-not (Test-Path -LiteralPath $server -PathType Leaf)) {
    $archive = Join-Path $assets 'llama-b12359-bin-win-cpu-x64.zip'
    Get-VerifiedAsset 'https://github.com/ggml-org/llama.cpp/releases/download/b12359/llama-b12359-bin-win-cpu-x64.zip' $archive '837c1655e87df3b66989f4be33a792a1399c785bf259038dc75c900096683e69'
    Expand-Archive -LiteralPath $archive -DestinationPath $runtime -Force
    if (-not (Test-Path -LiteralPath $server -PathType Leaf)) { throw 'The local runtime is incomplete.' }
    Remove-Item -LiteralPath $archive
}
Remove-UnusedRuntimeTools $runtime
Get-VerifiedAsset 'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf' $model '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'

$keyFile = Join-Path $assets 'server.key'
if (-not (Test-Path -LiteralPath $keyFile)) {
    $localKey = python -c 'import secrets; print(secrets.token_urlsafe(32))'
    if ($LASTEXITCODE -ne 0 -or -not $localKey) { throw 'Could not create the local model key.' }
    Set-Content -LiteralPath $keyFile -Value $localKey -Encoding ascii -NoNewline
}

$serverArgs = @(
    '--model', $model, '--alias', 'nexus-qwen', '--host', '127.0.0.1', '--port', '8766',
    '--api-key-file', $keyFile, '--ctx-size', '4096', '--parallel', '1', '--threads', '4',
    '--n-gpu-layers', '0', '--no-webui', '--no-agent', '--no-context-shift', '--no-cache-prompt', '--log-disable'
)
Write-Output 'Starting the local answer model on 127.0.0.1:8766.'
& $server @serverArgs
exit $LASTEXITCODE
