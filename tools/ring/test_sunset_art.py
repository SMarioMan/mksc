#!/usr/bin/env python3
"""Verify the selected Sunset Wilds artwork and native course preview DMA."""
import argparse,hashlib,json,struct,subprocess
from pathlib import Path
from restore_battle_assets import apply_bps
from restore_sunset_assets import FIXTURE,source_assets,course_record
p=argparse.ArgumentParser(description=__doc__)
for key in ('runner','rom','elf','bios','results'):p.add_argument('--'+key,required=True,type=Path)
p.add_argument('--players',nargs='+',type=int,choices=range(2,9),default=[2,8])
p.add_argument('--sunset-art',choices=('original','japanese','us','jp'),default='jp')
a=p.parse_args();a.results.mkdir(parents=True,exist_ok=True)
is_jp = a.sunset_art in ('japanese','jp')
root=Path(__file__).resolve().parents[2];clean=(root/'baserom.gba').read_bytes();rom=a.rom.read_bytes()
symbols={f[2]:int(f[0],16) for line in subprocess.check_output(['arm-none-eabi-nm','-n',str(a.elf)],text=True).splitlines() if len(f:=line.split())==3}
us_assets=struct.pack('<I',len(course_record(clean)))+source_assets(clean)
us_size=struct.unpack_from('<I',us_assets)[0];us_course=us_assets[4:4+us_size];us_cover=us_assets[4+us_size:]
jp_assets=apply_bps(source_assets(clean),FIXTURE.read_bytes())
jp_size=struct.unpack_from('<I',jp_assets)[0];jp_course=jp_assets[4:4+jp_size];jp_cover=jp_assets[4+jp_size:]
course,cover=(jp_course,jp_cover) if is_jp else (us_course,us_cover)
size=len(course)
def word(at):return struct.unpack_from('<I',rom,at)[0]
data=symbols['courseData_bin']-0x08000000;record=data+word(data+26*4)
cover_address=word(symbols['_080E75C8']-0x08000000)-0x08000000
if 'ring_sunsetJapaneseCover' in symbols:
 assert rom[record:record+len(us_course)]==us_course,'US Sunset Wilds course sprite record missing from slot 26'
 assert rom[cover_address:cover_address+len(us_cover)]==us_cover,'US Sunset Wilds cover missing from _080E75C8'
 jp_cover_addr=symbols['ring_sunsetJapaneseCover']-0x08000000
 assert rom[jp_cover_addr:jp_cover_addr+len(jp_cover)]==jp_cover,'Japanese Sunset Wilds cover differs from ring_sunsetJapaneseCover'
 assert jp_course in rom[data:],'Japanese Sunset Wilds course sprite record missing from courseData_bin'
else:
 assert rom[record:record+size]==course,'Selected Sunset Wilds course sprite record was not linked'
 assert rom[cover_address:cover_address+len(cover)]==cover
 assert word(symbols['_080E75C8']-0x08000000)==cover_address+0x08000000
assert (course!=course_record(clean))==is_jp,'Artwork option did not select the requested record'
# Decode only the preview's standard BIOS LZ77 stream.
at=4;tiles=bytearray();length=int.from_bytes(cover[1:4],'little')
while len(tiles)<length:
 flags=cover[at];at+=1
 for bit in range(7,-1,-1):
  if flags&(1<<bit):
   count=(cover[at]>>4)+3;distance=((cover[at]&15)<<8|cover[at+1])+1;at+=2
   for _ in range(count):tiles.append(tiles[-distance])
  else:tiles.append(cover[at]);at+=1
  if len(tiles)>=length:break
from saveopts import build_options_save
sav_path = a.results / f'sunset-{a.sunset_art}.sav'
build_options_save(a.runner, a.bios, a.rom, sav_path, jp_sunset=is_jp)
for count in a.players:
 events=[]
 for line in (Path(__file__).parent/'inputs/ring-vs.csv').read_text().splitlines():
  f,i,k=line.split(',');f=int(f)
  if int(i)==0 and f<2230:events.extend((f,j,int(k,16)) for j in range(count if f<1500 or f in (2000,2015) else 1))
 for f,k in ((3000,128),(3040,128),(3400,1),(3900,128),(3940,128),(3980,128)):
  events.extend(((f,0,k),(f+15,0,0)))
 inputs=a.results/f'preview-{count}.csv';inputs.write_text(''.join(f'{f},{i},{k:x}\n'for f,i,k in sorted(events)))
 proc=subprocess.run([str(a.runner),'--ring','--ring-quantum','2048','--rom',str(a.rom),'--bios',str(a.bios),'--players',str(count),'--frames','4300','--input',str(inputs),'--save-file',str(sav_path),'--save-p2',str(sav_path),'--dump','0x06004000','--dump-words',str(length//4),'--screens',str(a.results/f'preview-{count}')],capture_output=True,text=True,timeout=300)
 (a.results/f'preview-{count}.json').write_text(proc.stdout);(a.results/f'preview-{count}.stderr').write_text(proc.stderr)
 assert proc.returncode==0 and not proc.stderr,proc.stderr
 result=json.loads(proc.stdout);assert result['bios']=='real' and not result['collisions']
 for node in result['nodes']:
  actual=struct.pack('<'+'I'*len(node['dump']),*node['dump'])
  assert actual==tiles,('Native Sunset Wilds preview differs from selected artwork',count,node['slot'])
 print(f'PASS {a.sunset_art} Sunset Wilds sprites/relative record and native preview tiles on {count} consoles',flush=True)
