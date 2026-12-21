# Wii U Pro Controller in Wii games

The GameCube side already works with the Pro Controller because Nintendont has its own Bluetooth driver. A Wii game has its
own too, inside its `main.dol`, and does not know the Pro. This patch sits below the game, in the Bluetooth module (OH1) of
the Wii VC IOS (`code/fw.img`), so one patch serves every game.

**Status:** on a console, the Classic Controller mode works (Mario Kart Wii) and the sideways mode's buttons work (New Super
Mario Bros. Wii). Shake, tilt and the pointer are checked against the games' own routines in an ARM emulator, not yet on a
console; neither is the Nunchuk mode.

## Modes

One firmware patch each; a package carries one. The app and `patch_wup.py` pick it from the disc ID with `wii-controls.txt`,
made from [GameTDB](https://www.gametdb.com)'s controller lists. The first of these that the game allows wins, so that it
rumbles wherever it can (seen on a console: a game does not rumble with a Classic Controller):

1. Wii Remote and Nunchuk, when the game takes a Nunchuk, required or not.
2. Wii Remote pointed at the screen (only from `wii-controls-overrides.txt`: the database has no orientation). Listed by hand are the games that are only pointing: Toy Story Mania!, Endless Ocean 1 and 2, Mad Dog McCree, Angry Birds Star Wars and Trilogy, Wii Chess, Sesame Street, and the point and click adventures (Agatha Christie, Another Code: R, Broken Sword, Freddi Fish, Pajama Sam, Spy Fox). Games that mix both holds (Wii Party, Mario Party 9) stay sideways, where the right stick still points. Chosen from what the games are, not tested on a console.
3. Wii Remote held sideways.
4. Classic Controller, only for a game that takes no Wii Remote, and for a disc the table does not know.

A game that requires MotionPlus gets the emulated MotionPlus (below): the Pro has no gyroscope, so the firmware pretends to have
one whose gyroscopes follow the right stick. Skyward Sword was tuned for it, on a console; for the others (Wii Sports Resort,
Red Steel 2, Wii Play Motion, FlingSmash and the like) it gets a game past its "add a MotionPlus" screen, and no more is known:
a game that is played by swinging the remote may start and not be playable. `wii-controls-overrides.txt` corrects what the
database gets wrong: Wario Land: Shake It! has no Nunchuk support, and Punch-Out!! punches with the Nunchuk by shaking each
hand, which buttons do poorly, so both stay sideways.

With a Nunchuk (or pointed at the screen) the layout is: A is A, B is B, ZL is B and ZR is A as well, Y shakes (spin, attack),
L is 1, R is the Z of the Nunchuk and X its C. The stick clicks have the rest: the right one is 2 and, while the left one is
held, the right stick tilts the remote instead of leaving it still (the Star Ball of Super Mario Galaxy rolls by tilting).

![Wii U Pro Controller as a Wii Remote and Nunchuk](pro-controller-nunchuk.png)
![Wii U Pro Controller as a Wii Remote held sideways, then upright](pro-controller-sideways.png)

(`layout_art.py` draws them on the photo of the controller in `art/`; change its lists together with the keys of `procon.c`.)

| Pro Controller | Wii Remote held sideways | Wii Remote + Nunchuk |
| --- | --- | --- |
| D-pad | D-pad (turned for the sideways hold) | D-pad |
| left stick | D-pad | Nunchuk stick |
| right stick | tilt and pointer | pointer (tilts the remote only while the left stick click is held) |
| B | 1 | B |
| A | 2 | A |
| Y | shake | shake |
| X | B | C |
| L | B | 1 |
| ZL | B | B |
| R | shake | Z |
| ZR | A | A |
| +, -, HOME | +, -, HOME | +, -, HOME |
| stick clicks | right is A | right: 2, left: held to tilt the remote with the right stick |

### Metroid: Other M (sideways, aimed, upright)

Other M is played with the remote held sideways like an NES pad; pointing it at the screen is the first-person view, and
turning it upright, pointer end up, with A held, is the Concentration that refills missiles and health (the notes of
the [recompilation of the game](https://github.com/gminustwo/otherm-recomp), whose author found what its code asks of the remote
by tests: the first person needs the camera to see the sensor bar, giving control back needs the remote held level, and
"held vertically" is the long axis of the accelerometer reading about -1 g with the face axis near 0). The `o` patch is the
sideways one with three differences, so that the change of hold is a button and not a side effect of the stick:

- The right stick only aims: the pointer shows while it is pushed (first person) and the remote is always level (the sideways
  patch leaned it with the same stick, up to 90 degrees, which would turn it upright when aiming to a side).
- **Y turns the remote upright**, pointer end up, while it is held, and the camera cannot see the sensor bar then (no pointer).
  Y and A (ZR) together are the Concentration. Y does not shake here; R still does.
- The D-pad stays turned a quarter, as for any sideways hold, and the buttons are those of the sideways layout (1 is B, 2 is A,
  A is ZR, the trigger B is ZL, X and L).

Not done: the dodge of the first person, which is a flick of the remote to the left or right (the thresholds are not known).
Not tried on a console.

### Emulated MotionPlus (Skyward Sword)

`fw-procon-motionplus.json` is the Nunchuk patch plus a Wii MotionPlus, made by the firmware as a Wii Remote Plus does it:

- Before the game turns it on, it answers at 0xA6 with the identifier `00 00 A6 20 00 05` and its calibration (a CRC32 included);
  the Nunchuk keeps answering at 0xA4.
- The game turns it on (4: gyroscopes only, 5: with the Nunchuk passed through) by writing 0xA600FE; the extension drops out
  and comes back (two status reports), the identifier at 0xA400FA becomes `00 00 A4 20 <mode> 05`, the game waits for the
  challenge (x, then y0 or y1; the constants are in `mp_const.h`, made by `gen_mp.py`, and the test checks their algebra),
  and the reports carry the gyroscopes, with the Nunchuk in every other one in mode 5.
- There is no gyroscope in a Pro, so the right stick stands in for how the remote turns, and it has to agree with what the game
  does with the sensors. Skyward Sword draws its cursor from the angle of the MotionPlus orientation (a full screen is 25.3
  degrees, 0x1200 in `d_pad.cpp`), the SDK's KMPLS integrates the gyroscopes, pulls the yaw to the camera while two dots are
  valid (a dot 512 camera pixels from the middle is 21 degrees: 0.0429 degrees a pixel) and the pitch to gravity (the 2009 SDK
  is `robojumper/sdk_2009-12-11`). The firmware therefore keeps a remote that follows the stick through a filter (quick going
  out, four times slower coming back sideways, so a flick is one swing and not two; up and down go back as fast as they went, since no camera locks the pitch; a dead zone of 24 pixels for the noise of a resting
  stick) and sends one angle to every sensor: the dots (only while inside the frame the SDK accepts, up to 410 pixels sideways
  and 250 up or down), the gyroscopes (how far it turned in each report, 32 counts a pixel, which is right for about 200 reports a second; to the right the yaw reading goes
  down, and up the pitch reading goes down too: KMPLS reads a pitch above its zero as the same turn as a long axis of the accelerometer that reads more, and up reads less, so that they do not fight; a pitch with the other sign was the slow, shaky vertical axis of v1.8.3 and before) and gravity (the long axis of the accelerometer reads less
  when the remote points up: KPAD's z is the accelerometer's y, positive towards the player; 26 sin(angle) counts, to the nearest
  count). A full stick is 600 pixels sideways and 580 up or down (25 degrees):
  past 410 and 250 pixels there is no dot, the SDK keeps the orientation the gyroscopes give, and that is how the cursor reaches
  the edges. The test integrates the gyroscopes and compares them with the dots at every report, and past the frame.
- **Roll, for what is steered by tilting.** The Loftwing, the dive and the like are steered by rolling the remote, which a stick
  cannot be. While the left stick click is held, the right stick sideways rolls the emulated remote about its pointing axis, up to
  40 degrees (the pointer stays where it is), and up and down still pitch it as before. The roll reaches the game by the
  gyroscope (a roll reading above its zero is the long axis x of the accelerometer reading less) and by gravity, which must agree
  as for the pitch (a test checks it). Without the click nothing rolls: the stick turns the pointer.
- **The leap is both sticks the same way: left, right, up or down.** To hop from a ledge to the next, Skyward Sword wants two things in the
  same frame (the ledge state of the game's code, `0x801f4cc8` in `main.dol` of SOUE01): the Nunchuk stick leaning to a side
  (more than 0.05), and a **shake of the Wii Remote**, the shake flag of `d_pad.cpp` (an acceleration above 3 g, flag bit 5,
  read by the player through `0x8023bb50`). It is the shake, not the gyroscope: the flick flags of the gyroscope (a turn of
  more than 2 turns a second) are read in only two places, and only to draw the sword. So the attempts before (a flick of the
  right stick by its speed in v1.8.6 to v1.9.1, the left stick with the click as a gyroscope flick in v1.9.2, and a burst of
  the right stick in v1.9.3) could not work, whatever the stick did to the gyroscope. Now: hang from a ledge and lean the left
  stick and the right stick to the same side, left with left or right with right, more than two thirds of the way each (it
  worked on a console in v1.9.4 with the left click and the left stick, which v1.9.6 replaced by this). The remote shakes as it
  does with Y, and the left stick's own lean is the direction of the hop. Y with the stick leaned does the same. Up and
  down work the same way for the leaps up and down (both sticks up, or both down; confirmed on a console for left and right in
  v1.9.6). The sticks to opposite ways do not leap, nor does the left click held with the right stick (it rolls the remote then). The
  hop also asks for a landing in that direction.
- **Link's roll is the left click while running.** Skyward Sword rolls on a shake of the Nunchuk while running. With the left click
  (L3) held and the left stick pushed (more than 0.55 of its travel, any direction) the remote and the Nunchuk shake as with Y, so
  run and press L3. Y does the same. The click alone, a walk, or the right stick (which rolls the remote for the Loftwing) do
  not shake, so the Loftwing does not flap. Side effect: L3 with the left stick pushed sideways at a ledge also leaps.
- **Y shakes**, as in the other modes: the Nunchuk and the remote, which Skyward Sword reads for the shield bash and the roll
  (the accelerometer of the Nunchuk, in the frames passed through the MotionPlus) and for the flap of the Loftwing.
- Only two slots of state are kept in this patch (the game plays with one Pro), which leaves room for the roll.
- It does not make Skyward Sword play like it does with a remote. The sword follows a flick of the stick, and the axes and the
  strength of the swing were only checked against Dolphin's description of the device, not on a console.

The space for it came from more debug-only messages of the module that nothing but the stubbed `printf` reaches (a list in
`procon.ld`, each run checked by listing every word of the module that points into it).

**Motion**, as the games read it:

- A shake is a triangle wave of 3 g, 16 reports long. New Super Mario Bros. Wii looks at the change between one frame and the
  next (0.28 g on four frames, routine at `0x800B62A0` of its `main.dol`), so the value moves on every report.
- The right stick leans the remote; the pull stays 1 g, so games can read an angle. With a Nunchuk (or pointed) it leans it only
  while the left stick click is held: a fast pointer would otherwise be a swing for Super Mario Galaxy (1 g in 20 readings),
  and Mario would spin. Sideways, left and right is the steering
  wheel turn (-90 to +90 degrees, the remote controlled door of New Super Mario Bros. Wii opens at +45).
- Sideways, the pointer shows only while the right stick is pushed, because Metroid: Other M changes its view when the remote
  is aimed at the screen; the right stick click presses A there. With the Nunchuk the pointer is always on the screen, resting in the middle. The game's WPAD turns the y of the camera into 767 - y, and KPAD's aiming mode with the sensor bar at the bottom (BT.BAR is 0 in the SYSCONF of the console) puts the middle of the screen 0.2 of the picture height down, so the resting dots are at y 281 and aiming up makes y smaller. With the bar set to top the cursor would rest high (it should be 486). A game that does not turn on the aiming mode (Donkey Kong Country Returns) has the middle of the screen at the middle of the camera, y 384: it gets the fifth patch, `fw-procon-nunchuk-noaim.json` (letter `f` in the table, `--mode nunchuk-noaim`), picked by `wii-controls-overrides.txt`.
- A Pro Controller has no gyroscope and no accelerometer: nothing here follows how it is held.

## Using it

1. The Pro has to be in vWii's list of paired controllers. If Nintendont connects it, it was there at that moment. If it is not,
   pair it in the Wii Menu: HOME, then the red SYNC button of the Wii U and the one of the Pro.
2. Build a Wii game with the app (the list is on Automatic), or run `patch_wup.py` on a package built earlier.
3. Install the package. If the game asks whether to use the GamePad, answer **No**. With GamePad emulation on, the firmware
   replaces the whole Bluetooth link and no real controller connects, Wii Remotes included.
4. Turn the Pro Controller on with any button.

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
| `0x138B654C..`, `0x138B6AD0..`, `0x138B7494..`, `0x138B79F4..`, `0x138B9360..`, `0x138B94B8..` | the code, over the formatting engine, its jump table and debug messages those two no longer read |
| `0x138BEA00` | 248 bytes of state, after the module's BSS |

The file keeps its size, so in a finished package only the content that holds `fw.img` and `title.tmd` change. In `title.tmd`
the hash of that content changes, and with it the two SHA-256 over the records when the package has them (installers such as
NUSspli reject a `title.tmd` where they do not match).

## Packages already built

```sh
python3 patch_wup.py "/path/to/[WUP][WII] Game" ... --backup "/path/to/backup"   # patch, mode by disc ID
python3 patch_wup.py "/path/to/[WUP][WII] Game" --backup "/path/to/backup" --mode nunchuk   # or choose it
python3 patch_wup.py "/path/to/[WUP][WII] Game" ... --restore "/path/to/backup"  # undo
```

It needs `pycryptodome`, no keys and no other tools. The backup holds the two original files of each game, about 2 MB, and a
later run with another mode starts again from them.
Reinstall the package on the console afterwards.

## Building and testing

```sh
python3 build.py                     # needs arm-none-eabi-gcc and the r590 fw.img the app downloads; writes the three patches
python3 gen_controls.py wiitdb.xml   # the controller table, from https://www.gametdb.com/wiitdb.zip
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
- Whether the games accept the tilt, shake and pointer the two new modes make up.
- A game that asks for a reporting mode before it has identified the extension, and never asks again, would get untranslated
  data. A library picks the Classic Controller format from the identification, so this is not expected.

If a game hangs or the controller never connects, restore the package and reinstall it.
