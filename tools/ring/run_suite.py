#!/usr/bin/env python3
"""Default-independent, explicit-flag master test suite for MKSC Definitive Edition.

Builds dedicated explicit-flag ROMs for every test category so changing user-facing
fresh-save defaults can never break a test or silently soften performance coverage:
  - definitive.gba      (--profile definitive): options, mixed-settings, saves, audio, menus
  - max-stress.gba      (--profile max-stress): ALL performance, 8P rendering, audio & fault tests
  - original-vis.gba    (--balloon-colors original --player-markers off --minimap-markers original --link-scoring original)
  - sunset-us.gba       (--sunset-art us)
  - shared-boot.gba     (--music shared --boot-ring)
"""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import time

STOCK_SHA1 = '9d327c030c3e2d9007990518594f70c3340ac56f'


def build_variant(root: Path, builds_dir: Path, name: str, flags: list[str], jobs: int):
    cmd = ['python3', 'tools/ring/build.py', '--jobs', str(jobs)] + flags
    print(f'BUILD {name}: {" ".join(flags)}', flush=True)
    subprocess.run(cmd, cwd=root, check=True)
    for ext in ('gba', 'elf', 'sym'):
        shutil.copyfile(root / f'mksc-ring.{ext}', builds_dir / f'{name}.{ext}')
    rom_size = (builds_dir / f'{name}.gba').stat().st_size
    assert rom_size == 8 * 1024 * 1024, f'{name}.gba size {rom_size} != 8 MiB!'
    return builds_dir / f'{name}.gba', builds_dir / f'{name}.elf', builds_dir / f'{name}.sym'


def run_step(root: Path, results_dir: Path, name: str, cmd: list[str], passed: list):
    print(f'START {name}', flush=True)
    t0 = time.time()
    res = subprocess.run([str(x) for x in cmd], cwd=root, capture_output=True, text=True)
    dt = round(time.time() - t0, 1)
    (results_dir / f'{name}.log').write_text(res.stdout + '\n--- STDERR ---\n' + res.stderr)
    if res.returncode != 0:
        print(f'FAIL  {name} ({dt}s):', flush=True)
        print(res.stdout[-1500:], flush=True)
        print(res.stderr[-1500:], file=sys.stderr, flush=True)
        raise SystemExit(f'Suite aborted on {name}')
    summary_line = ''
    for line in reversed(res.stdout.splitlines()):
        if line.strip().startswith('PASS'):
            summary_line = ' — ' + line.strip()
            break
    print(f'PASS  {name} ({dt}s){summary_line}', flush=True)
    passed.append((name, dt))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runner', type=Path, default=Path('/home/antigravity/mgba/build/mgba-link'))
    p.add_argument('--bios', type=Path, required=True)
    p.add_argument('--results', type=Path, default=Path('/tmp/mksc_suite_results'))
    p.add_argument('--preview-dir', type=Path, default=None)
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--quick', action='store_true', help='Skip long 8P audio/all-courses endurance tests')
    p.add_argument('--start-from', default=None, help='Optional step name to resume from')
    p.add_argument('--stop-after', default=None, help='Optional step name to stop cleanly after')
    p.add_argument('--reuse-builds', action='store_true', help='Reuse existing variant builds in --results/builds')
    p.add_argument('--mk64-usa', type=Path, default=None, help='Optional MK64 USA .z64 ROM for N64 voices')
    p.add_argument('--mk64-jpn', type=Path, default=None, help='Optional MK64 JPN .z64 ROM for N64 voices')
    p.add_argument('--yoshis-story', type=Path, default=None, help='Optional Yoshi\'s Story .z64 ROM for Yoshi voices')
    a = p.parse_args()

    voice_flags = []
    if a.mk64_usa:
        voice_flags += ['--mk64-usa', str(a.mk64_usa.resolve())]
    if a.mk64_jpn:
        voice_flags += ['--mk64-jpn', str(a.mk64_jpn.resolve())]
    if a.yoshis_story:
        voice_flags += ['--yoshis-story', str(a.yoshis_story.resolve())]

    root = Path(__file__).resolve().parents[2]
    results = a.results.resolve()
    builds = results / 'builds'
    results.mkdir(parents=True, exist_ok=True)
    builds.mkdir(parents=True, exist_ok=True)
    runner = a.runner.resolve()
    bios = a.bios.resolve()
    passed = []
    started = a.start_from is None
    stopped = False

    def step(name: str, cmd: list[str]):
        nonlocal started, stopped
        if stopped:
            return
        if not started:
            if name == a.start_from:
                started = True
            else:
                return
        run_step(root, results, name, cmd, passed)
        if a.stop_after and name == a.stop_after:
            stopped = True

    # 0. Stock matching build + ROM-free Python/release checks (includes test_patcher_web.py!)
    if started and not a.reuse_builds:
        step('stock-match', ['make', f'-j{a.jobs}'])
        assert hashlib.sha1((root / 'mksc.gba').read_bytes()).hexdigest() == STOCK_SHA1
    step('release-unittests',
         ['python3', '-m', 'unittest', 'discover', '-s', 'tools/release', '-p', 'test_*.py', '-v'])
    py_files = sorted(str(p) for p in list((root / 'tools/release').glob('*.py')) + list((root / 'tools/ring').glob('*.py')))
    step('py-compile', ['python3', '-m', 'py_compile'] + py_files)

    # Build all explicit ROM variants (ringSettings.o-only fast rebuilds after first!)
    def get_variant(name: str, flags: list[str]):
        if a.reuse_builds and all((builds / f'{name}.{ext}').exists() for ext in ('gba', 'elf', 'sym')):
            return builds / f'{name}.gba', builds / f'{name}.elf', builds / f'{name}.sym'
        return build_variant(root, builds, name, flags + voice_flags, a.jobs)

    def_rom, def_elf, def_sym = get_variant('definitive', ['--profile', 'definitive'])
    ms_rom, ms_elf, ms_sym = get_variant('max-stress', ['--profile', 'max-stress'])
    orig_rom, orig_elf, orig_sym = get_variant(
        'original-vis',
        ['--profile', 'definitive', '--balloon-colors', 'original',
         '--player-markers', 'off', '--minimap-markers', 'original', '--link-scoring', 'original'],
    )
    us_rom, us_elf, _ = get_variant('sunset-us', ['--profile', 'definitive', '--sunset-art', 'us'])
    sb_rom, sb_elf, sb_sym = get_variant(
        'shared-boot',
        ['--profile', 'definitive', '--music', 'shared', '--boot-ring'],
    )
    # Restore working mksc-ring.{gba,elf,sym} to the default definitive build
    if not a.reuse_builds:
        for ext in ('gba', 'elf', 'sym'):
            shutil.copyfile(builds / f'definitive.{ext}', root / f'mksc-ring.{ext}')

    # 1. Static / Kernel / Unit tests
    step('hot-code', ['python3', 'tools/ring/test_hot_code.py', '--elf', def_elf])
    step('restored-audio',
         ['python3', 'tools/ring/test_restored_audio.py', '--rom', def_rom, '--elf', def_elf])
    step('audio-queue',
         ['python3', 'tools/ring/test_audio_queue.py', '--runner', runner, '--bios', bios, '--results', results / 'audio-queue'])
    for unit in ('collision', 'projection', 'projection_divide', 'divide', 'target', 'oam_cell',
                 'camera', 'sound_control', 'sound_volume', 'stereo_sfx_unit', 'shared_themes', 'identity_atlas'):
        step(f'unit-{unit}',
             ['python3', f'tools/ring/test_{unit}.py', '--runner', runner, '--bios', bios, '--results', results / f'unit-{unit}'])

    # 2. Definitive Options, Saves, Ghost Archive, Feature Toggles, Mirror, Time Trial, Battle AI, Single-Pak, Stereo
    opt_cmd = ['python3', 'tools/ring/test_options.py', '--runner', runner, '--bios', bios,
               '--rom', def_rom, '--sym', def_sym, '--stock-rom', root / 'mksc.gba']
    if a.preview_dir:
        opt_cmd += ['--preview-dir', a.preview_dir]
    step('options-v2', opt_cmd)

    ft_cmd = ['python3', 'tools/ring/test_feature_toggles.py', '--runner', runner, '--bios', bios,
              '--rom-enhanced', def_rom, '--elf-enhanced', def_elf,
              '--rom-original', orig_rom, '--elf-original', orig_elf]
    if a.preview_dir:
        ft_cmd += ['--out-dir', a.preview_dir]
    step('feature-toggles', ft_cmd)

    step('saves',
         ['python3', 'tools/ring/test_saves.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('ghost-archive',
         ['python3', 'tools/ring/test_ghost_archive.py', '--rom', def_rom, '--sym', def_sym])
    step('ghost-determinism',
         ['python3', 'tools/ring/test_ghost_determinism.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym, '--workers', str(a.jobs)])
    step('autodrive',
         ['python3', 'tools/ring/test_autodrive.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym, '--elf', def_elf])
    step('autodrive-quality',
         ['python3', 'tools/ring/test_autodrive_quality.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym, '--jobs', str(a.jobs)])
    step('timetrial-qol',
         ['python3', 'tools/ring/test_timetrial_qol.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('stereo-panning',
         ['python3', 'tools/ring/test_stereo_panning.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])

    mir_cmd = ['python3', 'tools/ring/test_mirror.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym]
    if a.preview_dir:
        mir_cmd += ['--out-dir', a.preview_dir]
    step('mirror', mir_cmd)

    mir8_cmd = ['python3', 'tools/ring/test_mirror_8p.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf]
    if a.preview_dir:
        mir8_cmd += ['--out-dir', a.preview_dir]
    step('mirror-8p', mir8_cmd)

    step('battle-ai',
         ['python3', 'tools/ring/test_battle_ai.py', '--runner', runner, '--bios', bios, '--rom', ms_rom, '--sym', ms_sym])
    step('singlepak-all',
         ['python3', 'tools/ring/test_singlepak.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym, '--mode', 'all'])
    step('rumble',
         ['python3', 'tools/ring/test_rumble.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('color-profiles',
         ['python3', 'tools/ring/test_color_profiles.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    if 'ring_n64VoiceSamples' in def_sym.read_text():
        step('n64-voices',
             ['python3', 'tools/ring/test_n64_voices.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('ring-menus',
         ['python3', 'tools/ring/test_ring_menus.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('multipak-compat',
         ['python3', 'tools/ring/test_multipak_compat.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym, '--stock-rom', root / 'mksc.gba'])
    step('ghost-exchange',
         ['python3', 'tools/ring/test_ghost_exchange.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--stock-rom', root / 'mksc.gba', '--elf', def_elf])
    step('ghost-8traded-migration',
         ['python3', 'tools/ring/test_ghost_8traded_and_migration.py', '--runner', runner, '--bios', bios, '--rom', def_rom])
    step('director',
         ['python3', 'tools/ring/test_director.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('stock-audio-parity',
         ['python3', 'tools/ring/test_stock_audio_parity.py', '--runner', runner, '--bios', bios,
          '--stock-rom', root / 'mksc.gba', '--stock-elf', root / 'mksc.elf',
          '--ring-rom', def_rom, '--ring-elf', def_elf, '--results', results / 'stock-audio-parity'])
    step('rainbow-intro',
         ['python3', 'tools/ring/test_rainbow_intro.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('lobby',
         ['python3', 'tools/ring/test_lobby.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf, '--results', results / 'lobby'])
    step('singleplayer',
         ['python3', 'tools/ring/test_singleplayer.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf, '--results', results / 'singleplayer'])
    step('display-rate',
         ['python3', 'tools/ring/test_display_rate.py', '--runner', runner, '--bios', bios, '--rom', ms_rom, '--results', results / 'display-rate'])
    step('spawns',
         ['python3', 'tools/ring/test_spawns.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf, '--players', '2', '8', '--results', results / 'spawns'])
    step('diag-and-spectators',
         ['python3', 'tools/ring/test_diag_and_spectators.py', '--runner', runner, '--bios', bios, '--rom', ms_rom, '--elf', ms_elf])
    step('coverage-gaps',
         ['python3', 'tools/ring/test_coverage_gaps.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf])
    step('timetrial-splits',
         ['python3', 'tools/ring/test_timetrial_splits.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('mirror-deep',
         ['python3', 'tools/ring/test_mirror_deep.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('subpixel-projection',
         ['python3', 'tools/ring/test_subpixel_projection.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('ring-results-errors',
         ['python3', 'tools/ring/test_ring_results_and_errors.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf])
    step('factory-reset',
         ['python3', 'tools/ring/test_factory_reset.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--sym', def_sym])
    step('audio-rumble-edges',
         ['python3', 'tools/ring/test_audio_and_rumble_edges.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf])
    step('fuzz-stability',
         ['python3', 'tools/ring/test_fuzz_stability.py', '--runner', runner, '--bios', bios, '--rom', def_rom, '--elf', def_elf])
    step('visual-regression',
         ['python3', 'tools/ring/test_visual_regression.py', '--runner', runner, '--bios', bios, '--rom', def_rom])
    step('multipak-mixed-4p',
         ['python3', 'tools/ring/test_multipak_mixed_4p.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--stock-rom', root / 'mksc.gba', '--sym', def_sym])
    step('director-multipak-extras',
         ['python3', 'tools/ring/test_director_and_multipak_extras.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('ring-shuffle',
         ['python3', 'tools/ring/test_ring_shuffle.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('mirror-gp-award',
         ['python3', 'tools/ring/test_mirror_gp_award.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--sym', def_sym])
    step('nor-save',
         ['python3', 'tools/ring/test_nor_save.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('ghost-lifecycle',
         ['python3', 'tools/ring/test_ghost_lifecycle.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom])
    step('ring-audio-and-modes',
         ['python3', 'tools/ring/test_ring_audio_and_modes.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('options-rumble-singlepak-edges',
         ['python3', 'tools/ring/test_options_rumble_and_singlepak_edges.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--sym', def_sym, '--elf', def_elf])
    step('ghost-erase-flash-recovery',
         ['python3', 'tools/ring/test_ghost_erase_and_flash_recovery.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom])
    step('mirror-gp-and-skies',
         ['python3', 'tools/ring/test_mirror_gp_and_skies.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf, '--jobs', str(a.jobs)])
    step('director-interactive',
         ['python3', 'tools/ring/test_director_interactive.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('shared-audio-stereo-8p-rumble',
         ['python3', 'tools/ring/test_shared_audio_stereo_and_8p_rumble.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('ring-8p-finish-fault-recovery',
         ['python3', 'tools/ring/test_ring_8p_finish_and_fault_recovery.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])

    # 3. Sunset Wilds (both explicit JP and explicit US!), Course Menu, Start Music, Mixed Settings
    step('sunset-jp',
         ['python3', 'tools/ring/test_sunset_art.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf, '--sunset-art', 'jp', '--players', '2', '--results', results / 'sunset-jp'])
    step('sunset-us',
         ['python3', 'tools/ring/test_sunset_art.py', '--runner', runner, '--bios', bios,
          '--rom', us_rom, '--elf', us_elf, '--sunset-art', 'us', '--players', '2', '--results', results / 'sunset-us'])
    step('course-menu',
         ['python3', 'tools/ring/test_course_menu.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--players', '4', '--results', results / 'course-menu'])
    step('start-music-shared',
         ['python3', 'tools/ring/test_start_music.py', '--runner', runner, '--bios', bios,
          '--rom', sb_rom, '--elf', sb_elf, '--boot-ring', '--players', '4',
          '--reference-rom', def_rom, '--reference-elf', def_elf, '--results', results / 'start-music'])
    step('mixed-settings',
         ['python3', 'tools/ring/test_mixed_settings.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf, '--results', results / 'mixed-settings'])
    step('ghost-overflow-stress',
         ['python3', 'tools/ring/test_ghost_overflow_stress.py', '--runner', runner, '--bios', bios])
    step('audio-quality-stereo-e2e',
         ['python3', 'tools/ring/test_audio_quality_and_stereo_e2e.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('link-error-reentry',
         ['python3', 'tools/ring/test_link_error_and_reentry.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('wave3-gameplay-edges',
         ['python3', 'tools/ring/test_wave3_gameplay_edges.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf, '--stock-rom', root / 'mksc.gba'])
    step('nor-flash-protocol',
         ['python3', 'tools/ring/test_nor_flash_protocol.py'])
    step('options-perf-and-ui',
         ['python3', 'tools/ring/test_options_perf_and_ui.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--sym', def_sym])
    step('results-colors-and-scoring',
         ['python3', 'tools/ring/test_results_colors_and_scoring.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('mirror-trophies-persistence',
         ['python3', 'tools/ring/test_mirror_trophies_persistence.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom])
    step('ghost-spilled-live-e2e',
         ['python3', 'tools/ring/test_ghost_spilled_live_e2e.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--stock-rom', root / 'mksc.gba'])
    step('shuffle-bag-and-subpixel',
         ['python3', 'tools/ring/test_shuffle_bag_and_subpixel.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom])
    step('vs-cpu-fill',
         ['python3', 'tools/ring/test_vs_cpu_fill.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf, '--stock-rom', root / 'mksc.gba'])
    step('cpu-fill-lifecycle',
         ['python3', 'tools/ring/test_cpu_fill_lifecycle.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    step('singlepak-edges',
         ['python3', 'tools/ring/test_singlepak_edges.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--sym', def_sym])
    if 'ring_n64VoiceSamples' in def_sym.read_text():
        step('audio-pcm-audit',
             ['python3', 'tools/ring/test_audio_pcm_audit.py', '--runner', runner, '--bios', bios,
              '--rom', def_rom, '--sym', def_sym])
    step('release-matrix-stress',
         ['python3', 'tools/ring/test_release_matrix_stress.py', '--runner', runner, '--bios', bios,
          '--rom', def_rom, '--elf', def_elf])
    if not a.quick:
        step('mirror-all40-sweep',
             ['python3', 'tools/ring/test_mirror_all40_sweep.py', '--runner', runner, '--bios', bios,
              '--rom', def_rom, '--elf', def_elf, '--workers', str(max(2, a.jobs))])

    # 4. Max-Stress 8P Performance, Rendering, Fault Injection, Map Display & Endurance
    step('menu-perf-max-stress',
         ['python3', 'tools/ring/test_menu_perf.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--elf', ms_elf, '--results', results / 'menu-perf'])
    step('rendering-max-stress',
         ['python3', 'tools/ring/test_rendering.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--results', results / 'rendering'])
    step('game-8p-max-stress',
         ['python3', 'tools/ring/test_game.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--players', '8', '--modes', 'vs', 'battle', 'gp', '--results', results / 'game-8p'])
    step('ring-faults-max-stress',
         ['python3', 'tools/ring/test_ring_faults.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--elf', ms_elf, '--results', results / 'ring-faults'])
    step('ring-endurance-quick',
         ['python3', 'tools/ring/test_ring_endurance.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--elf', ms_elf, '--quick'])
    step('map-display-9p-max-stress',
         ['python3', 'tools/ring/test_map_display.py', '--runner', runner, '--bios', bios,
          '--rom', ms_rom, '--elf', ms_elf, '--consoles', '9', '--modes', 'vs', 'battle',
          '--workers', '1', '--results', results / 'map-9p'])

    if not a.quick:
        step('full-stress-max',
             ['python3', 'tools/ring/test_full_stress.py', '--runner', runner, '--bios', bios,
              '--rom', ms_rom, '--elf', ms_elf])
        step('ring-endurance-full',
             ['python3', 'tools/ring/test_ring_endurance.py', '--runner', runner, '--bios', bios,
              '--rom', ms_rom, '--elf', ms_elf])
        step('gp-cup-8p',
             ['python3', 'tools/ring/test_gp_cup.py', '--runner', runner, '--bios', bios,
              '--rom', ms_rom, '--elf', ms_elf, '--players', '8', '--races', '4', '--autofire',
              '--results', results / 'gp-cup-8p'])
        step('all-tt-ghosts',
             ['python3', 'tools/ring/test_all_tt_ghosts.py', '--runner', runner, '--bios', bios,
              '--rom', def_rom, '--sym', def_sym])
        step('audio-12k-max-stress',
             ['python3', 'tools/ring/test_audio.py', '--runner', runner, '--bios', bios,
              '--rom', ms_rom, '--elf', ms_elf, '--audio-policy', 'normal', '--frames', '12000',
              '--results', results / 'audio-12k'])
        step('heavy-courses-max-stress',
             ['python3', 'tools/ring/test_all_courses.py', '--runner', runner, '--bios', bios,
              '--rom', ms_rom, '--elf', ms_elf, '--audio-policy', 'normal', '--workers', '1',
              '--complete', '--frames', '10000', '--courses', 'battle-2', 'super-19', 'retro-19',
              '--results', results / 'heavy-courses'])

    total_s = round(sum(dt for _, dt in passed), 1)
    print(f'\nALL {len(passed)} SUITE CHECKS PASSED in {total_s}s!', flush=True)


if __name__ == '__main__':
    main()
