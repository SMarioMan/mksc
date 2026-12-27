#!/usr/bin/env python3
"""Comprehensive Ring Link menu, pause-menu, and back-out edge-case test suite."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROM = ROOT / "mksc-ring.gba"
ELF = ROOT / "mksc-ring.elf"
RUNNER = Path(os.environ.get("MGBA_LINK", "/home/antigravity/mgba/build/mgba-link"))
BIOS_DEFAULT = (
    "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/"
    "8301d61a-4c91-4979-a072-3a70ae4fbfdc/scratch/roms/[BIOS] Game Boy Advance (World).bin"
)
BIOS = Path(os.environ.get("GBA_BIOS", BIOS_DEFAULT))

KEY_A = 0x0001
KEY_B = 0x0002
KEY_START = 0x0008
KEY_RIGHT = 0x0010
KEY_LEFT = 0x0020
KEY_UP = 0x0040
KEY_DOWN = 0x0080


def load_symbols():
    out = subprocess.check_output(["arm-none-eabi-nm", str(ELF)], text=True)
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def make_ring_base(players, mode="battle"):
    """Build Ring Link boot + menu inputs to reach active gameplay (Battle, VS, or GP)."""
    base = []
    for line in (ROOT / "tools/ring/inputs/ring-vs.csv").read_text().splitlines():
        f, s, k = line.split(",")
        f, s, k = int(f), int(s), int(k, 16)
        if f < 3500 and s == 0:
            base.append((f, k))
    events = []
    for f, k in base:
        if mode == "battle" and f in (2500, 2515):
            continue
        shared = f < 1500 or f in (2000, 2015)
        for slot in range(players if shared else 1):
            events.append((f, slot, k))
    if mode == "battle":
        events += [(1625, 0, KEY_DOWN), (1635, 0, 0)]
    elif mode == "gp":
        events += [(1625, 0, KEY_UP), (1635, 0, 0)]
    return events


def tap(events, frame, slot, key, dur=12):
    events.append((frame, slot, key))
    events.append((frame + dur, slot, 0))


def pause_select(events, start_frame, slot, downs, confirm=True):
    """Open pause menu on `slot`, press DOWN `downs` times, press A, and optionally confirm YES."""
    f = start_frame
    tap(events, f, slot, KEY_START, 15)
    f += 50
    for _ in range(downs):
        tap(events, f, slot, KEY_DOWN, 12)
        f += 30
    tap(events, f, slot, KEY_A, 15)
    f += 70
    if confirm:
        tap(events, f, slot, KEY_A, 15)
        f += 70
    return f


def run_sim(players, events, frames, watch_addr, dump_addr=None, dump_words=0):
    with tempfile.TemporaryDirectory() as td:
        inp = Path(td) / "input.csv"
        inp.write_text(
            "\n".join(f"{fr},{pl},{ky:x}" for fr, pl, ky in sorted(events)) + "\n"
        )
        cmd = [
            str(RUNNER),
            "--rom", str(ROM),
            "--bios", str(BIOS),
            "--ring",
            "--players", str(players),
            "--frames", str(frames),
            "--input", str(inp),
            "--watch", f"0x{watch_addr:08x}",
        ]
        if dump_addr is not None and dump_words > 0:
            cmd += ["--dump", f"0x{dump_addr:08x}", "--dump-words", str(dump_words)]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return json.loads(res.stdout)["nodes"]


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def main():
    if not ROM.exists() or not ELF.exists():
        print("ERROR: Build mksc-ring.gba first (python3 tools/ring/build.py)", file=sys.stderr)
        return 1
    syms = load_symbols()
    gSceneState = syms["gSceneState"]
    sNativeCharacterMenu = syms["sNativeCharacterMenu"]
    sNativeCourseMenu = syms["sNativeCourseMenu"]
    sNativeCharacterBack = syms["sNativeCharacterBack"]
    sNativeCharactersReady = syms["sNativeCharactersReady"]
    title_main = syms["title_main"] | 1
    race_main = syms["race_main"] | 1
    ring_main = syms["ring_main"] | 1

    tests = []

    # 1. Battle Pause -> CHANGE CHAR + early B presses during sub_8006E08 (13-frame load)
    #    Previously deadlocked sNativeCharacterBack = 2 forever!
    def t_battle_cc_early_b():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=3, confirm=True)  # CHANGE CHAR
        # Spam B across the entire sub_8006E08 + intro window (3935..3955)
        for bf in (3935, 3945, 3955):
            tap(ev, bf, 0, KEY_B, 6)
        # Verify menu is still responsive: P1 moves down to Toad, both lock in, OK, launch!
        tap(ev, 4150, 0, KEY_DOWN)
        tap(ev, 4220, 0, KEY_A)
        tap(ev, 4220, 1, KEY_A)
        tap(ev, 4280, 0, KEY_A)  # OK -> CHOOSE A TRACK
        tap(ev, 4700, 0, KEY_A)  # Select Arena
        tap(ev, 4800, 0, KEY_A)  # OK? -> launch Battle Round 2
        nodes = run_sim(2, ev, 5300, gSceneState, sNativeCharacterBack, 1)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")
            check(n["dump"][0] == 0, f"P{idx}: sNativeCharacterBack={n['dump'][0]} != 0")

    tests.append(("battle_pause_change_char_early_b", t_battle_cc_early_b))

    # 2. Battle Pause -> CHANGE CHAR initiated by non-host (P2) + remote unready + relaunch
    def t_battle_cc_nonhost_pause():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 1, downs=3, confirm=True)  # P2 pauses -> CHANGE CHAR
        tap(ev, 4150, 0, KEY_A)       # P1 locks Mario
        tap(ev, 4180, 1, KEY_A)       # P2 locks Luigi (all ready!)
        tap(ev, 4220, 1, KEY_B)       # P2 unreadies!
        tap(ev, 4260, 1, KEY_DOWN)    # P2 moves to Random (?)
        tap(ev, 4300, 1, KEY_DOWN)    # P2 moves to Wario
        tap(ev, 4340, 1, KEY_A)       # P2 locks Wario
        tap(ev, 4400, 0, KEY_A)       # P1 confirms OK
        tap(ev, 4820, 0, KEY_A)       # Select Arena
        tap(ev, 4920, 0, KEY_A)       # OK? -> launch Battle Round 2
        nodes = run_sim(2, ev, 5500, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    tests.append(("battle_pause_change_char_nonhost_pause", t_battle_cc_nonhost_pause))

    # 3. Battle Pause -> CHANGE CHAR -> B (GAME) -> switch to VS -> 1-frame confirm race -> launch VS
    def t_battle_cc_back_to_vs():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=3, confirm=True)  # CHANGE CHAR
        tap(ev, 4150, 0, KEY_B)       # CHAR -> CHOOSE A GAME
        tap(ev, 4350, 0, KEY_UP)      # BATTLE -> VS
        tap(ev, 4420, 0, KEY_A)       # VS -> ENGINE CLASS
        tap(ev, 4550, 0, KEY_A)       # 50cc -> CHARACTERS
        # 1-frame confirm race: P1 locks, P2 locks, P1 taps A 1 frame later (barrier holds), then confirms
        tap(ev, 4750, 0, KEY_A, 6)
        tap(ev, 4780, 1, KEY_A, 6)
        tap(ev, 4781, 0, KEY_A, 6)
        tap(ev, 4810, 0, KEY_A, 12)   # Confirm OK in lockstep
        tap(ev, 5250, 0, KEY_A)       # Cup
        tap(ev, 5400, 0, KEY_A)       # Course
        tap(ev, 5500, 0, KEY_A)       # OK? -> launch VS race
        nodes = run_sim(2, ev, 6000, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    tests.append(("battle_pause_change_char_back_to_vs", t_battle_cc_back_to_vs))

    # 4. Battle Pause -> CHANGE TRACK -> B back to CHAR -> Random (?) for both -> launch Battle
    def t_battle_ct_back_random():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=2, confirm=True)  # CHANGE TRACK
        tap(ev, 4150, 0, KEY_B)       # TRACK -> CHARACTERS
        # Move P1 (Mario=0) -> Right (1) -> Down (4=Random), P2 (Luigi=1) -> Down (4=Random)
        tap(ev, 4350, 0, KEY_RIGHT)
        tap(ev, 4390, 0, KEY_DOWN)
        tap(ev, 4390, 1, KEY_DOWN)
        tap(ev, 4440, 0, KEY_A)
        tap(ev, 4440, 1, KEY_A)
        tap(ev, 4500, 0, KEY_A)       # OK -> 60fps sequential roulette!
        tap(ev, 5150, 0, KEY_DOWN)    # Arena 2
        tap(ev, 5200, 0, KEY_A)       # Select Arena 2
        tap(ev, 5300, 0, KEY_A)       # OK? -> launch Battle Round 2
        nodes = run_sim(2, ev, 5800, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    tests.append(("battle_pause_change_track_back_random", t_battle_ct_back_random))

    # 5. Battle Pause -> TRY AGAIN, CHANGE MODE, and QUIT
    def t_battle_try_again():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=1, confirm=True)  # TRY AGAIN
        nodes = run_sim(2, ev, 4400, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    def t_battle_change_mode():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=4, confirm=True)  # CHANGE MODE -> CHOOSE A GAME
        tap(ev, 4200, 0, KEY_UP)      # BATTLE -> VS
        tap(ev, 4260, 0, KEY_A)       # VS -> ENGINE CLASS
        tap(ev, 4400, 0, KEY_A)       # 50cc -> CHARACTERS
        tap(ev, 4600, 0, KEY_A)
        tap(ev, 4600, 1, KEY_A)
        tap(ev, 4660, 0, KEY_A)       # OK -> CUP
        tap(ev, 5100, 0, KEY_A)       # Cup
        tap(ev, 5250, 0, KEY_A)       # Course
        tap(ev, 5350, 0, KEY_A)       # OK? -> launch VS
        nodes = run_sim(2, ev, 5900, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    def t_battle_quit_to_title():
        ev = make_ring_base(2, "battle")
        pause_select(ev, 3700, 0, downs=4, confirm=True)  # QUIT -> CHOOSE A GAME
        tap(ev, 4200, 0, KEY_B)       # GAME -> title_main
        nodes = run_sim(2, ev, 4600, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == title_main, f"P{idx}: expected title_main, got {n['watch']:#x}")

    tests.append(("battle_pause_try_again", t_battle_try_again))
    tests.append(("battle_pause_quit_switch_vs", t_battle_change_mode))
    tests.append(("battle_pause_quit_to_title", t_battle_quit_to_title))

    # 6. VS Pause -> CHANGE CHAR -> B (ENGINE) -> B (GAME) -> B (title_main)
    def t_vs_cc_back_to_title():
        ev = make_ring_base(2, "vs")
        pause_select(ev, 4100, 0, downs=3, confirm=True)  # CHANGE CHAR
        tap(ev, 4550, 0, KEY_B)       # CHAR -> ENGINE
        tap(ev, 4750, 0, KEY_B)       # ENGINE -> GAME
        tap(ev, 4950, 0, KEY_B)       # GAME -> title_main
        nodes = run_sim(2, ev, 5300, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == title_main, f"P{idx}: expected title_main, got {n['watch']:#x}")

    tests.append(("vs_pause_change_char_back_to_title", t_vs_cc_back_to_title))

    # 7. GP Pause -> QUIT (CHOOSE A GAME) -> re-enter GP -> change char -> launch GP Race 1
    def t_gp_quit_relaunch():
        ev = make_ring_base(2, "gp")
        # GP pause menu: CONTINUE(0), TRY AGAIN(1), QUIT(2 -> CHOOSE A GAME)
        pause_select(ev, 3800, 0, downs=2, confirm=True)  # QUIT -> CHOOSE A GAME
        tap(ev, 4250, 0, KEY_A)       # MARIO GP -> ENGINE CLASS
        tap(ev, 4400, 0, KEY_A)       # 50cc -> CHARACTERS
        tap(ev, 4600, 0, KEY_DOWN)    # P1 -> Toad
        tap(ev, 4670, 0, KEY_A)
        tap(ev, 4670, 1, KEY_A)
        tap(ev, 4730, 0, KEY_A)       # OK -> CUP
        tap(ev, 5150, 0, KEY_A)       # Select Cup
        tap(ev, 5250, 0, KEY_A)       # OK? -> launch GP Race 1
        nodes = run_sim(2, ev, 5800, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    tests.append(("gp_pause_quit_relaunch", t_gp_quit_relaunch))

    # 8. 4P Battle Pause -> CHANGE CHAR -> all lock -> P4 unreadies (B) -> P4 relocks -> launch 4P Battle
    def t_battle_4p_remote_unready():
        ev = make_ring_base(4, "battle")
        pause_select(ev, 3700, 0, downs=3, confirm=True)  # CHANGE CHAR
        for slot in range(4):
            tap(ev, 4150, slot, KEY_A)
        # All 4 locked (phase 4). Now P4 (slot 3) presses B to unready!
        tap(ev, 4210, 3, KEY_B)
        tap(ev, 4260, 3, KEY_DOWN)    # P4 moves from Toad(3) -> DK(6)
        tap(ev, 4310, 3, KEY_A)       # P4 locks DK
        tap(ev, 4370, 0, KEY_A)       # P1 confirms OK
        tap(ev, 4800, 0, KEY_A)       # Select Arena
        tap(ev, 4900, 0, KEY_A)       # OK? -> launch 4P Battle Round 2
        nodes = run_sim(4, ev, 5500, gSceneState)
        for idx, n in enumerate(nodes):
            check(n["watch"] == race_main, f"P{idx}: expected race_main, got {n['watch']:#x}")

    tests.append(("battle_4p_pause_change_char_remote_unready", t_battle_4p_remote_unready))

    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as exc:
            print(f"FAIL  {name}: {exc}")
            failed += 1

    print(f"\nSummary: {len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
