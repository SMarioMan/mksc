#!/usr/bin/env python3
"""Verify that hot serial/render code is loaded in IWRAM and that the loaded
RAM code stays below the system stack reserve (0x03007700)."""
import argparse, subprocess
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--elf',required=True,type=Path)
a=p.parse_args()
symbols={}
for line in subprocess.check_output(['arm-none-eabi-nm','-n',str(a.elf)],text=True).splitlines():
 fields=line.split()
 if len(fields)==3:symbols[fields[2]]=int(fields[0],16)
start,end=symbols['__ring_irq_start'],symbols['__ring_irq_end']
assert end<=0x03007700,'Ring IRQ code overlaps the system stack reserve: %#x'%end
hot=('ring_serialHandler','ring_timerHandler','sub_SetHDMA','cam_CalcProjectActor','ring_mixFixFast')
missing=[name for name in hot if not start<=symbols.get(name,0)<end]
assert not missing,'Hot functions not loaded in IWRAM: '+', '.join(missing)
# ring_collideFast is linked after intr_main and reaches IWRAM through
# irq_init()'s fixed 512-byte copy of intr_main into sIntrMain.
intr,tail,tailEnd=symbols['intr_main'],symbols['ring_collideFast'],symbols['__ring_tail_end']
assert symbols['sIntrMain']==0x03002400,'sIntrMain moved: %#x'%symbols['sIntrMain']
assert intr<tail<tailEnd<=intr+0x200,'IWRAM tail code outside the intr_main copy: %#x-%#x'%(tail,tailEnd)
assert symbols['ring_collideFastIwram']==0x03002400+tail-intr,'ring_collideFastIwram mismatch'
assert not symbols['ring_collideFastIwram']&3,'IWRAM tail code misaligned'
print('PASS hot code: %s run from IWRAM; RAM code ends at %#x, below the 0x03007700 stack reserve; ring_collideFast runs at %#x (%d of %d tail bytes)'%(', '.join(hot),end,symbols['ring_collideFastIwram'],tailEnd-tail,intr+0x200-tail))
