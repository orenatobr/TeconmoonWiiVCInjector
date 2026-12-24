#!/bin/bash
# Installs the latest TeconMoonWiiVCInjector release for the system it runs on:
#   macOS (Apple silicon)  the .app in /Applications, without the quarantine flag (Gatekeeper rejects the ad-hoc signed app otherwise)
#   Windows (Git Bash, MSYS2, Cygwin)  the .exe in %LOCALAPPDATA%\Programs\TeconMoonWiiVCInjector, with a Start Menu shortcut
# On Windows without a bash, use install.ps1.
#
#   curl -fsSL https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.sh | bash
#
# Env (for tests and mirrors): WIIVC_RELEASE_URL (folder with the release files), WIIVC_OS (Darwin or Windows), WIIVC_ARCH,
# WIIVC_APP_DIR (macOS, default /Applications), WIIVC_INSTALL_DIR (Windows), WIIVC_NO_SHORTCUT=1 (Windows).
set -euo pipefail
base="${WIIVC_RELEASE_URL:-https://github.com/orenatobr/TeconmoonWiiVCInjector/releases/latest/download}"
os="${WIIVC_OS:-$(uname -s)}"
arch="${WIIVC_ARCH:-$(uname -m)}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# download <file name>: the file and its .sha256 sidecar into $tmp, checked
fetch() {
  curl -fL --progress-bar -o "$tmp/$1" "$base/$1"
  curl -fsSL -o "$tmp/$1.sha256" "$base/$1.sha256"
  local want got
  want=$(cut -d" " -f1 "$tmp/$1.sha256")
  if command -v sha256sum >/dev/null 2>&1; then got=$(sha256sum "$tmp/$1" | cut -d" " -f1); else got=$(shasum -a 256 "$tmp/$1" | cut -d" " -f1); fi
  [ "$got" = "$want" ] || { echo "SHA-256 mismatch for $1, aborting" >&2; exit 1; }
}

case "$os" in
  Darwin)
    [ "$arch" = "arm64" ] || { echo "This release is for Apple silicon (arm64); this Mac is $arch." >&2; exit 1; }
    dest="${WIIVC_APP_DIR:-/Applications}"
    fetch TeconMoonWiiVCInjector-macos-arm64.zip
    ditto -x -k "$tmp/TeconMoonWiiVCInjector-macos-arm64.zip" "$tmp/out"
    app=$(find "$tmp/out" -maxdepth 2 -name 'TeconMoonWiiVCInjector.app' | head -1)
    rm -rf "$dest/TeconMoonWiiVCInjector.app" "$dest/WiiVCInjector.app"
    ditto "$app" "$dest/TeconMoonWiiVCInjector.app"
    xattr -dr com.apple.quarantine "$dest/TeconMoonWiiVCInjector.app" 2>/dev/null || true
    echo "Installed: $dest/TeconMoonWiiVCInjector.app"
    ;;
  MINGW*|MSYS*|CYGWIN*|Windows*)
    case "$arch" in x86_64|AMD64|amd64|i686) ;; *) echo "This release is for Windows x64; this is $arch." >&2; exit 1 ;; esac
    exe=TeconMoonWiiVCInjector-windows-x64.exe
    if [ -n "${WIIVC_INSTALL_DIR:-}" ]; then dest="$WIIVC_INSTALL_DIR"
    elif command -v cygpath >/dev/null 2>&1; then dest="$(cygpath -u "$LOCALAPPDATA")/Programs/TeconMoonWiiVCInjector"
    else dest="$LOCALAPPDATA/Programs/TeconMoonWiiVCInjector"; fi
    fetch "$exe"
    mkdir -p "$dest"
    cp -f "$tmp/$exe" "$dest/TeconMoonWiiVCInjector.exe" || { echo "Could not replace the installed app: close TeconMoonWiiVCInjector and run this again." >&2; exit 1; }
    if [ -z "${WIIVC_NO_SHORTCUT:-}" ] && command -v powershell.exe >/dev/null 2>&1; then
      target=$(command -v cygpath >/dev/null 2>&1 && cygpath -w "$dest/TeconMoonWiiVCInjector.exe" || echo "$dest/TeconMoonWiiVCInjector.exe")
      TARGET="$target" powershell.exe -NoProfile -Command '$lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "TeconMoonWiiVCInjector.lnk"; $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk); $s.TargetPath = $env:TARGET; $s.WorkingDirectory = Split-Path $env:TARGET; $s.Save()' >/dev/null
    fi
    echo "Installed: $dest/TeconMoonWiiVCInjector.exe"
    ;;
  *)
    echo "Unsupported system: $os. TeconMoonWiiVCInjector has a macOS (Apple silicon) app and a Windows (x64) exe." >&2
    exit 1
    ;;
esac
