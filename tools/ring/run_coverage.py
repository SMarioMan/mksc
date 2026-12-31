#!/usr/bin/env python3
"""Parallel per-suite PC-execution coverage runner for MKSC Definitive Edition.

Runs each emulator test suite concurrently into its own temporary MKSC_COVERAGE_FILE
bitmap, bitwise-ORs all bitmaps in <10 ms, and runs analyze_coverage.py on the merged
bitmap. Completes in ~60-90 seconds at --jobs 4 instead of >10 minutes sequentially.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

COV_TOTAL_BYTES = (8 * 1024 * 1024 // 16) + (32 * 1024 // 16) + (256 * 1024 // 16)


def default_suites(root: Path, runner: Path, bios: Path, rom: Path, elf: Path, sym: Path) -> list[tuple[str, list[str]]]:
    stock = root / 'mksc.gba'
    suites: list[tuple[str, list[str]]] = [
        ('options', ['python3', 'tools/ring/test_options.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym, '--stock-rom', stock]),
        ('saves', ['python3', 'tools/ring/test_saves.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('nor-save', ['python3', 'tools/ring/test_nor_save.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('ghost-archive', ['python3', 'tools/ring/test_ghost_archive.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('ghost-lifecycle', ['python3', 'tools/ring/test_ghost_lifecycle.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('ghost-determinism', ['python3', 'tools/ring/test_ghost_determinism.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym, '--workers', '1']),
        ('ghost-exchange', ['python3', 'tools/ring/test_ghost_exchange.py', '--runner', runner, '--bios', bios, '--rom', rom, '--stock-rom', stock, '--elf', elf]),
        ('ghost-8traded-migration', ['python3', 'tools/ring/test_ghost_8traded_and_migration.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('mirror', ['python3', 'tools/ring/test_mirror.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('mirror-deep', ['python3', 'tools/ring/test_mirror_deep.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('mirror-8p', ['python3', 'tools/ring/test_mirror_8p.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('mirror-gp-award', ['python3', 'tools/ring/test_mirror_gp_award.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('tt-qol', ['python3', 'tools/ring/test_timetrial_qol.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('tt-splits', ['python3', 'tools/ring/test_timetrial_splits.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('battle-ai', ['python3', 'tools/ring/test_battle_ai.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('singlepak', ['python3', 'tools/ring/test_singlepak.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym, '--mode', 'all']),
        ('rumble', ['python3', 'tools/ring/test_rumble.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('n64-voices', ['python3', 'tools/ring/test_n64_voices.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('autodrive', ['python3', 'tools/ring/test_autodrive.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym, '--elf', elf]),
        ('color-profiles', ['python3', 'tools/ring/test_color_profiles.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('stereo-panning', ['python3', 'tools/ring/test_stereo_panning.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('subpixel-proj', ['python3', 'tools/ring/test_subpixel_projection.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('director', ['python3', 'tools/ring/test_director.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('director-mp-extras', ['python3', 'tools/ring/test_director_and_multipak_extras.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('ring-menus', ['python3', 'tools/ring/test_ring_menus.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('ring-results-errors', ['python3', 'tools/ring/test_ring_results_and_errors.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('ring-shuffle', ['python3', 'tools/ring/test_ring_shuffle.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('diag-spectators', ['python3', 'tools/ring/test_diag_and_spectators.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('factory-reset', ['python3', 'tools/ring/test_factory_reset.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('audio-rumble-edges', ['python3', 'tools/ring/test_audio_and_rumble_edges.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('coverage-gaps', ['python3', 'tools/ring/test_coverage_gaps.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('multipak-compat', ['python3', 'tools/ring/test_multipak_compat.py', '--runner', runner, '--bios', bios, '--rom', rom, '--stock-rom', stock, '--sym', sym]),
        ('multipak-mixed-4p', ['python3', 'tools/ring/test_multipak_mixed_4p.py', '--runner', runner, '--bios', bios, '--rom', rom, '--stock-rom', stock, '--sym', sym]),
    ]
    # Include the remaining new QA suites automatically if present
    optional_new = [
        ('ring-audio-and-modes', ['python3', 'tools/ring/test_ring_audio_and_modes.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('options-rumble-singlepak-edges', ['python3', 'tools/ring/test_options_rumble_and_singlepak_edges.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym, '--elf', elf]),
        ('ghost-erase-flash-recovery', ['python3', 'tools/ring/test_ghost_erase_and_flash_recovery.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('mirror-gp-and-skies', ['python3', 'tools/ring/test_mirror_gp_and_skies.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf, '--jobs', '1']),
        ('director-interactive', ['python3', 'tools/ring/test_director_interactive.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('shared-audio-stereo-8p-rumble', ['python3', 'tools/ring/test_shared_audio_stereo_and_8p_rumble.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('ring-8p-finish-fault-recovery', ['python3', 'tools/ring/test_ring_8p_finish_and_fault_recovery.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('ghost-overflow-stress', ['python3', 'tools/ring/test_ghost_overflow_stress.py', '--runner', runner, '--bios', bios]),
        ('audio-quality-stereo-e2e', ['python3', 'tools/ring/test_audio_quality_and_stereo_e2e.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('link-error-reentry', ['python3', 'tools/ring/test_link_error_and_reentry.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('wave3-gameplay-edges', ['python3', 'tools/ring/test_wave3_gameplay_edges.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf, '--stock-rom', stock]),
        ('nor-flash-protocol', ['python3', 'tools/ring/test_nor_flash_protocol.py']),
        ('options-perf-and-ui', ['python3', 'tools/ring/test_options_perf_and_ui.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('results-colors-and-scoring', ['python3', 'tools/ring/test_results_colors_and_scoring.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('mirror-trophies-persistence', ['python3', 'tools/ring/test_mirror_trophies_persistence.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('ghost-spilled-live-e2e', ['python3', 'tools/ring/test_ghost_spilled_live_e2e.py', '--runner', runner, '--bios', bios, '--rom', rom, '--stock-rom', stock]),
        ('shuffle-bag-and-subpixel', ['python3', 'tools/ring/test_shuffle_bag_and_subpixel.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('vs-cpu-fill', ['python3', 'tools/ring/test_vs_cpu_fill.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf, '--stock-rom', stock]),
        ('cpu-fill-lifecycle', ['python3', 'tools/ring/test_cpu_fill_lifecycle.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('singlepak-edges', ['python3', 'tools/ring/test_singlepak_edges.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('audio-pcm-audit', ['python3', 'tools/ring/test_audio_pcm_audit.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('release-matrix-stress', ['python3', 'tools/ring/test_release_matrix_stress.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('save-corruption-fuzz', ['python3', 'tools/ring/test_save_corruption_fuzz.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('wave6-coverage-closure', ['python3', 'tools/ring/test_wave6_coverage_closure.py', '--runner', runner, '--bios', bios, '--rom', rom, '--elf', elf]),
        ('hw-errata-audit', ['python3', 'tools/ring/test_hw_errata_audit.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('markers-and-mirror-oam', ['python3', 'tools/ring/test_markers_and_mirror_oam.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('rumble-events-full', ['python3', 'tools/ring/test_rumble_events_full.py', '--runner', runner, '--bios', bios, '--rom', rom]),
        ('battle-autodrive-completion', ['python3', 'tools/ring/test_battle_autodrive_completion.py', '--runner', runner, '--bios', bios, '--rom', rom, '--sym', sym]),
        ('physics-parity', ['python3', 'tools/ring/test_physics_parity.py', '--runner', runner, '--bios', bios, '--stock-rom', stock, '--ring-rom', rom]),
    ]
    for name, cmd in optional_new:
        if (root / cmd[1]).exists():
            suites.append((name, cmd))
    return suites


def run_one(root: Path, name: str, cmd: list[str], cov_file: Path) -> tuple[str, int, float, str]:
    env = os.environ.copy()
    env['MKSC_COVERAGE_FILE'] = str(cov_file)
    t0 = time.time()
    res = subprocess.run([str(x) for x in cmd], cwd=root, env=env, capture_output=True, text=True)
    dt = round(time.time() - t0, 1)
    tail = (res.stdout + '\n' + res.stderr)[-1200:]
    return name, res.returncode, dt, tail


def merge_bitmaps(paths: list[Path], out_path: Path) -> int:
    merged = bytearray(COV_TOTAL_BYTES)
    count = 0
    for p in paths:
        if not p.exists():
            continue
        raw = p.read_bytes()
        if len(raw) != COV_TOTAL_BYTES:
            continue
        # Fast int-chunk OR via Python big-int (530 KiB OR takes <2 ms!)
        a = int.from_bytes(merged, 'little')
        b = int.from_bytes(raw, 'little')
        merged = bytearray((a | b).to_bytes(COV_TOTAL_BYTES, 'little'))
        count += 1
    out_path.write_bytes(merged)
    return count


def main():
    root = Path(__file__).resolve().parents[2]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--rom', type=Path, default=root / 'mksc-ring.gba')
    p.add_argument('--elf', type=Path, default=root / 'mksc-ring.elf')
    p.add_argument('--map', type=Path, default=root / 'mksc-ring.map')
    p.add_argument('--sym', type=Path, default=root / 'mksc-ring.sym')
    p.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 2))
    p.add_argument('--out-cov', type=Path, default=Path('/tmp/mksc_cov_merged.bin'))
    p.add_argument('--out-json', type=Path, default=Path('/tmp/mksc_cov_merged.json'))
    p.add_argument('--cache-dir', type=Path, default=None, help='Persist per-suite .cov files here and skip fresh ones')
    p.add_argument('--only', nargs='*', default=None, help='Optional subset of suite names')
    a = p.parse_args()

    suites = default_suites(root, a.runner.resolve(), a.bios.resolve(), a.rom.resolve(), a.elf.resolve(), a.sym.resolve())
    if a.only:
        wanted = set(a.only)
        suites = [(n, c) for n, c in suites if n in wanted]

    t_all = time.time()
    failures = []
    rom_mtime = a.rom.resolve().stat().st_mtime
    if a.cache_dir:
        a.cache_dir.mkdir(parents=True, exist_ok=True)
        cov_dir = a.cache_dir
        td_ctx = None
    else:
        td_ctx = tempfile.TemporaryDirectory()
        cov_dir = Path(td_ctx.name)

    try:
        cov_paths = {n: cov_dir / f'{n}.cov' for n, _ in suites}
        to_run = []
        for n, c in suites:
            cp = cov_paths[n]
            if a.cache_dir and cp.exists() and cp.stat().st_size == COV_TOTAL_BYTES and cp.stat().st_mtime >= rom_mtime:
                print(f'  CACHED {n:28s}', flush=True)
            else:
                to_run.append((n, c))

        if to_run:
            print(f'Running {len(to_run)}/{len(suites)} coverage suites across {a.jobs} parallel workers...', flush=True)
            with ThreadPoolExecutor(max_workers=a.jobs) as ex:
                futs = {ex.submit(run_one, root, n, c, cov_paths[n]): n for n, c in to_run}
                for fut in as_completed(futs):
                    name, rc, dt, tail = fut.result()
                    if rc == 0:
                        print(f'  PASS {name:30s} ({dt:5.1f}s)', flush=True)
                    else:
                        print(f'  FAIL {name:30s} ({dt:5.1f}s)\n{tail}', file=sys.stderr, flush=True)
                        failures.append(name)

        all_covs = list(cov_dir.glob('*.cov')) if a.cache_dir else list(cov_paths.values())
        n_merged = merge_bitmaps(all_covs, a.out_cov)
        print(f'Merged {n_merged} coverage bitmaps in {time.time() - t_all:.1f}s -> {a.out_cov}', flush=True)
    finally:
        if td_ctx is not None:
            td_ctx.cleanup()

    subprocess.run([
        'python3', 'tools/ring/analyze_coverage.py',
        '--elf', str(a.elf), '--map', str(a.map),
        '--cov', str(a.out_cov), '--json', str(a.out_json),
    ], cwd=root, check=True)

    if failures:
        raise SystemExit(f'Coverage run had {len(failures)} failing suite(s): {failures}')


if __name__ == '__main__':
    main()
