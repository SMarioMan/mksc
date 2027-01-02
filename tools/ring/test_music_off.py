#!/usr/bin/env python3
"""Verify MUSIC: OFF option in single-player and 2P Ring Link Shared Audio."""
import argparse
import json
import struct
import subprocess
import tempfile
from pathlib import Path

import saveopts

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))
MUSICPLAYER_STATUS_TRACK = 0x0000FFFF


def press(ev, player, frame, keys, dur=8):
    ev.append((frame, player, keys))
    ev.append((frame + dur, player, 0))


def lookup_mplay_info_addrs(rom_path: Path, sym_path: Path, count: int = 5) -> list[int]:
    mplay_table = None
    for line in sym_path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "gMPlayTable":
            mplay_table = int(parts[0], 16)
            break
    assert mplay_table is not None, "gMPlayTable symbol not found"
    rom = rom_path.read_bytes()
    off = mplay_table - 0x08000000
    addrs = []
    for i in range(count):
        info_ptr = struct.unpack_from("<I", rom, off + i * 12)[0]
        addrs.append(info_ptr)
    return addrs


def run_case(runner: Path, bios: Path, rom: Path, frames: int, events: list, players: int,
             ring: bool, savs: list[Path], dump_base: int, dump_words: int) -> list[dict]:
    with tempfile.TemporaryDirectory() as td_str:
        td = Path(td_str)
        csv = td / "in.csv"
        csv.write_text("\n".join(f"{f},{p},{k:x}" for f, p, k in sorted(events)) + "\n")
        cmd = [
            str(runner), "--players", str(players), "--rom", str(rom), "--bios", str(bios),
            "--input", str(csv), "--frames", str(frames),
            "--dump", f"0x{dump_base:08x}", "--dump-words", str(dump_words),
        ]
        if ring:
            cmd.append("--ring")
        for idx, sav in enumerate(savs):
            cmd.extend(["--player-save", f"{idx}:{sav}"])
        res = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=90)
        return json.loads(res.stdout)["nodes"]


def read_u32(node: dict, dump_base: int, addr: int) -> int:
    idx = (addr - dump_base) // 4
    return int(node["dump"][idx])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runner", type=Path, default=Path("/home/antigravity/mgba/build/mgba-link"))
    p.add_argument("--bios", type=Path, default=Path("/tmp/gba_bios.bin"))
    p.add_argument("--rom", type=Path, default=Path("mksc-ring.gba"))
    p.add_argument("--sym", type=Path, default=Path("mksc-ring.sym"))
    a = p.parse_args()

    info_addrs = lookup_mplay_info_addrs(a.rom, a.sym, count=5)
    # Status (+4) of MPlayInfo[0] (BGM), [1] (local engine SFX), [3] (remote kart SFX)
    w_bgm = info_addrs[0] + 4
    w_sfx1 = info_addrs[1] + 4
    w_rem3 = info_addrs[3] + 4
    dump_base = min(w_bgm, w_sfx1, w_rem3) & ~3
    dump_end = (max(w_bgm, w_sfx1, w_rem3) + 4)
    dump_words = (dump_end - dump_base) // 4

    with tempfile.TemporaryDirectory() as sav_td_str:
        sav_td = Path(sav_td_str)
        sav_sp_off = saveopts.build_options_save(
            a.runner, a.bios, a.rom, sav_td / "sp_off.sav", music_mode="off"
        )
        sav_p1_off = saveopts.build_options_save(
            a.runner, a.bios, a.rom, sav_td / "p1_off.sav", base_sav=sav_sp_off,
            shared_audio=True, music_mode="off"
        )
        sav_p2_on = saveopts.build_options_save(
            a.runner, a.bios, a.rom, sav_td / "p2_on.sav", base_sav=sav_sp_off,
            shared_audio=True, music_mode="enhanced"
        )

        # 1. Single Player Time Trial with MUSIC: OFF -> BGM silent, engine SFX active
        ev_sp = []
        press(ev_sp, 0, 420, START)
        press(ev_sp, 0, 540, START)
        press(ev_sp, 0, 660, A)       # Single Player
        press(ev_sp, 0, 920, DOWN)    # Time Trial
        press(ev_sp, 0, 970, A)
        press(ev_sp, 0, 1140, A)
        press(ev_sp, 0, 1300, A)
        press(ev_sp, 0, 1420, A)
        press(ev_sp, 0, 1680, A)
        press(ev_sp, 0, 1800, A)
        press(ev_sp, 0, 1920, A)
        press(ev_sp, 0, 2040, A)
        ev_sp.append((2300, 0, A))
        ev_sp.append((2700, 0, 0))

        nodes_sp = run_case(a.runner, a.bios, a.rom, 2700, ev_sp, players=1, ring=False,
                            savs=[sav_sp_off], dump_base=dump_base, dump_words=dump_words)
        sp_bgm = read_u32(nodes_sp[0], dump_base, w_bgm) & MUSICPLAYER_STATUS_TRACK
        sp_sfx = read_u32(nodes_sp[0], dump_base, w_sfx1) & MUSICPLAYER_STATUS_TRACK
        assert sp_bgm == 0, f"[1P music_off] Expected BGM track mask 0, got 0x{sp_bgm:x}"
        assert sp_sfx != 0, f"[1P music_off] Expected local engine SFX active, got 0x{sp_sfx:x}"
        print(f"PASS [1P music_off=True]: BGM=0x{sp_bgm:x} (muted), local engine SFX=0x{sp_sfx:x} (active)")

        # 2. 2P Ring Link with Shared Audio ON (using canonical ring-vs.csv):
        #    Case A: P1 music_off=True, P2 music_off=False -> neither plays music, both play local SFX, remote SFX muted
        #    Case B (control): P1 music_off=False, P2 music_off=False -> P1 plays music, P2 muted
        ev_2p = []
        ring_csv = Path(__file__).resolve().parent / "inputs" / "ring-vs.csv"
        for line in ring_csv.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fr_s, pl_s, k_s = line.split(",")
            pl = int(pl_s)
            if pl < 2:
                ev_2p.append((int(fr_s), pl, int(k_s, 16)))

        nodes_off = run_case(a.runner, a.bios, a.rom, 4000, ev_2p, players=2, ring=True,
                             savs=[sav_p1_off, sav_p2_on], dump_base=dump_base, dump_words=dump_words)
        for idx, n in enumerate(nodes_off):
            assert n.get("gameFrames", 0) > 50, f"P{idx+1} did not reach live race: {n.get('gameFrames')}"
            bgm = read_u32(n, dump_base, w_bgm) & MUSICPLAYER_STATUS_TRACK
            sfx1 = read_u32(n, dump_base, w_sfx1) & MUSICPLAYER_STATUS_TRACK
            rem3 = read_u32(n, dump_base, w_rem3) & MUSICPLAYER_STATUS_TRACK
            assert bgm == 0, f"[2P shared+P1 music_off] P{idx+1} expected BGM=0, got 0x{bgm:x}"
            assert sfx1 != 0, f"[2P shared+P1 music_off] P{idx+1} expected local SFX active, got 0x{sfx1:x}"
            assert rem3 == 0, f"[2P shared+P1 music_off] P{idx+1} expected remote SFX muted (shared audio), got 0x{rem3:x}"
        print("PASS [2P Ring Link shared_audio=True + P1 music_off=True]: "
              "P1 & P2 BGM=0, local SFX active, remote SFX deduplicated")

        nodes_ctrl = run_case(a.runner, a.bios, a.rom, 4000, ev_2p, players=2, ring=True,
                              savs=[sav_p2_on, sav_p2_on], dump_base=dump_base, dump_words=dump_words)
        p1_bgm = read_u32(nodes_ctrl[0], dump_base, w_bgm) & MUSICPLAYER_STATUS_TRACK
        p2_bgm = read_u32(nodes_ctrl[1], dump_base, w_bgm) & MUSICPLAYER_STATUS_TRACK
        assert nodes_ctrl[0].get("gameFrames", 0) > 50
        assert p1_bgm != 0, f"[2P shared control] P1 expected BGM active, got 0x{p1_bgm:x}"
        assert p2_bgm == 0, f"[2P shared control] P2 expected BGM muted, got 0x{p2_bgm:x}"
        print(f"PASS [2P Ring Link shared_audio=True control]: P1 BGM=0x{p1_bgm:x} (active), P2 BGM=0x{p2_bgm:x} (muted)")
        print("PASS test_music_off: all single-player and shared-audio MUSIC: OFF checks OK!")


if __name__ == "__main__":
    main()
