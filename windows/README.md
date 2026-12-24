# Windows exe

`TeconMoonWiiVCInjector-windows-x64.exe` is the same app as the macOS one (Avalonia, .NET 10), as one self-contained file: no .NET, no Java, nothing to install first.

**Install** (PowerShell, or `install.sh` in Git Bash; both pick the right file for the system they run on):

    irm https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.ps1 | iex

It downloads the exe of the latest release, checks its SHA-256, puts it in `%LOCALAPPDATA%\Programs\TeconMoonWiiVCInjector` and adds a Start Menu shortcut. A file fetched this way does not get the "downloaded from the internet" mark, so SmartScreen does not stop it (the exe is not code signed). Downloaded by hand from the release page, it does: choose "More info" and "Run anyway".

## What is inside

| Tool | Where it comes from |
| --- | --- |
| `wit.exe` and its Cygwin DLLs, `getexttypepatcher.exe`, `nfs2iso2nfs.exe` | `TeconMoon's WiiVC Injector/Resources/TOOLDIR.zip`, the tool pack of the original Windows app (wit v3.04a) |
| `NUSPacker.jar`, `JNUSTool.jar` | `windows/jar`, the same jars the macOS app ships |
| Java runtime | `jlink` of Temurin 17 (pinned by SHA-256 in `package.py`), cut down to the modules the two jars need |

`nfs2iso2nfs.exe` is the original .NET Framework tool, which every supported Windows has (10 and 11). The first run unpacks the exe into `%TEMP%\.net\TeconMoonWiiVCInjector\<hash>` (a few seconds, once per version); `AppContext.BaseDirectory` is that folder, where `Tools.Root` finds `tools`.

Where files go: settings in `%APPDATA%\TeconMoonWiiVCInjector\settings.json` (cheat codes and game settings next to it), downloads and the NKit converter in `%LOCALAPPDATA%\TeconMoonWiiVCInjector\Cache`.

## Build

    python3 windows/package.py [--version 1.2.3] [--out dist]

It works on macOS, Linux and Windows: Python 3.9+, the .NET 10 SDK, and off Windows a JDK 17 for `jdeps` and `jlink` (`--jdk17` or `JDK17_HOME`; the Homebrew `openjdk@17` is found by itself). The output is `dist/TeconMoonWiiVCInjector-windows-x64.exe` and its `.sha256`. On a Mac it is a cross build, nothing runs.

## Checks

`.github/workflows/windows-ci.yml` builds the exe on a Windows runner and then runs the exe itself: the UI self-test (`WIIVC_UITEST=1`), the engine self-test (`WIIVC_SELFTEST=1`: wit, nfs2iso2nfs, Java and NUSPacker build a package that the validator checks) and both install scripts against a local copy of the release, including a wrong checksum. Started by hand (`workflow_dispatch`) with a release tag, it attaches the exe and its `.sha256` to that release.

Not tried: a build of a real game on a Windows PC and the package on a console. The macOS app has that history; this port has the checks above.
