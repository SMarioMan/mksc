@ Optional high-resolution Mario Kart 64 US & JP character voice banks.
@ Generated into build-ring/n64-voices.{bin,s} by tools/ring/generate_n64_voices.py.
.section .rodata
.ifdef MKSC_RING_N64_VOICES
.include "build-ring/n64-voices.s"
.endif
