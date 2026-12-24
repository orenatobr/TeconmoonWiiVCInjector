#!/usr/bin/env python3
"""Builds the Windows release: dist/TeconMoonWiiVCInjector-windows-x64.exe and its .sha256 sidecar.

One self-contained single-file exe: the app (Avalonia, .NET 10, with its runtime), and the tools it runs, bundled as content:
wit and getexttypepatcher (the Windows builds of the original app's tool pack), nfs2iso2nfs (the original's exe), the
NUSPacker and JNUSTool jars and a minimal Java runtime (jlink of Temurin 17). On the first run the exe unpacks itself
into %TEMP%\\.net (AppContext.BaseDirectory is that folder), where Tools.Root finds the tools folder.

It runs on macOS, Linux and Windows (Python 3.9+, the .NET 10 SDK and, off Windows, a JDK 17 for jdeps and jlink):

    python3 windows/package.py [--version 1.2.3] [--out dist] [--jdk17 /path/to/jdk17]

Everything it downloads is pinned and checked: the Windows JDK (SHA-256 below). The rest comes from this repository
(TOOLDIR.zip of the original app, windows/jar).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLDIR_ZIP = ROOT / "TeconMoon's WiiVC Injector" / "Resources" / "TOOLDIR.zip"
JAR_DIR = ROOT / "windows" / "jar"
APP_PROJECT = ROOT / "macos" / "TeconMoonWiiVCInjector"
EXE_NAME = "TeconMoonWiiVCInjector-windows-x64.exe"

# Temurin 17, Windows x64: the jmods give jlink the Windows classes. The version matches the openjdk@17 of Homebrew, since jlink wants the same one.
JDK_URL = "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.20.1%2B1/OpenJDK17U-jdk_x64_windows_hotspot_17.0.20.1_1.zip"
JDK_SHA256 = "e53a79c3c3d86865bd7e787903884331068e71321714ffd44f145785affc7cb0"

IS_WINDOWS = platform.system() == "Windows"


def log(msg: str) -> None:
    print(f"==> {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, expected_sha256: str) -> None:
    """Downloads url to dest and refuses it unless the SHA-256 matches."""
    log(f"download {url.rsplit('/', 1)[-1]}")
    with urllib.request.urlopen(url) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)
    got = sha256(dest)
    if got != expected_sha256:
        dest.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 mismatch for {url}: expected {expected_sha256}, got {got}")


def extract(z: zipfile.ZipFile, prefix: str, dest: Path, rename: dict[str, str] | None = None) -> int:
    """Copies the entries under prefix (a folder of the zip) into dest, keeping the layout. Returns how many files."""
    rename = rename or {}
    n = 0
    for info in z.infolist():
        if not info.filename.startswith(prefix):
            continue
        rel = info.filename[len(prefix):]
        if not rel:
            continue
        target = dest / rename.get(rel, rel)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        n += 1
    return n


def stage_tools(stage: Path, jdk_home: Path, win_jdk: Path) -> None:
    """Builds the tools folder the app expects (see Engine/Tools.cs): bin, nfs, jar, jre, BASE, DOL."""
    log("tools from the original tool pack (TOOLDIR.zip)")
    if not TOOLDIR_ZIP.exists():
        raise SystemExit(f"{TOOLDIR_ZIP} is missing")
    with zipfile.ZipFile(TOOLDIR_ZIP) as z:
        n = extract(z, "TOOLDIR/WIT/", stage / "bin")                                             # wit.exe and the Cygwin DLLs it needs
        with z.open("TOOLDIR/EXE/GetExtTypePatcher.exe") as src, open(stage / "bin" / "getexttypepatcher.exe", "wb") as out:
            shutil.copyfileobj(src, out)
        (stage / "nfs").mkdir(parents=True, exist_ok=True)
        with z.open("TOOLDIR/EXE/nfs2iso2nfs.exe") as src, open(stage / "nfs" / "nfs2iso2nfs.exe", "wb") as out:
            shutil.copyfileobj(src, out)
        n += extract(z, "TOOLDIR/BASE/", stage / "BASE")
        n += extract(z, "TOOLDIR/DOL/", stage / "DOL")
    for need in ("bin/wit.exe", "bin/getexttypepatcher.exe", "nfs/nfs2iso2nfs.exe", "BASE/setup.txt", "DOL/nintendont_default_autobooter.dol"):
        if not (stage / need).is_file():
            raise SystemExit(f"the tool pack has no {need}")

    log("jar")
    (stage / "jar").mkdir(parents=True, exist_ok=True)
    for jar in ("NUSPacker.jar", "JNUSTool.jar"):
        shutil.copy2(JAR_DIR / jar, stage / "jar" / jar)

    log("jre (jlink)")
    exe = ".exe" if IS_WINDOWS else ""
    jars = [str(stage / "jar" / j) for j in ("JNUSTool.jar", "NUSPacker.jar")]
    mods = subprocess.run([str(jdk_home / "bin" / f"jdeps{exe}"), "--multi-release", "17", "--ignore-missing-deps", "--print-module-deps", *jars],
                          check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run([str(jdk_home / "bin" / f"jlink{exe}"), "--module-path", str(win_jdk / "jmods"), "--add-modules", mods,
                    "--strip-debug", "--no-header-files", "--no-man-pages", "--compress=2", "--output", str(stage / "jre")], check=True)
    if not (stage / "jre" / "bin" / "java.exe").is_file():
        raise SystemExit("the runtime has no bin/java.exe: the jmods are not the Windows ones")


def find_host_jdk(arg: str | None, win_jdk: Path) -> Path:
    """The JDK whose jdeps and jlink are run: the downloaded one on Windows, a JDK 17 elsewhere."""
    if IS_WINDOWS:
        return win_jdk
    for cand in (arg, os.environ.get("JDK17_HOME"), os.environ.get("JAVA_HOME_17_X64")):
        if cand and (Path(cand) / "bin" / "jlink").exists():
            return Path(cand)
    mac = subprocess.run(["/usr/libexec/java_home", "-v", "17"], capture_output=True, text=True) if Path("/usr/libexec/java_home").exists() else None
    for cand in ([mac.stdout.strip()] if mac and mac.returncode == 0 else []) + [
            "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home", "/usr/lib/jvm/temurin-17-jdk-amd64", "/usr/lib/jvm/java-17-openjdk-amd64"]:
        if cand and (Path(cand) / "bin" / "jlink").exists():
            return Path(cand)
    raise SystemExit("a JDK 17 (for jdeps and jlink) was not found: pass --jdk17 <home> or set JDK17_HOME")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    version_file = ROOT / "VERSION"
    ap.add_argument("--version", default=version_file.read_text().strip() if version_file.exists() else "0.0.0")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--jdk17", help="JDK 17 home used for jdeps and jlink (not needed on Windows)")
    ap.add_argument("--keep-work", action="store_true", help="do not delete the working folder")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="wiivc-win-"))
    try:
        zip_path = work / "jdk.zip"
        download(JDK_URL, zip_path, JDK_SHA256)
        log("unpack the Windows JDK")
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(work / "jdk")
        zip_path.unlink()
        win_jdk = next((work / "jdk").iterdir())
        host_jdk = find_host_jdk(args.jdk17, win_jdk)

        stage = work / "stage" / "tools"
        stage_tools(stage, host_jdk, win_jdk)

        log(f"publish the app {args.version} (win-x64, single file)")
        pub = work / "pub"
        subprocess.run(["dotnet", "publish", str(APP_PROJECT), "-c", "Release", "-r", "win-x64", "--self-contained", "true",
                        "-p:PublishSingleFile=true", "-p:IncludeNativeLibrariesForSelfExtract=true", "-p:IncludeAllContentForSelfExtract=true",
                        "-p:EnableCompressionInSingleFile=true", "-p:DebugType=None", "-p:DebugSymbols=false",
                        f"-p:WiiVCWindowsTools={stage}", f"-p:Version={args.version}", "-o", str(pub), "-v", "q"], check=True)
        built = pub / "TeconMoonWiiVCInjector.exe"
        if not built.is_file():
            raise SystemExit(f"{built} was not produced")
        dest = out / EXE_NAME
        shutil.copy2(built, dest)
        digest = sha256(dest)
        # newline="\n": on Windows the default would write CRLF, and `shasum -c` / `sha256sum -c` would read the file name with a carriage return
        with open(out / (EXE_NAME + ".sha256"), "w", newline="\n") as sidecar:
            sidecar.write(f"{digest}  {EXE_NAME}\n")
        log(f"{dest} ({dest.stat().st_size / 1048576:.1f} MiB)\n    sha256 {digest}")
    finally:
        if args.keep_work:
            print(f"work folder kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
