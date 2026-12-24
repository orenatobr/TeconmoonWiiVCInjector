# TeconmoonWiiVCInjector (macOS fork)

This repository is a **fork** of [piratesephiroth/TeconmoonWiiVCInjector](https://github.com/piratesephiroth/TeconmoonWiiVCInjector), which is itself a fork of the Wii Virtual Console Injector for Wii U by **TeconMoon**. All credit for the injector, its pipeline and its Windows application goes to TeconMoon and to piratesephiroth, who added NKit/NASOS support and many fixes. The Windows application in `TeconMoon's WiiVC Injector/` is left unchanged.

## What this fork changes

This fork adds a native **macOS (Apple Silicon) port** under [`macos/`](macos/), because the original is a WinForms app that shells out to Windows `.exe` tools and cannot run on a Mac.

- Same window layout as the original: the Avalonia windows are generated from `Form1.Designer.cs`, `SettingsForm` and `Form2` by `macos/tools/gen_axaml.py`, and the logic of `Form1.cs` is ported.
- A C# build engine replaces the Windows tools: wit, GetExtTypePatcher, nfs2iso2nfs and NUSPacker run natively, PNG to TGA and boot sound (WAV to btsnd) are done in C#, and the Wii U base files are downloaded with JNUSTool using your own keys.
- The C2W patch is a C# port of [FIX94's c2w_patcher](https://github.com/FIX94/c2w_patcher) (MIT); on a synthetic image its output is byte identical to the original tool.
- Wii VMC (closed source, Windows only) is replaced by an open, experimental video mode patcher with a target picker (NTSC 480i, PAL60, PAL50, 480p).
- Settings are stored in `~/Library/Application Support/TeconMoonWiiVCInjector/settings.json` (`%APPDATA%\TeconMoonWiiVCInjector\settings.json` in the Windows exe) instead of the Windows registry.
- Wii games can use a Wii U Pro Controller: as a Classic Controller, a sideways Wii Remote or a Wii Remote with Nunchuk, picked by the game's disc ID (a patch of the package's `fw.img`, see [`macos/procon/README.md`](macos/procon/README.md); the Classic Controller, sideways and Nunchuk modes work on a console). The Nunchuk layout:

  ![Wii U Pro Controller as a Wii Remote and Nunchuk](macos/procon/pro-controller-nunchuk.png)
  ![Wii U Pro Controller as a Wii Remote held sideways, then upright](macos/procon/pro-controller-sideways.png)
- Packaging: `macos/package.sh` builds a self-contained `TeconMoonWiiVCInjector.app` (bundled .NET runtime and a minimal Java runtime), and `windows/package.py` a single `TeconMoonWiiVCInjector-windows-x64.exe` with the Windows builds of the tools. Download them from the [latest release](https://github.com/orenatobr/TeconmoonWiiVCInjector/releases/latest).

**Install** (the script finds out the system: the `.app` on a Mac with Apple silicon, the `.exe` on Windows x64):

    curl -fsSL https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.sh | bash

On Windows, in PowerShell:

    irm https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.ps1 | iex

A zip downloaded in a browser is blocked by Gatekeeper because the app is ad-hoc signed, not notarized; the command above avoids that. The Windows exe is described in [`windows/README.md`](windows/README.md).

**Status:** a Xenoblade Chronicles (Wii) package built with this app was installed and runs on a real Wii U. A 6.78 GB WBFS produces a 6.4 GiB package, and its WBFS to ISO to NFS to ISO roundtrip passes `wit verify`. The other paths (ISO, GameCube, WiiWare, homebrew DOL) were only run with synthetic inputs, not tested with real games on a console. Wii NKit/NASOS input is not supported on macOS; use ISO or WBFS. GameCube games can also be a CISO, an RVZ or an NKit ISO (see [`macos/README.md`](macos/README.md)). See [`macos/README.md`](macos/README.md) for build, first run and checks.

---

## Original README

# TeconmoonWiiVCInjector
Fork of the popular Wii Virtual Console Injector for Wii U by Teconmoon

The original can be found here:
https://gbatemp.net/threads/release-wiivc-injector-script-gc-wii-homebrew-support.483577/

Many little things were fixed.
Added support for NKIT (nkit.iso) and NASOS (iso.dec).

This isn't a complete rewrite though.
Source code is still SUPER CRAPPY™ as defined by the original author.

