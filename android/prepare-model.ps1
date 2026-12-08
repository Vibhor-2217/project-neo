$ErrorActionPreference = 'Stop'
$dir = Join-Path $PSScriptRoot 'app\model-assets'
$file = Join-Path $dir 'Qwen3-0.6B.litertlm'
$sha = 'c5f39b4191926786c3e6668b62af4d6eb15248dfc7a5348252a9b406f33f2108'
$revision = '8d42ab5f1db14cad987fac57aeb17d070f9e180d'
New-Item -ItemType Directory -Force $dir | Out-Null
if (-not (Test-Path $file)) {
    $part = "$file.$([guid]::NewGuid()).part"
    try {
        curl.exe --fail --silent --show-error --location --retry 2 "https://huggingface.co/litert-community/Qwen3-0.6B/resolve/$revision/Qwen3-0.6B.litertlm?download=true" -o $part
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash $part -Algorithm SHA256).Hash -ne $sha) { throw 'Model download failed verification.' }
        Move-Item -LiteralPath $part -Destination $file
    } finally { if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part } }
} elseif ((Get-FileHash $file -Algorithm SHA256).Hash -ne $sha) { throw "Model checksum mismatch: $file" }
curl.exe --fail --silent --show-error --location 'https://huggingface.co/Qwen/Qwen3-0.6B/raw/main/LICENSE' -o (Join-Path $dir 'LICENSE-Qwen.txt')
if ($LASTEXITCODE) { throw 'Could not obtain the model license.' }
Write-Output 'Qwen3 model ready for offline packaging.'
