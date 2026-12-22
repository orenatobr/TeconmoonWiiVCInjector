#!/usr/bin/env bash
# Copies the ready made card files that ship with the fork's release (teconmoon/*.ini and codes/*.gct of the release zip) into the app's assets, and
# records which release they come from in FORK-FILES.txt. The app puts them into the package of a GameCube game (Engine/PackageFiles.cs).
# The release zip holds more than the teconmoon/ folder of the repository: the repository has the files that carry fixes, the zip also has the
# settings and Gecko files of the games that were tried on the maintainer's console (Skies of Arcadia PAL, Fire Emblem...).
# Usage: sync-card-files.sh [Nintendont-x.y.zip]     (default: the zip of the latest release of orenatobr/Nintendont, through gh)
set -euo pipefail
DEST="$(cd "$(dirname "$0")/.." && pwd)/TeconMoonWiiVCInjector/Assets/nintendont-teconmoon"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
ZIP="${1:-}"
TAG="from $ZIP"
if [ -z "$ZIP" ]; then
  (cd "$WORK" && gh release download --repo orenatobr/Nintendont --pattern '*.zip')
  ZIP="$(ls "$WORK"/*.zip)"
  TAG="release $(gh release view --repo orenatobr/Nintendont --json tagName --jq .tagName)"
fi
mkdir -p "$WORK/x" && unzip -q "$ZIP" 'teconmoon/*.ini' 'codes/*.gct' -d "$WORK/x"
rm -rf "$DEST/teconmoon" "$DEST/codes"
mkdir -p "$DEST/teconmoon" "$DEST/codes"
cp "$WORK"/x/teconmoon/*.ini "$DEST/teconmoon/"
cp "$WORK"/x/codes/*.gct "$DEST/codes/"
{
  echo "# Card files of the release zip of github.com/orenatobr/Nintendont, written by macos/nintendont-teconmoon/sync-card-files.sh. Do not edit the files here."
  echo "source $TAG, zip sha256 $(shasum -a 256 "$ZIP" | cut -d' ' -f1)"
  (cd "$DEST" && shasum -a 256 teconmoon/*.ini codes/*.gct)
} > "$DEST/FORK-FILES.txt"
echo "synced $(ls "$DEST/teconmoon" | wc -l | tr -d ' ') ini and $(ls "$DEST/codes" | wc -l | tr -d ' ') gct files ($TAG)"
