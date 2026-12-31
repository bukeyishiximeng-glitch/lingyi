param(
    [ValidatePattern('^[A-Za-z0-9_-]+$')]
    [string]$Name = "LingYi",
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version = "0.6.9",
    [switch]$Lite,
    [switch]$LocalTest
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$distRoot = Join-Path $projectRoot "dist"
if ($LocalTest) {
    $distRoot = Join-Path $projectRoot "build\local-release"
}
$edition = if ($Lite) { "lite" } else { "full" }
$editionSuffix = if ($Lite) { "-lite" } else { "" }
$releaseRoot = Join-Path $distRoot "$Name-$Version-win64$editionSuffix"
$buildRoot = Join-Path $projectRoot "build\pyinstaller-$Name-$Version$editionSuffix"
$outputDir = Join-Path $releaseRoot $Name
$zipPath = Join-Path $distRoot "$Name-$Version-win64$editionSuffix.zip"
$iconPath = Join-Path $projectRoot "web-demo\lingyi.ico"

if (-not (Test-Path -LiteralPath $python)) {
    throw "找不到项目虚拟环境中的 Python: $python"
}

Push-Location $projectRoot
try {
    @'
from pathlib import Path
from app.release_check import check_licenses

licenses = check_licenses(Path.cwd())
print(licenses.name, licenses.detail)
raise SystemExit(int(licenses.status == "error"))
'@ | & $python -X utf8 -
    if ($LASTEXITCODE -ne 0) {
        throw "发布许可证预检未通过"
    }
} finally {
    Pop-Location
}

$pythonLicense = & $python -c "from pathlib import Path; import sys; print(Path(sys.base_prefix) / 'LICENSE.txt')"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $pythonLicense -PathType Leaf)) {
    throw "找不到冻结运行时对应的 CPython 许可证"
}

$env:HF_HOME = Join-Path $projectRoot "models\whisper\huggingface"
$env:HF_HUB_CACHE = Join-Path $projectRoot "models\whisper\huggingface\hub"
$env:HUGGINGFACE_HUB_CACHE = $env:HF_HUB_CACHE
$env:PIP_CACHE_DIR = "D:\codex\pip-cache"
$env:TEMP = "D:\codex\temp"
$env:TMP = "D:\codex\temp"

New-Item -ItemType Directory -Path $distRoot -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $projectRoot "build") -Force | Out-Null
if ((Test-Path -LiteralPath $outputDir) -or (Test-Path -LiteralPath $zipPath)) {
    throw "版本输出已存在: $releaseRoot 或 $zipPath"
}

$whisperStage = Join-Path $buildRoot "whisper-$(New-Guid)"
& $python (Join-Path $projectRoot "scripts\stage_portable_whisper.py") $whisperStage
if ($LASTEXITCODE -ne 0) {
    throw "faster-whisper 便携构建准备失败"
}

$addData = @(
    @("pipeline\kokoro-game-lexicon.txt", "pipeline"),
    @("pipeline\game_glossary.json", "pipeline"),
    @("scripts\apply_update.ps1", "scripts"),
    @("scripts\sapi_tts_worker.ps1", "scripts"),
    @("virtual_audio\VBCABLE_Driver_Pack46.zip", "virtual_audio")
)

if (-not $Lite) {
    $addData += @(
        @("models\whisper\models--Systran--faster-whisper-small", "models\whisper\models--Systran--faster-whisper-small"),
        @("models\kokoro-v1_1", "models\kokoro-v1_1")
    )
    foreach ($package in @("translate-en_zh-1_9", "translate-zh_en-1_9")) {
        $packageDir = "models\argos\argos-packages\$package"
        foreach ($file in @("README.md", "metadata.json", "sentencepiece.model")) {
            $addData += ,@("$packageDir\$file", $packageDir)
        }
        $addData += ,@("$packageDir\model", "$packageDir\model")
    }
}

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
    "--paths", $whisperStage,
    "--paths", $projectRoot
)

foreach ($module in @(
    "pyaudiowpatch",
    "faster_whisper",
    "ctranslate2",
    "sentencepiece",
    "sherpa_onnx",
    "webview",
    "capture_system_or_process_audio"
)) {
    $args += @("--collect-all", $module)
}

foreach ($module in @(
    "av",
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
$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = $whisperStage
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败，退出码: $LASTEXITCODE"
    }
} finally {
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}

$multimediaFiles = Get-ChildItem -LiteralPath $outputDir -Recurse -Force |
    Where-Object { $_.Name -match '^(?:av\.libs|av(?:codec|device|filter|format|util)[-.].*|sw(?:resample|scale)[-.].*|libx26[45].*)$' }
if ($multimediaFiles) {
    throw "便携包中检测到 PyAV 或 FFmpeg 文件"
}

Copy-Item -LiteralPath (Join-Path $projectRoot "THIRD_PARTY_NOTICES.md") -Destination (Join-Path $outputDir "THIRD_PARTY_NOTICES.md") -Force
Copy-Item -LiteralPath (Join-Path $projectRoot "docs\package-readme.md") -Destination (Join-Path $outputDir "使用说明.md") -Force
$Version | Set-Content -LiteralPath (Join-Path $outputDir "_internal\release-version.txt") -Encoding ASCII
$edition | Set-Content -LiteralPath (Join-Path $outputDir "_internal\release-edition.txt") -Encoding ASCII
& $python (Join-Path $projectRoot "app\release_licenses.py") (Join-Path $projectRoot "THIRD_PARTY_NOTICES.md") (Join-Path $outputDir "third-party-licenses")
if ($LASTEXITCODE -ne 0) {
    throw "第三方许可证文件不完整"
}
Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $outputDir "third-party-licenses\CPython-LICENSE.txt")
foreach ($license in @("lucide.txt", "argos-opus-cc-by-4.0.txt", "argos-models.txt")) {
    Copy-Item -LiteralPath (Join-Path $projectRoot "docs\licenses\$license") -Destination (Join-Path $outputDir "third-party-licenses")
}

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

# Update dist\latest.json so the client updater can avoid api.github.com rate limits.
$manifestPath = Join-Path $distRoot "latest.json"
$manifestAssets = @()
foreach ($candidateName in @("$Name-$Version-win64-lite.zip", "$Name-$Version-win64.zip")) {
    $candidatePath = Join-Path $distRoot $candidateName
    if (Test-Path -LiteralPath $candidatePath -PathType Leaf) {
        $candidateHash = (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash.ToLowerInvariant()
        $candidateSize = (Get-Item -LiteralPath $candidatePath).Length
        $manifestAssets += [ordered]@{
            name                 = $candidateName
            browser_download_url = "https://github.com/bukeyishiximeng-glitch/lingyi/releases/download/v$Version/$candidateName"
            state                = "uploaded"
            digest               = "sha256:$candidateHash"
            size                 = [int64]$candidateSize
        }
    }
}
$manifest = [ordered]@{
    tag_name = "v$Version"
    version  = $Version
    assets   = $manifestAssets
}
$manifestJson = $manifest | ConvertTo-Json -Depth 5
[IO.File]::WriteAllText($manifestPath, $manifestJson + "`n", [Text.UTF8Encoding]::new($false))

$folderSize = (Get-ChildItem -LiteralPath $outputDir -Recurse -File | Measure-Object Length -Sum).Sum
$zipSize = (Get-Item -LiteralPath $zipPath).Length
Write-Host ""
if ($LocalTest) {
    Write-Host "本地验证包已生成，仅供测试"
} else {
    Write-Host "发布包已生成"
}
Write-Host "  目录: $outputDir"
Write-Host "  压缩包: $zipPath"
Write-Host "  目录大小: $([math]::Round($folderSize / 1MB, 1)) MB"
Write-Host "  压缩包大小: $([math]::Round($zipSize / 1MB, 1)) MB"
