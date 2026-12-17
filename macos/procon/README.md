# Wii U Pro Controller as a Classic Controller in Wii games

The GameCube side already works with the Pro Controller because Nintendont has its own Bluetooth driver. A Wii game has its
own too, inside its `main.dol`, and does not know the Pro. This patch sits below the game, in the Bluetooth module (OH1) of
the Wii VC IOS (`code/fw.img`), so one patch serves every game.

**Status: checked in an ARM emulator; not yet seen working on a console.**

## Using it

1. The Pro has to be in vWii's list of paired controllers. If Nintendont connects it, it was there at that moment. If it is not,
   pair it in the Wii Menu: HOME, then the red SYNC button of the Wii U and the one of the Pro.
2. Build a Wii game with the app (the option is on by default), or run `patch_wup.py` on a package built earlier.
3. Install the package. If the game asks whether to use the GamePad, answer **No**. With GamePad emulation on, the firmware
   replaces the whole Bluetooth link and no real controller connects, Wii Remotes included.
4. Turn the Pro Controller on with any button. The game must support the Classic Controller, as with the GamePad emulation.

## What the patch does

A Pro Controller speaks the Wii Remote protocol, with an extension that is always present and answers with the ID
`00 00 A4 20 01 20`. The patch (`procon.c`, ARM Thumb, about 2 KB) rewrites the link in both directions:

| Game to controller | Controller to game |
| --- | --- |
| reporting mode becomes `0x3D` (all 21 extension bytes) | ID becomes that of a Classic Controller |
| speaker and infrared switches become an LED report | their acknowledgements keep the original report ID |
| register writes become a harmless init write | status flags report what the game switched on |
| memory reads ask for registers the Pro has | replies carry Classic Controller calibration, flat accelerometer calibration or an error |
| encryption keys are kept by the firmware, not sent on | data is laid out in the mode the game asked for, and encrypted if the game turned encryption on |

A controller is taken for a Pro only when it answers with the Pro ID, or when it refuses to read its own calibration (no Wii
Remote does). Wii Remotes and their extensions pass through byte for byte. Rumble works as is.

A game's library opens every connection by reading 1 byte of EEPROM at `0x1770`, which a Wii Remote refuses, and then reads
56, 56 and 42 bytes and drops the controller if one of them fails, without asking again. The patch turns that first read into
a read of the extension ID, so the Pro is known before those reads, and the game still gets the refusal it expects.

### Where it sits

| Address (OH1 module) | Change |
| --- | --- |
| `0x138B1736` | every finished USB transfer goes through `procon_in` before the game gets it |
| `0x138B57D6` | every output report of the game goes through `procon_out` |
| `0x138B6598`, `0x138B6A84` | debug `printf` and `snprintf` return at once |
| `0x138B654C..`, `0x138B6AD0..`, `0x138B79F4..`, `0x138B9360..`, `0x138B94B8..` | the code, over the formatting engine, its jump table and debug messages those two no longer read |
| `0x138BEA00` | 224 bytes of state, after the module's BSS |

The file keeps its size, so in a finished package only the content that holds `fw.img` and `title.tmd` change. In `title.tmd`
the hash of that content changes, and with it the two SHA-256 over the records when the package has them (installers such as
NUSspli reject a `title.tmd` where they do not match).

## Packages already built

```sh
python3 patch_wup.py "/path/to/[WUP][WII] Game" ... --backup "/path/to/backup"   # patch
python3 patch_wup.py "/path/to/[WUP][WII] Game" ... --restore "/path/to/backup"  # undo
```

It needs `pycryptodome`, no keys and no other tools. The backup holds the two original files of each game, about 2 MB.
Reinstall the package on the console afterwards.

## Building and testing

```sh
python3 build.py                     # needs arm-none-eabi-gcc and the r590 fw.img the app downloads
pip install unicorn pycryptodome
python3 -m unittest test_procon test_patch_wup
```

`build.py` writes `../TeconMoonWiiVCInjector/Assets/procon/fw-procon.json`, which holds the new bytes and the SHA-1 of what
they replace, never firmware code. `test_procon.py` applies it to the real `fw.img` and runs it in Unicorn against a simulated
game and a simulated Pro Controller, using the firmware's own cache and encryption functions. The encrypted replies were also
decrypted with a separate implementation of the game's side (Dolphin's key tables) for all seven key families.

## What only a console can answer

- Whether the game's Bluetooth library accepts the Pro Controller's connection at all.
- How a real Pro answers the ID read before any write, and the other writes and reads of a game.
- A game built with an older library that does not read `0x1770` first would drop the Pro at its first calibration read.
- Stick ranges: full deflection is taken as about 1100 steps from the centre of the 12 bit axis, as in the Linux driver.
- A game that asks for a reporting mode before it has identified the extension, and never asks again, would get untranslated
  data. A library picks the Classic Controller format from the identification, so this is not expected.

If a game hangs or the controller never connects, restore the package and reinstall it.
