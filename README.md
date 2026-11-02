# Mario Kart: Super Circuit - 8-Player Mod

A mod that adds 8-player multiplayer support to Mario Kart: Super Circuit.
The high-level goal is to add this functionality as though it were a vanilla feature, even using only stock, unmodified hardware to make this possible.

## Disclaimer

This project was developed predominantly using OpenAI's Sol 6.1 (Medium) using the Codex harness.
All AI-generated commits have been explicitly labeled via GitHub's co-author feature to provide clear attribution.
I have skimmed the generated code and found it to be reasonable.
This README is entirely human-generated.

![8-player ring link topology](.github/assets/ring-link-diagram.svg)

## Features

- Completely rewrites the game's link network code to support up to 8-player multiplayer, inspired by the ring link topology used in [Faceball2000DX](https://github.com/Zarithya/Faceball2000DX), but extended to the GBA.
  - Works on emulator via an [mGBA mod](https://github.com/SMarioMan/mgba/tree/tokenring).
  - (Untested) Should work on real, unmodified hardware using 8 flashcart copies of the mod and 8 GBA link cables attached in a ring layout (see illustration above).
  - Provided as an additional "Ring Link" option on the title screen, preserving all original single player and multiplayer link modes and functionality.
- Includes optional patches to boot directly to the ring-mode link and change the music mixing to avoid redundant sounds and limit volume across systems; useful for hosting multiplayer instances on a single PC.
- Re-enables retro SNES battle tracks hidden in the game's files. Press L or R on the Battle map select screen to switch.
- Restores pre-existing players 5-8 Battle Mode spawn locations (they were missing direction-facing info).
- Integrates Antimattur's [60fps patch](https://romhack.ing/database/content/entry/xlruT_gHReWVM1HtQL3Lmg/mario-kart-super-circuit-60-fps-patch).
- Restores the [original Sunset Wilds Shy Guys](https://tcrf.net/Mario_Kart:_Super_Circuit#Graphics_Changes).
- Enables Grand Prix mode for more than 2 players, so any remaining slots can be filled by CPUs.
- Supports a ninth console, which is used to display a full-screen mini-map of player positions.
- Makes Battle Mode balloons match player color, like other Mario Kart games, instead of all balloons being red.
- Adds a [`Dockerfile`](Dockerfile) for easy generation of builds and patchfiles to release.
- Attaches many optional features to compile-time flags.
- Performance optimizations to keep 8-player modes running at full-speed.
  - Relocates performance-critical code to WRAM.
  - Converts some thumb-code functions to ARM.
  - Pre-computes certain functions into lookup tables.
  - Adds fast paths to several expensive functions.
  - Rewrites camera projection arithmetic for speed.
  - Improves network timings.
  - Sprite drawing optimizations, palette extensions, etc. to support the large number of sprites needed to support 8-player Balloon Battles.
  - All changes (should) preserve identical stock game logic.
- Optionally preserves (and improves) the original byte-identical build:
  - Additional function pointers identified and named to make the build fully shiftable (finds dozens currently missing upstream).
  - Converts several sections of assembly into cleanly named, equivalent C functions and variables.
- Extensive test scripts to identify regressions in behavior and performance.

## Compile Flags

- Ring: Enable Ring Link mode, with support for up to 8 players.
- Boot: Boot directly to the Ring Link menu instead of the title screen. Useful for hosting LAN parties with this game.
- Shared: Custom audio mixing optimized for multiple GBAs coming out of one set of speakers. Deduplicates audio across instances and reduces volume levels for many sounds. Useful when emulating for LAN parties.
- Japanese Sunset: Restore the original Shy Guys in Sunset Wilds.


## Note

[`docs`](docs) contains wholly AI-generated documentation that is preserved to aid in context on future tasks.
It is not produced or revised for direct human consumption.

## TODO

- Several player 5-8 graphics are shoddy, AI-generated standees. These assets for players 5-8 (badges, markers, tabs, etc.) need to be arted by a human to match the original style of the equivalent players 1-4 assets.
- The spacing in "RING LINK" on the main menu is not spaced properly
- The results screens can be a bit jarring, so some work on the flow should be done.
- Enhancement: Custom aspect ratio support would aid in displaying the game on PC screens. Look at [MarioKartSuperCircuitRecomp](https://github.com/mstan/MarioKartSuperCircuitRecomp) for reference, while preserving both hardware GBA and emulator compatibility.
- Enhancement: it may be possible to expand Single-Pak multiplayer to support all courses. If we are lucky, even 8-player ring links could be possible.
- (Testing): See if we can claw back enough performance to use the high-quality audio samples provided in another mod: https://www.romhacking.net/hacks/6774/