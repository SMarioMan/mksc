#!/usr/bin/env python3
"""Verify 4x OpenGL horizon interpolation (no vertical stretch) and reliable Qt widescreen startup."""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from PIL import Image

A, B, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = (1 << i for i in range(10))


def press(ev, frame, keys, dur=8):
    ev.append((frame, 0, keys))
    ev.append((frame + dur, 0, 0))


def generate_race_savestate(runner: Path, rom: Path, td: Path) -> Path:
    ev = []
    press(ev, 420, START)
    press(ev, 540, START)
    press(ev, 660, A)
    press(ev, 920, DOWN)
    press(ev, 970, A)
    press(ev, 1140, A)
    press(ev, 1300, A)
    press(ev, 1420, A)
    press(ev, 1680, A)
    press(ev, 1800, A)
    press(ev, 1920, A)
    press(ev, 2040, A)
    ev.append((2300, 0, A))
    ev.append((2450, 0, 0))

    csv = td / "in.csv"
    csv.write_text("\n".join(f"{f},{p},{k:x}" for f, p, k in sorted(ev)) + "\n")
    ss_prefix = td / "race"
    subprocess.run(
        [
            str(runner), "--players", "1", "--rom", str(rom), "--hle",
            "--input", str(csv), "--frames", "2450",
            "--save-state-prefix", str(ss_prefix),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    ss_files = sorted(td.glob("race*.ss*"))
    assert ss_files, "Failed to generate race savestate via mgba-link"
    return ss_files[0]


def capture_qt_gl4x(mgba_qt: Path, rom: Path, savestate: Path, td: Path, name: str, extra_cfg: str) -> Image.Image:
    cfg_root = td / f"cfg_{name}"
    (cfg_root / "mgba").mkdir(parents=True, exist_ok=True)
    rom_link = cfg_root / "test.gba"
    os.symlink(rom.resolve(), rom_link)
    (cfg_root / "mgba" / "config.ini").write_text(
        "[ports.qt]\n"
        "hwaccelVideo=1\n"
        "videoScale=4\n"
        "videoSync=0\n"
        "audioSync=0\n"
        "mute=1\n"
        "pauseOnFocusLost=0\n"
        "pauseOnMinimize=0\n"
        "showFps=0\n"
        + extra_cfg + "\n"
    )
    script = f"""
XDG_CONFIG_HOME="{cfg_root}" LIBGL_ALWAYS_SOFTWARE=1 MESA_GL_VERSION_OVERRIDE=3.3 \\
    "{mgba_qt}" -t "{savestate}" "{rom_link}" &
PID=$!
sleep 2.5
WID=$(xdotool search --name "MARIO KART" | head -n1)
xdotool windowactivate "$WID" 2>/dev/null || xdotool windowfocus "$WID" 2>/dev/null || true
xdotool mousemove 200 200 click 1
sleep 0.5
xdotool key F12
sleep 0.8
kill -9 $PID 2>/dev/null || true
wait $PID 2>/dev/null || true
"""
    subprocess.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1600x900x24", "bash", "-c", script],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    pngs = sorted(cfg_root.glob("test*.png"))
    assert pngs, f"[{name}] mgba-qt did not save a screenshot"
    return Image.open(pngs[0]).convert("RGB")


def check_widescreen_active(im: Image.Image, label: str, expected_size=(1136, 640)):
    assert im.size == expected_size, f"[{label}] Expected {expected_size}, got {im.size}"
    left_px = [im.getpixel((x, y)) for x in range(4, 60, 4) for y in range(300, 550, 20)]
    right_px = [im.getpixel((im.width - 1 - x, y)) for x in range(4, 60, 4) for y in range(300, 550, 20)]
    left_nb = sum(1 for r, g, b in left_px if r + g + b > 15)
    right_nb = sum(1 for r, g, b in right_px if r + g + b > 15)
    assert left_nb == len(left_px) and right_nb == len(right_px), (
        f"[{label}] Widescreen wings black/inactive: left={left_nb}/{len(left_px)}, right={right_nb}/{len(right_px)}"
    )
    print(f"PASS [{label}] Widescreen engaged immediately on startup: size={im.size}, "
          f"wings={left_nb}/{len(left_px)} & {right_nb}/{len(right_px)}")


def check_horizon_no_vertical_stretch(im: Image.Image):
    # GBA scanline 74 (first BG2 Mode 1 horizon scanline on Peach Circuit) occupies
    # y = 296..299 at 4x OpenGL scale. Previously, an off-by-one firstAffine bug clamped
    # all 4 subpixel rows (296..299) to transform[75] (t=0.0), causing 0% vertical change
    # across the entire horizon band (a solid vertical stripe stretch).
    cols = range(180, 960, 2)
    diff_74_0_to_2 = sum(1 for x in cols if im.getpixel((x, 296)) != im.getpixel((x, 298)))
    diff_74_0_to_3 = sum(1 for x in cols if im.getpixel((x, 296)) != im.getpixel((x, 299)))
    ratio_2 = diff_74_0_to_2 / len(cols)
    ratio_3 = diff_74_0_to_3 / len(cols)
    assert ratio_2 >= 0.30 and ratio_3 >= 0.30, (
        f"Horizon scanline 74 is vertically stretched! "
        f"diff(296,298)={ratio_2:.1%}, diff(296,299)={ratio_3:.1%} (expected >= 30%)"
    )
    print(f"PASS [horizon_4x_gl] No vertical stretch on first affine scanline (y=74): "
          f"subpixel variation 74.0->74.2={ratio_2:.1%}, 74.0->74.3={ratio_3:.1%}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runner", type=Path, default=Path("/home/antigravity/mgba/build/mgba-link"))
    p.add_argument("--mgba-qt", type=Path, default=Path("/home/antigravity/mgba/build-qt/qt/mgba-qt"))
    p.add_argument("--rom", type=Path, default=Path("mksc-ring.gba"))
    a = p.parse_args()

    for tool in ("xvfb-run", "xdotool"):
        assert shutil.which(tool), f"Required tool '{tool}' not found in PATH"
    assert a.mgba_qt.exists(), f"mgba-qt not found at {a.mgba_qt}"

    with tempfile.TemporaryDirectory() as td_str:
        td = Path(td_str)
        ss = generate_race_savestate(a.runner, a.rom, td)

        # 1. Explicit Widescreen (16:9) mode must engage immediately on startup
        im_ws = capture_qt_gl4x(a.mgba_qt, a.rom, ss, td, "widescreen", "gba.aspectMode=widescreen")
        check_widescreen_active(im_ws, "widescreen_4x")
        check_horizon_no_vertical_stretch(im_ws)

        # 2. Auto (Fill Window) mode must engage immediately on startup even when
        #    gba.aspectWidth in config.ini was previously stale at 240 (3:2)
        im_auto = capture_qt_gl4x(
            a.mgba_qt, a.rom, ss, td, "auto",
            "gba.aspectMode=auto\ngba.aspectWidth=240\nwidth=1280\nheight=720"
        )
        check_widescreen_active(im_auto, "auto_16x9_stale240_4x")

    print("PASS test_gl_horizon_and_widescreen: all 4x OpenGL horizon & Qt widescreen checks OK!")


if __name__ == "__main__":
    main()
