param(
    [Parameter(Mandatory)]
    [int]$OwnerPid,
    [Parameter(Mandatory)]
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$ExpectedVersion
)

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$installRoot = Split-Path -Parent $workspace
$replacement = Join-Path $workspace 'ready\LingYi'
$backup = Join-Path $workspace 'rollback'
$executable = Join-Path $installRoot 'LingYi.exe'
$versionFile = '_internal\release-version.txt'
$managed = @('LingYi.exe', '_internal', 'third-party-licenses', 'THIRD_PARTY_NOTICES.md', '使用说明.md')
$saved = [Collections.Generic.List[string]]::new()
$installed = [Collections.Generic.List[string]]::new()
$guard = $null
$cleanWorkspace = $false

function Move-Entry([string]$From, [string]$To, [string]$Name) {
    $source = (Resolve-Path -LiteralPath (Join-Path $From $Name)).Path
    $destination = [IO.Path]::GetFullPath((Join-Path $To $Name))
    $prefix = $installRoot + [IO.Path]::DirectorySeparatorChar
    if (-not $source.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or
        -not $destination.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or
        $Name -notin $managed) {
        throw '更新文件路径无效。'
    }
    $item = Get-Item -LiteralPath $source -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "更新路径包含链接：$source"
    }
    if ($item.PSIsContainer) {
        [IO.Directory]::Move($source, $destination)
    } else {
        [IO.File]::Move($source, $destination)
    }
}

try {
    if ((Split-Path -Leaf $workspace) -notlike '.lingyi-update-*') {
        throw '更新工作目录无效。'
    }
    $owner = Get-Process -Id $OwnerPid -ErrorAction SilentlyContinue
    if ($owner -and $owner.Path -eq $executable -and -not $owner.WaitForExit(60000)) {
        throw '等待当前聆译退出超时。'
    }
    $guard = [IO.FileStream]::new(
        (Join-Path $installRoot '.lingyi-update.lock'),
        [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None,
        1, [IO.FileOptions]::DeleteOnClose
    )
    if (Get-Process -Name 'LingYi' -ErrorAction SilentlyContinue | Where-Object Path -eq $executable) {
        throw '请先关闭同一目录中正在运行的所有聆译窗口。'
    }
    $currentVersion = [version](Get-Content -LiteralPath (Join-Path $installRoot $versionFile) -Raw).Trim()
    $newVersion = [version](Get-Content -LiteralPath (Join-Path $replacement $versionFile) -Raw).Trim()
    if ($currentVersion -ne [version]$ExpectedVersion -or $newVersion -le $currentVersion) {
        throw '安装目录中的版本已变化，请重新检查更新。'
    }
    foreach ($name in $managed) {
        if (-not (Test-Path -LiteralPath (Join-Path $replacement $name))) {
            throw "更新包缺少文件：$name"
        }
    }
    New-Item -Path $backup -ItemType Directory | Out-Null
    foreach ($name in $managed) {
        if (Test-Path -LiteralPath (Join-Path $installRoot $name)) {
            Move-Entry $installRoot $backup $name
            $saved.Add($name)
        }
    }
    foreach ($name in $managed) {
        Move-Entry $replacement $installRoot $name
        $installed.Add($name)
    }

    $startInfo = [Diagnostics.ProcessStartInfo]::new($executable)
    $startInfo.WorkingDirectory = $installRoot
    $startInfo.UseShellExecute = $false
    $newProcess = [Diagnostics.Process]::Start($startInfo)
    if ($newProcess.WaitForExit(2000) -and $newProcess.ExitCode -ne 0) {
        throw "新版启动失败，退出码 $($newProcess.ExitCode)。"
    }
    $cleanWorkspace = $true
} catch {
    $reason = $_.Exception.Message
    try {
        foreach ($name in $installed) {
            Move-Entry $installRoot $replacement $name
        }
        foreach ($name in $saved) {
            Move-Entry $backup $installRoot $name
        }
        $cleanWorkspace = $true
    } catch {
        $reason += "`n恢复旧版失败。旧版备份目录：$backup`n$($_.Exception.Message)"
    }
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show($reason, '聆译 · 更新未完成', 'OK', 'Warning') | Out-Null
    exit 1
} finally {
    if ($guard) { $guard.Dispose() }
    if ($cleanWorkspace -and
        (Split-Path -Leaf $workspace) -like '.lingyi-update-*' -and
        (Resolve-Path -LiteralPath $workspace).Path.StartsWith(
            $installRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase
        )) {
        Set-Location -LiteralPath $installRoot
        [Environment]::CurrentDirectory = $installRoot
        try {
            [IO.Directory]::Delete($workspace, $true)
        } catch [IO.IOException], [UnauthorizedAccessException] {
            Write-Warning "无法清理更新工作目录：$workspace"
        }
    }
}
