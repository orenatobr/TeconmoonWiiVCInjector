#!/bin/bash
# Builds dist/TeconMoonWiiVCInjector.app (arm64, self-contained, ad-hoc signed), a zip and its .sha256 sidecar.
# Upload both files to the release: install.sh downloads the .sha256 too and stops with a 404 if it is missing.
# Env: VERSION (default: the VERSION file at the root of the repository), TOOLS_SRC (dir with bin jar BASE DOL share; default: the local
# tcmoon-mac/tools), JDK_HOME (default openjdk@17 from Homebrew). nfs2iso2nfs is downloaded and built here.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${VERSION:-$(cat "$ROOT/VERSION" 2>/dev/null || echo 1.0.0)}"
TOOLS_SRC="${TOOLS_SRC:-/Volumes/Renato/Wii U/tcmoon-mac/tools}"
JDK_HOME="${JDK_HOME:-$(/usr/libexec/java_home -v 17 2>/dev/null || echo /opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home)}"
DIST="$ROOT/dist"
APP="$DIST/TeconMoonWiiVCInjector.app"
RES="$APP/Contents/Resources"
TOOLS="$RES/tools"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

rm -rf "$APP" "$DIST/TeconMoonWiiVCInjector-macos-arm64.zip" "$DIST/TeconMoonWiiVCInjector-macos-arm64.zip.sha256"
mkdir -p "$APP/Contents/MacOS" "$TOOLS"/{bin,jar}

echo "==> publish app"
dotnet publish "$ROOT/macos/TeconMoonWiiVCInjector" -c Release -r osx-arm64 --self-contained true -p:Version="$VERSION" -o "$WORK/app" -v q
# Managed dlls in Contents/MacOS break `codesign --verify --strict` (unsigned subcomponents), so the
# app lives in Resources/app and MacOS/TeconMoonWiiVCInjector is a tiny launcher that execs it.
mkdir -p "$RES/app"
cp -R "$WORK/app/." "$RES/app/"
rm -f "$RES/app/"*.pdb
cat > "$APP/Contents/MacOS/TeconMoonWiiVCInjector" <<'LAUNCH'
#!/bin/bash
exec "$(cd "$(dirname "$0")/../Resources/app" && pwd)/TeconMoonWiiVCInjector" "$@"
LAUNCH
chmod +x "$APP/Contents/MacOS/TeconMoonWiiVCInjector"

echo "==> Info.plist + icon"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>TeconMoonWiiVCInjector</string>
<key>CFBundleDisplayName</key><string>TeconMoonWiiVCInjector</string>
<key>CFBundleIdentifier</key><string>com.orenatobr.wiivcinjector</string>
<key>CFBundleExecutable</key><string>TeconMoonWiiVCInjector</string>
<key>CFBundleIconFile</key><string>TeconMoonWiiVCInjector</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>$VERSION</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
python3 "$ROOT/macos/make_icns.py" "$ROOT/TeconMoon's WiiVC Injector/WiiU.ico" "$RES/TeconMoonWiiVCInjector.icns"

echo "==> tools"
# copy without AppleDouble / .DS_Store (source may be exFAT)
cp_clean() { (cd "$1" && tar -cf - --exclude '._*' --exclude .DS_Store "${@:3}" .) | tar -xf - -C "$2"; }
for f in bin/wit bin/getexttypepatcher jar/JNUSTool.jar jar/NUSPacker.jar; do cp "$TOOLS_SRC/$f" "$TOOLS/$f"; done
for d in BASE DOL share; do mkdir -p "$TOOLS/$d"; cp_clean "$TOOLS_SRC/$d" "$TOOLS/$d"; done
chmod +x "$TOOLS/bin/"*

echo "==> nfs2iso2nfs (self-contained)"
# FIX94/nfs2iso2nfs v0.5.6, the version the original Windows app ships (its nfs2iso2nfs.exe has the same strings and
# the -horizontal, -instantcc and -nocc options). The older 0.5.4 fork this port first used lacks them. Pinned and checked.
NFS_COMMIT=b47a6bb5eb96a193928979f1540cf59b6151ec52
NFS_SHA256=609d06d154ed333793cc34d86b84aeec2dd4ad38d0c986e62323fb8e7428a0a4
mkdir -p "$WORK/nfs-src"
curl -fsSL "https://raw.githubusercontent.com/FIX94/nfs2iso2nfs/$NFS_COMMIT/Program.cs" -o "$WORK/nfs-src/Program.cs"
echo "$NFS_SHA256  $WORK/nfs-src/Program.cs" | shasum -a 256 -c - >/dev/null
cat > "$WORK/nfs-src/nfs2iso2nfs.csproj" <<'CSPROJ'
<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><AssemblyName>nfs2iso2nfs</AssemblyName></PropertyGroup></Project>
CSPROJ
sh "$(dirname "$0")/tools/patch_nfs_source.sh" "$WORK/nfs-src/Program.cs"
dotnet publish "$WORK/nfs-src" -c Release -r osx-arm64 --self-contained -p:PublishSingleFile=true -o "$TOOLS/nfs" -v q
rm -f "$TOOLS/nfs/"*.pdb

echo "==> jre (jlink)"
MODS="$("$JDK_HOME/bin/jdeps" --multi-release 17 --ignore-missing-deps --print-module-deps "$TOOLS/jar/JNUSTool.jar" "$TOOLS/jar/NUSPacker.jar")"
"$JDK_HOME/bin/jlink" --add-modules "$MODS" --strip-debug --no-header-files --no-man-pages --compress=2 --output "$TOOLS/jre"

find "$APP" \( -name '._*' -o -name .DS_Store \) -delete

# jlink copies read-only (0444) files; make them writable so users can run xattr -dr or delete the app
chmod -R u+w "$APP"

echo "==> codesign (ad-hoc)"
# sign every Mach-O (nested first), then the bundle
find "$APP/Contents/Resources" -type f | while read -r f; do
  if file -b "$f" | grep -q 'Mach-O'; then codesign --force -s - "$f" 2>/dev/null; fi
done
codesign --force -s - "$APP/Contents/MacOS/TeconMoonWiiVCInjector"
codesign --force --deep -s - "$APP"
codesign --verify --deep --strict "$APP" && echo "codesign verify OK"

echo "==> zip"
ditto -c -k --keepParent "$APP" "$DIST/TeconMoonWiiVCInjector-macos-arm64.zip"
(cd "$DIST" && shasum -a 256 TeconMoonWiiVCInjector-macos-arm64.zip > TeconMoonWiiVCInjector-macos-arm64.zip.sha256 && cat TeconMoonWiiVCInjector-macos-arm64.zip.sha256)
ls -lh "$DIST/TeconMoonWiiVCInjector-macos-arm64.zip"
