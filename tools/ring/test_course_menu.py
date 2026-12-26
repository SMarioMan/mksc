#!/usr/bin/env python3
"""Check native Retro course lettering with native L/R navigation."""
import argparse,hashlib,json,re,subprocess
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
for key in ('runner','rom','bios','results'):p.add_argument('--'+key,required=True,type=Path)
p.add_argument('--players',type=int,choices=range(2,9),default=8)
a=p.parse_args();a.results.mkdir(parents=True,exist_ok=True)
rows=[]
def tap(frame,key,players):
 for j in players:rows.extend([(frame,j,key),(frame+6,j,0)])
# On a fresh Definitive Edition save, Extra (Retro) tracks start locked; enable
# UNLOCK ALL (Options row 13) on P0 so union unlock sharing unlocks Retro for all peers.
tap(420,8,range(a.players))
tap(500,8,range(a.players))
for f in (570,590,610):tap(f,128,(0,))
tap(640,1,(0,))
for idx in range(13):tap(720+idx*14,128,(0,))
tap(915,16,(0,))
tap(945,2,(0,))
tap(1065,8,(0,))
shift=405
for line in (Path(__file__).parent/'inputs/ring-vs.csv').read_text().splitlines():
 f,i,k=line.split(',');f=int(f)
 if int(i) or f<800 or f>=2230:continue
 rows.extend((f+shift,j,int(k,16)) for j in range(a.players if f<1500 or f in (2000,2015) else 1))
rows.extend([(2800+shift,0,256),(2815+shift,0,0)])
inputs=a.results/'inputs.csv';inputs.write_text(''.join(f'{f},{i},{k:x}\n' for f,i,k in sorted(rows)))
proc=subprocess.run([str(a.runner),'--ring', '--ring-quantum', '2048','--rom',str(a.rom),'--bios',str(a.bios),'--players',str(a.players),'--frames',str(3350+shift),
 '--input',str(inputs),'--dump','0x0202B5E4','--screens',str(a.results/'retro')],capture_output=True,text=True,timeout=600)
(a.results/'result.json').write_text(proc.stdout);(a.results/'result.stderr').write_text(proc.stderr)
assert proc.returncode==0 and not proc.stderr,(proc.returncode,proc.stderr)
data=json.loads(proc.stdout);assert data['bios']=='real' and data['collisions']==0
font=[list(map(int,x.split(','))) for x in re.findall(r'\{([\d,]+)\}',(Path(__file__).resolve().parents[2]/'src/ringFont.h').read_text())]
from ringsyms import color_profiles
def rgb555_to_888(c):
 r,g,b=c&31,(c>>5)&31,(c>>10)&31
 return bytes(((r<<3)|(r>>2),(g<<3)|(g>>2),(b<<3)|(b>>2)))
ink_rgb555=13|(0<<5)|(18<<10)
ink_colors={rgb555_to_888(ink_rgb555)}|{rgb555_to_888(lut(ink_rgb555)) for lut in color_profiles(a.rom).values()}
names=json.loads((Path(__file__).parent/'fixtures/native-retro-mushroom.json').read_text())
for node in data['nodes']:
 assert node['dump'][0]==1,'R did not switch the native course page to Retro'
 slot=node['slot'];raw=(a.results/f'retro-{slot}.ppm').read_bytes().split(b'\n255\n')[1]
 for i,item in enumerate(names):
  ink=bytes(raw[(y*240+x)*3:(y*240+x)*3+3] in ink_colors for y in range(83+i*16,94+i*16) for x in range(138,235))
  assert hashlib.sha256(ink).hexdigest()==item['ink_sha256'],(slot,item['name'],'Native lettering changed')
print(f'PASS native Retro menu: all four course names and native R-button page switch on {a.players} consoles',flush=True)
