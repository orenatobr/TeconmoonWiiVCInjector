# GameCube autobooter: no green band before the game

A GameCube WUP made by this app starts with FIX94's [nintendont-autoboot-forwarder](https://github.com/FIX94/nintendont-autoboot-forwarder)
as its `main.dol`. It mounts the SD card, reads `sd:/apps/nintendont/boot.dol` (the Nintendont loader) and jumps to it. Only the WUP
carries it: a new `boot.dol` on the card does not replace it.

## The problem

On a Wii U, a green band with noise shows at the bottom of an otherwise black screen for about a second, between choosing the game and its
first picture (upstream [FIX94/Nintendont issue 1301](https://github.com/FIX94/Nintendont/issues/1301), and the GBAtemp thread
[Black screen with green bar while trying to boot GC games](https://gbatemp.net/threads/black-screen-with-green-bar-while-trying-to-boot-gc-games.668088/),
where it is called normal). Plain Wii games and Wii injections made with the same tools do not show it.

The Nintendont fork's own work (`orenatobr/Nintendont`, releases `fork.19` to `fork.45`) tried more than ten changes in the loader and the kernel,
none of which removed it, and then showed that it still appears with a 288 byte `boot.dol` that only loops. That test never ruled out the forwarder:
it runs first, in every GameCube WUP, and it is the only part a Wii injection does not have.

## What the forwarder does to the video

Its `main` begins with `VIDEO_Init`, `VIDEO_Configure`, `VIDEO_SetNextFramebuffer`, then `VIDEO_SetBlack(FALSE)`. The picture is switched on before
`VIDEO_ClearFrameBuffer` runs, and stays on through `fatMount`, the roughly 1.6 MB read of `boot.dol` and the read of `nincfg.bin`. Only then does
it blank the screen and reset. It needs no picture for any of that: the card is read and the loader started without printing a line.

The film of the launch in the fork's notes places the band at the start of that window, with solid green first and noise after, for about 1.3 s, which
is the length of the card reads. That fits a picture that is on while memory behind or inside the frame buffer is zero (green in YCbYCr) and is
then overwritten by the card reads. This is a reading of the code and of one film, not a measurement.

## The change

`patch_autobooter.py` changes two things in `main` of each of the five forwarders (default, force 4:3, force interlaced, both, and the one without autoboot):

- the first `VIDEO_SetBlack(FALSE)` becomes `VIDEO_SetBlack(TRUE)`. The video is set up exactly as before, but the picture stays off (libogc's black mode sets the active lines of the
  VI timing to 0) until the forwarder resets. The blanking before the reset stays as shipped, so the Nintendont loader gets the same video state as before; the fork's logs measured that state
  (`VTR 000c`) and its video changes were built against it;
- an error message ("boot.dol not found!", "nincfg.bin not found!") is now preceded by a call to a small routine that the patch adds as a second text section of the DOL
  (`0x80003800`). It calls `VIDEO_SetBlack(FALSE)` and `VIDEO_Flush`, so the message is shown for its two seconds as before.

That is one changed word plus one or two call sites per file. Everything else is byte for byte what shipped, among them the configuration bits that each variant sets. The files are
`../TeconMoonWiiVCInjector/Assets/autobooter/*.dol` and the app copies the one for the chosen options into the WUP (`Metadata.GcnBooterPath`). The originals come
from TeconMoon's WiiVC Injector; the sha256 of each is in `patch_autobooter.py`, which refuses any other file.

| File | sha256 of the patched DOL |
|------|---------------------------|
| `nintendont_default_autobooter.dol` | `c7eeeb1e8cdde821e549b9c77222215b498dbf0883ae0c0162ea9c2cd9d2ab92` |
| `nintendont_force_4_by_3_autobooter.dol` | `55aae77604b5f164be6a2becb24a5d916302a2102415a0db537a8a334ec632c9` |
| `nintendont_force_43_interlaced_autobooter.dol` | `72395c79a1fc633a86baf6e6d680bad0932ea8ff7521ff9f044bda60d9f23d67` |
| `nintendont_force_interlaced_autobooter.dol` | `285ca86d48a5ae273cab3d32b37d06830dc9553c46de6a450b7b5710a36c3597` |
| `nintendont_forwarder.dol` | `334bec77c75fdf7bceabc0e4344742c4da4b7453d7e1e6c1697b754e82c51232` |

Regenerate: `python3 patch_autobooter.py <folder with the five original DOLs> <output folder>`.
Test: `python3 test_patch_autobooter.py` (a synthetic forwarder; set `AUTOBOOTER_ORIGINALS` to the folder with the originals to check the real files too).

## What was and was not checked

- Checked: each patched DOL disassembled with devkitPPC's `objdump`. In each, exactly the argument of the first `VIDEO_SetBlack` and the error call sites differ from the original
  (3 words, 2 in `nintendont_forwarder.dol`), the data section, the BSS range and the entry point are the same, and the routine calls `VIDEO_SetBlack` and `VIDEO_Flush` at the addresses the
  original `main` calls them at.
- Console: a Wii U ran the patched forwarder in a repaired Beyond Good & Evil package and the game started without the green band. That is one game on one console; no emulator run and no measurement of the video state exist, so the mechanism above is still an inference that the result supports.
- The new text section sits at `0x80003800`, in the range retail DOLs use for their first text section. A loader that refuses it would show up as a WUP that does not start.

## Fixing a WUP built earlier

`fix_wup.py` does for a finished package what a new build would, without the game image or any key (the packages are encrypted with NUSPacker's public default title key): it
decrypts the package, swaps `sys/main.dol` inside the disc image for the patched autobooter that matches the old one (by sha256), builds the image and the NFS again with the options the
app uses for GameCube, refreshes `code/rvlt.tmd` and `code/rvlt.tik` from the new image (the app does the same; a first version of this tool kept the old TMD, which no longer matched the new image,
and that package went back to the Wii U menu on a console), packs the files again and puts back the old ticket and certificate. Only the contents of the disc image and of `code` change, with their hashes in the TMD.

```bash
python3 macos/autobooter/fix_wup.py "/path/[WUP][NGC] Game" --work /some/scratch --replace "/path/_backup-autobooter-fix"
```

`--replace` moves the old package into the backup folder (same volume, instant), copies the fixed one in its place and compares sha256 of every file; to undo, move the folder back.
`--out DIR` writes the fixed copy elsewhere and leaves the original alone. A package whose `main.dol` is not one of the five known autobooters is left alone. Needs `pycryptodome` and the app's tools
(`--tools`, default the installed app); about three times the size of the game in free space for `--work`. Checked on Beyond Good & Evil: `WupValidator` accepts the result, `wit verify` is OK and the `main.dol`
in the new image is the patched one, and the package starts on a console without the band.

## How to test it on the console (pass or fail)

An existing WUP keeps its old `main.dol`, so a new `boot.dol` on the card changes nothing here: **inject a game again** with this release (a small one is enough).
Film the launch from choosing the game to its first picture.

- No green band: the forwarder was the cause.
- The same band: the forwarder never shows a picture now, so the band is made by the launcher or the vWii start. Report that with the film.
- The WUP does not start (black screen that never ends): the new section is not accepted. Go back to release 1.2.34 and report it.
