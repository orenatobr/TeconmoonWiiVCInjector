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

`patch_autobooter.py` rewrites `main` of each of the five forwarders (default, force 4:3, force interlaced, both, and the one without autoboot):

- the video block (`VIDEO_Init` to the console clear) is replaced by `nop`s, and so is the block that blanks the video again before the reset;
- the instructions in that block that load constants for the rest of `main` stay;
- an error message ("boot.dol not found!", "nincfg.bin not found!") is now preceded by a call to a small routine that the patch adds as a second text section of the DOL
  (`0x80003800`). It runs the same video and console set-up as before, with the frame buffer cleared before the picture is switched on. On the way to the loader the video is never touched.

Everything else is byte for byte what shipped, among them the configuration bits that each variant sets. The files are
`../TeconMoonWiiVCInjector/Assets/autobooter/*.dol` and the app copies the one for the chosen options into the WUP (`Metadata.GcnBooterPath`). The originals come
from TeconMoon's WiiVC Injector; the sha256 of each is in `patch_autobooter.py`, which refuses any other file.

| File | sha256 of the patched DOL |
|------|---------------------------|
| `nintendont_default_autobooter.dol` | `704e86c2029dfabb15c5965fe0d345df1cd935d006a958e4401602e68c67e5c6` |
| `nintendont_force_4_by_3_autobooter.dol` | `8fe136ba0d543dde9ce705152f36a59623fad13b49c58fd5e4e8a621e0cffb8d` |
| `nintendont_force_43_interlaced_autobooter.dol` | `305c43931aec89d0a54dfcaf43c5e1da7d9afbfcb7b0ca99124295a371da275a` |
| `nintendont_force_interlaced_autobooter.dol` | `c4c60c7799c4724080fbf107a98ecd7d654ce8cca18c547942c33354c553a5a3` |
| `nintendont_forwarder.dol` | `af1778ffdae8b58ccca7d3442f79f47f03909659b4989fd054ff4cfae1b74cb3` |

Regenerate: `python3 patch_autobooter.py <folder with the five original DOLs> <output folder>`.
Test: `python3 test_patch_autobooter.py` (a synthetic forwarder; set `AUTOBOOTER_ORIGINALS` to the folder with the originals to check the real files too).

## What was and was not checked

- Checked: each patched DOL disassembled with devkitPPC's `objdump`. In each, exactly the video block, the closing block and the error call sites
  differ from the original (41 `nop`s and one or two calls to the new routine), the data section, the BSS range and the entry point are the same,
  and the routine calls the same library functions at the same addresses as the original `main`.
- Not checked: that a patched forwarder boots. It was never run, not on a console and not in an emulator. The mechanism above is an inference.
- The new text section sits at `0x80003800`, in the range retail DOLs use for their first text section. A loader that refuses it would show up as a WUP that does not start.

## How to test it on the console (pass or fail)

An existing WUP keeps its old `main.dol`, so a new `boot.dol` on the card changes nothing here: **inject a game again** with this release (a small one is enough).
Film the launch from choosing the game to its first picture.

- No green band: the forwarder was the cause.
- The same band: the forwarder was not the cause, the launcher is, and this change did no harm. Report that with the film.
- The WUP does not start (black screen that never ends): the new section or the missing video set-up is not accepted. Go back to the previous release and report it.
