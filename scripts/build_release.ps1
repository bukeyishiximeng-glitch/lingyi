param(
    [ValidatePattern('^[A-Za-z0-9_-]+$')]
    [string]$Name = "LingYi",
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version = "0.6.3"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$distRoot = Join-Path $projectRoot "dist"
$releaseRoot = Join-Path $distRoot "$Name-$Version-win64"
$buildRoot = Join-Path $projectRoot "build\pyinstaller-$Name-$Version"
$outputDir = Join-Path $releaseRoot $Name
$zipPath = Join-Path $distRoot "$Name-$Version-win64.zip"
$iconPath = Join-Path $projectRoot "web-demo\lingyi.ico"

if (-not (Test-Path -LiteralPath $python)) {
    throw "找不到项目虚拟环境中的 Python: $python"
}

$env:HF_HOME = Join-Path $projectRoot "models\whisper\huggingface"
$env:HF_HUB_CACHE = Join-Path $projectRoot "models\whisper\huggingface\hub"
$env:HUGGINGFACE_HUB_CACHE = $env:HF_HUB_CACHE

New-Item -ItemType Directory -Path $distRoot -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $projectRoot "build") -Force | Out-Null
if ((Test-Path -LiteralPath $outputDir) -or (Test-Path -LiteralPath $zipPath)) {
    throw "版本输出已存在: $releaseRoot 或 $zipPath"
}

$addData = @(
    @("models\whisper\models--Systran--faster-whisper-small", "models\whisper\models--Systran--faster-whisper-small"),
    @("models\argos\argos-packages", "models\argos\argos-packages"),
    @("models\kokoro-v1_1", "models\kokoro-v1_1"),
    @("pipeline\kokoro-game-lexicon.txt", "pipeline"),
    @("models\melo-tts-zh_en", "models\melo-tts-zh_en"),
    @("scripts\sapi_tts_worker.ps1", "scripts"),
    @("virtual_audio\VBCABLE_Driver_Pack46.zip", "virtual_audio")
)

$args = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--windowed",
    "--onedir",
    "--name", $Name,
    "--icon", $iconPath,
    "--distpath", $releaseRoot,
    "--workpath", $buildRoot,
    "--specpath", $buildRoot,
    "--paths", $projectRoot
)

foreach ($module in @(
    "pyaudiowpatch",
    "faster_whisper",
    "ctranslate2",
    "sentencepiece",
    "sherpa_onnx",
    "webview",
    "capture_system_or_process_audio",
    "av"
)) {
    $args += @("--collect-all", $module)
}

foreach ($module in @(
    "argostranslate",
    "spacy",
    "thinc",
    "torch",
    "stanza",
    "transformers",
    "tensorflow",
    "sympy",
    "scipy",
    "pytest",
    "matplotlib",
    "IPython"
)) {
    $args += @("--exclude-module", $module)
}

foreach ($pair in $addData) {
    $source = Join-Path $projectRoot $pair[0]
    if (-not (Test-Path -LiteralPath $source)) {
        throw "缺少发布数据: $source"
    }
    $args += @("--add-data", "$source;$($pair[1])")
}

foreach ($page in @("index.html", "desktop-bridge.js", "overlay.html", "overlay-settings.html", "overlay.js", "lingyi.svg", "lingyi.ico")) {
    $source = Join-Path $projectRoot "web-demo\$page"
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        throw "缺少发布页面: $source"
    }
    $args += @("--add-data", "$source;web-demo")
}

$args += (Join-Path $projectRoot "app\launcher.py")

Push-Location $projectRoot
try {
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败，退出码: $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Copy-Item -LiteralPath (Join-Path $projectRoot "THIRD_PARTY_NOTICES.md") -Destination (Join-Path $outputDir "THIRD_PARTY_NOTICES.md") -Force
Copy-Item -LiteralPath (Join-Path $projectRoot "docs\package-readme.md") -Destination (Join-Path $outputDir "使用说明.md") -Force

# Never include user credentials or personal history in the release folder.
$forbiddenNames = @("app_settings.json", "history.json", ".env")
foreach ($forbidden in $forbiddenNames) {
    $found = Get-ChildItem -LiteralPath $outputDir -Recurse -Force -File -Filter $forbidden -ErrorAction SilentlyContinue
    if ($found) {
        $found | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
    }
}

$localSettingsPath = Join-Path $projectRoot "config\app_settings.json"
if (Test-Path -LiteralPath $localSettingsPath) {
    $secretData = Get-Content -LiteralPath $localSettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($property in @("baidu_api_key", "baidu_secret_key", "volc_api_key")) {
        $secret = [string]$secretData.$property
        if (-not [string]::IsNullOrWhiteSpace($secret)) {
            $leaks = Get-ChildItem -LiteralPath $outputDir -Recurse -Force -File |
                Where-Object { $_.Length -lt 10MB } |
                Select-String -SimpleMatch -Pattern $secret -List
            if ($leaks) {
                throw "检测到 API 密钥进入发布目录，已停止打包: $($property)"
            }
        }
    }
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $outputDir,
    $zipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $true
)
$zipHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash
"$zipHash  $(Split-Path -Leaf $zipPath)" |
    Set-Content -LiteralPath "$zipPath.sha256" -Encoding ASCII

$folderSize = (Get-ChildItem -LiteralPath $outputDir -Recurse -File | Measure-Object Length -Sum).Sum
$zipSize = (Get-Item -LiteralPath $zipPath).Length
Write-Host ""
Write-Host "发布完成:"
Write-Host "  目录: $outputDir"
Write-Host "  压缩包: $zipPath"
Write-Host "  目录大小: $([math]::Round($folderSize / 1MB, 1)) MB"
Write-Host "  压缩包大小: $([math]::Round($zipSize / 1MB, 1)) MB"
