# Installs the latest TeconMoonWiiVCInjector release for the system it runs on:
#   Windows (x64)  the .exe in %LOCALAPPDATA%\Programs\TeconMoonWiiVCInjector, with a Start Menu shortcut
#   macOS / Linux with PowerShell  hands over to install.sh (macOS, Apple silicon)
#
#   irm https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.ps1 | iex
#
# Env (for tests and mirrors): WIIVC_RELEASE_URL (folder with the release files), WIIVC_INSTALL_DIR, WIIVC_NO_SHORTCUT=1.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # the progress bar of Invoke-WebRequest makes a big download many times slower
$repo = 'orenatobr/TeconmoonWiiVCInjector'
$base = if ($env:WIIVC_RELEASE_URL) { $env:WIIVC_RELEASE_URL } else { "https://github.com/$repo/releases/latest/download" }

# $IsWindows exists only in PowerShell 6 and later; Windows PowerShell 5.1 is always Windows
$onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or ($IsWindows -eq $true)
if (-not $onWindows) {
    if ($IsMacOS -eq $true) {
        & bash -c "curl -fsSL https://raw.githubusercontent.com/$repo/main/install.sh | bash"
        if ($LASTEXITCODE -ne 0) { throw "install.sh failed ($LASTEXITCODE)" }
        return
    }
    throw "Unsupported system. TeconMoonWiiVCInjector has a macOS (Apple silicon) app and a Windows (x64) exe."
}
if ($env:PROCESSOR_ARCHITECTURE -notin @('AMD64', 'x86') -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') {
    throw "This release is for Windows x64; this is $($env:PROCESSOR_ARCHITECTURE)."
}

$exe = 'TeconMoonWiiVCInjector-windows-x64.exe'
$dest = if ($env:WIIVC_INSTALL_DIR) { $env:WIIVC_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\TeconMoonWiiVCInjector' }
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('wiivc-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
try {
    Write-Host "Downloading $exe ..."
    Invoke-WebRequest -UseBasicParsing -Uri "$base/$exe" -OutFile (Join-Path $tmp $exe)
    Invoke-WebRequest -UseBasicParsing -Uri "$base/$exe.sha256" -OutFile (Join-Path $tmp "$exe.sha256")
    $want = ((Get-Content (Join-Path $tmp "$exe.sha256") -TotalCount 1) -split '\s+')[0]
    $got = (Get-FileHash -Algorithm SHA256 (Join-Path $tmp $exe)).Hash
    if ($got -ne $want) { throw "SHA-256 mismatch for $exe, aborting" }

    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $target = Join-Path $dest 'TeconMoonWiiVCInjector.exe'
    try { Copy-Item -Force (Join-Path $tmp $exe) $target }
    catch { throw "Could not replace the installed app: close TeconMoonWiiVCInjector and run this again. ($($_.Exception.Message))" }

    if (-not $env:WIIVC_NO_SHORTCUT) {
        $lnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'TeconMoonWiiVCInjector.lnk'
        $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
        $s.TargetPath = $target
        $s.WorkingDirectory = $dest
        $s.Save()
    }
    Write-Host "Installed: $target"
}
finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
