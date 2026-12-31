#!/usr/bin/env python3
"""Verify IWRAM hot code placement, stack reserve, zero SWIs in IRQ handlers,
and bounded per-function stack frames to prevent sp_usr stack overflow."""
import argparse
from collections import defaultdict, deque
from pathlib import Path
import re
import subprocess


def parse_symbols(elf: Path):
    symbols = {}
    for line in subprocess.check_output(['arm-none-eabi-nm', '-n', str(elf)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3:
            symbols[fields[2]] = int(fields[0], 16)
    return symbols


def analyze_elf(elf: Path):
    out = subprocess.check_output(['arm-none-eabi-objdump', '-d', str(elf)], text=True)
    funcs = {}
    calls = defaultdict(set)
    swis = defaultdict(list)
    func_lines = defaultdict(list)
    word_at = {}
    word32_addrs = set()
    cur = None

    re_fn = re.compile(r'^([0-9a-f]{8}) <([^>]+)>:$')
    re_w32 = re.compile(r'^\s*([0-9a-f]+):\s+([0-9a-f]{8})\s+\.word\s+0x([0-9a-f]+)')
    re_h16 = re.compile(r'^\s*([0-9a-f]+):\s+([0-9a-f]{4})\s+')
    re_call = re.compile(r'\b(?:bl|blx|b|beq|bne|bgt|blt|bge|ble|bhi|bls|bcs|bcc)\s+[0-9a-f]+\s+<([^>+]+)>')
    re_push = re.compile(r'\b(?:push|stmdb\s+sp!?,)\s+\{([^}]+)\}')
    re_sub_sp = re.compile(r'\bsub\s+sp,\s+(?:sp,\s+)?#(0x[0-9a-fA-F]+|\d+)')
    re_ldr_pc = re.compile(r'\bldr\s+(r\d+),\s+\[pc,\s+#\d+\].*?\(([0-9a-f]+)')
    re_add_sp_r = re.compile(r'\badd\s+sp,\s+(r\d+)')

    for line in out.splitlines():
        m = re_fn.match(line)
        if m:
            cur = m.group(2)
            funcs[cur] = int(m.group(1), 16)
            continue
        if not cur:
            continue
        func_lines[cur].append(line)
        mw = re_w32.match(line)
        if mw:
            a = int(mw.group(1), 16)
            word_at[a] = int(mw.group(3), 16)
            word32_addrs.add(a)
        else:
            mh = re_h16.match(line)
            if mh:
                word_at[int(mh.group(1), 16)] = int(mh.group(2), 16)
        if '\tswi\t' in line or '\tsvc\t' in line:
            swis[cur].append(line.strip())
        mc = re_call.search(line)
        if mc and mc.group(1) != cur:
            calls[cur].add(mc.group(1))

    frames = {}
    for fn, fl in func_lines.items():
        push_bytes = 0
        sub_bytes = 0
        ldr_reg = {}
        seen_body_branch = False
        for line in fl:
            if not seen_body_branch:
                mp = re_push.search(line)
                if mp:
                    cnt = 0
                    for r in (x.strip() for x in mp.group(1).split(',')):
                        if '-' in r:
                            lo_r, hi_r = r.split('-')
                            cnt += int(hi_r[1:]) - int(lo_r[1:]) + 1
                        else:
                            cnt += 1
                    push_bytes += cnt * 4
                elif '\tbl\t' in line or '\tblx\t' in line or '\tpop\t' in line:
                    seen_body_branch = True
            ms = re_sub_sp.search(line)
            if ms:
                sub_bytes += int(ms.group(1), 0)
            ml = re_ldr_pc.search(line)
            if ml:
                reg = ml.group(1)
                addr = int(ml.group(2), 16)
                if addr in word_at:
                    val = word_at[addr]
                    if addr not in word32_addrs and (addr + 2) in word_at:
                        val = val | (word_at[addr + 2] << 16)
                    ldr_reg[reg] = val
            ma = re_add_sp_r.search(line)
            if ma and ma.group(1) in ldr_reg:
                val = ldr_reg[ma.group(1)]
                if val >= 0x80000000:
                    sub_bytes += (0x100000000 - val)
        frames[fn] = push_bytes + sub_bytes

    return funcs, calls, swis, frames, func_lines


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf', required=True, type=Path)
    a = p.parse_args()

    symbols = parse_symbols(a.elf)
    start, end = symbols['__ring_irq_start'], symbols['__ring_irq_end']
    assert end <= 0x030078B0, f'Ring IRQ code overlaps the system stack reserve: {end:#x}'

    hot = ('ring_serialHandler', 'ring_timerHandler', 'sub_SetHDMA', 'cam_CalcProjectActor', 'ring_mixFixFast')
    missing = [name for name in hot if not start <= symbols.get(name, 0) < end]
    assert not missing, 'Hot functions not loaded in IWRAM: ' + ', '.join(missing)

    for forbidden in ('__ring_queueWorldCellCold_veneer', '__ring_lookupSubpixel_veneer'):
        assert forbidden not in symbols, f'Forbidden cold veneer in .ring_irq: {forbidden}'

    assert 'ring_runWithSerialIrq' not in symbols, 'Forbidden nested-IRQ DMA trampoline ring_runWithSerialIrq present'
    assert 'ring_pollUartInVblank' in symbols, 'ring_pollUartInVblank missing'

    # ring_collideFast is linked after intr_main and reaches IWRAM through
    # irq_init()'s fixed 512-byte copy of intr_main into sIntrMain.
    intr, tail, tail_end = symbols['intr_main'], symbols['ring_collideFast'], symbols['__ring_tail_end']
    assert symbols['sIntrMain'] == 0x03002400, f"sIntrMain moved: {symbols['sIntrMain']:#x}"
    assert intr < tail < tail_end <= intr + 0x200, f'IWRAM tail code outside intr_main copy: {tail:#x}-{tail_end:#x}'
    assert symbols['ring_collideFastIwram'] == 0x03002400 + tail - intr, 'ring_collideFastIwram mismatch'
    assert not symbols['ring_collideFastIwram'] & 3, 'IWRAM tail code misaligned'

    funcs, calls, swis, frames, func_lines = analyze_elf(a.elf)

    # 1. Zero BIOS SWIs reachable from IRQ handlers or registered VBlank/VCount callbacks.
    # A nested SWI inside an IRQ clobbers lr_svc/spsr_svc if an outer BIOS SWI was preempted.
    irq_roots = (
        'main_vblankHandler', 'ring_pollUartInVblank',
        'vcount_irqHandler', 'ring_serialHandler', 'ring_timerHandler',
        'sub_8001DDC', 'sub_800C680', 'menuVblank', 'optVblank', 'gbm_vblank',
        'vcount_804AF74', 'mapDisplayVblank', 'error_vblank',
    )
    for root in irq_roots:
        if root not in funcs:
            continue
        seen = {root}
        q = deque([(root, [root])])
        while q:
            u, path = q.popleft()
            assert u not in swis, f"BIOS SWI reachable from IRQ root {root}: {' -> '.join(path)} ({swis[u]})"
            for v in calls[u]:
                if v not in seen:
                    seen.add(v)
                    q.append((v, path + [v]))

    # 2. Enforce strict per-function stack frame caps across Ring C code and globally.
    ring_prefixes = ('ring', 'opt', 'collideActive', 'uploadSplitHudSprite', 'battle_', 'vcount_', 'oam_')
    worst_ring = ('', 0)
    worst_global = ('', 0)
    for fn, sz in frames.items():
        if sz > worst_global[1]:
            worst_global = (fn, sz)
        assert sz <= 448, f'Stack frame too large globally: {fn} uses {sz} B (> 448 B)'
        if fn.startswith(ring_prefixes):
            if sz > worst_ring[1]:
                worst_ring = (fn, sz)
            assert sz <= 256, f'Ring C stack frame too large: {fn} uses {sz} B (> 256 B)'

    # 3. Verify SoundMain_1 allocates its 0x160 stereo PCM scratch AFTER MPlayMain/CgbSound.
    sm_lines = (
        func_lines['SoundMain_1']
        + func_lines['SoundMain_2']
        + func_lines['SoundMain_3']
        + func_lines['SoundMain_4']
    )
    sub_idx = [i for i, l in enumerate(sm_lines) if re.search(r'\bsub\s+sp,\s+#(?:352|0x160)\b', l)]
    bl_idx = [i for i, l in enumerate(sm_lines) if '<_0805F61E>' in l]
    assert len(sub_idx) == 1 and len(bl_idx) == 2, f'Unexpected SoundMain_1 layout: sub={sub_idx} bl={bl_idx}'
    assert sub_idx[0] > max(bl_idx), (
        f'SoundMain_1 allocates 0x160 stereo scratch (line {sub_idx[0]}) BEFORE MPlayMain/CgbSound ({bl_idx})!')

    print(
        f"PASS hot code: {', '.join(hot)} run from IWRAM; RAM code ends at {end:#x} "
        f"(<= 0x030078B0); ring_collideFast runs at {symbols['ring_collideFastIwram']:#x} "
        f"({tail_end - tail} of {intr + 0x200 - tail} tail bytes); "
        f"0 IRQ SWIs; max stack: Ring={worst_ring[0]} ({worst_ring[1]}B), "
        f"Global={worst_global[0]} ({worst_global[1]}B); SoundMain_1 defers 0x160 after MPlayMain"
    )


if __name__ == '__main__':
    main()
