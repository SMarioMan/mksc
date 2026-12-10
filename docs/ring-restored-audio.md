# Optional restored audio samples

The default build keeps the original samples and 10,512 Hz mixer rate. To enable
the bundled **Music Restoration** (uncompressed Roland SC-8850 samples + fast
21,024 Hz ARM IWRAM mixer), run:

```sh
python3 tools/ring/build.py --music shared --boot-ring --music-restoration
```

`build_release.py` accepts `--music-restoration` (and optional `--audio-freq`
with `10512`, `15768`, `18157`, or `21024`, defaulting to `21024` when restored
audio is enabled). Omitting `--music-restoration` restores the original audio
assets and native 10,512 Hz mixer on the next build.

The relocatable assets live in `data/restored-audio/` (37 instrument/bank
objects, one changed native waveform, and `samples.bin`, retaining all 378
original data relocations and 89 linker-owned sample references with no fixed
`0x08400000` addresses). Passing `--music-restoration-ips PATH` re-imports
`data/restored-audio/` from a local IPS matching SHA-256
`ebbad9fbb573b38c0bb18a811b7cff5bf2cdf3ab14be030cdb681f9f8772ae42`.

When `RING_MUSIC_RESTORE=1` is enabled, `asm/m4a_1.s` enables
`MKSC_RING_FAST_MIXER` (4×-unrolled fixed-rate loop and single-`ldrsb`/single-`mul`
pitched loop inside the existing 896-byte `SoundMainRAM_Buffer` in IWRAM) and
`m4aSoundInit` defaults to **21,024 Hz** with 9-bit PWM (`SOUND_MODE_DA_BIT_9`)
and `pcmDmaPeriod = 1584 / 352 = 4` (zero extra IWRAM). Combined with the
`ring_exchange` veneer optimization, 8-player Battle runs at full 60 FPS with
~38,000 cycles/frame of idle headroom.

Check the linked audio against the bundled assets (and optionally the IPS):

```sh
python3 tools/ring/test_restored_audio.py \
  --rom mksc-ring.gba --elf mksc-ring.elf
```

The clean US build must still produce SHA-1
`9d327c030c3e2d9007990518594f70c3340ac56f`.
