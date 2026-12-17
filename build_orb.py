"""Generate the bundled orbit animation atlas (build-time only)."""
from PIL import Image,ImageDraw
from pathlib import Path
import math,random
N=120;SIZE=384;BG=(16,18,22);TAU=math.tau
ROOT=Path(__file__).resolve().parent
rng=random.Random(44)
# Six identical point sectors: rotating through 60 degrees loops seamlessly.
seeds=[(rng.uniform(-1,1),rng.uniform(0,TAU/6),rng.uniform(.4,1)) for _ in range(52)]
points=[]
for j in range(6):
 for y,a,brightness in seeds:
  r=math.sqrt(max(0,1-y*y));a+=j*TAU/6;points.append((r*math.cos(a),y,r*math.sin(a),brightness))
rings=[]
for i in range(1,12):
 lat=-math.pi/2+math.pi*i/12
 rings.append([(math.cos(lat)*math.cos(TAU*k/60), math.sin(lat),math.cos(lat)*math.sin(TAU*k/60)) for k in range(61)])
for j in range(18):
 a=TAU*j/18;rings.append([(math.cos(t)*math.cos(a),math.sin(t),math.cos(t)*math.sin(a)) for t in [-math.pi/2+math.pi*k/40 for k in range(41)]])
def frame(i):
 # Render with some supersampling to make thin lines clean.
 up=2;sz=SIZE*up;cx=cy=sz/2;R=SIZE*.368*up
 im=Image.new('RGB',(sz,sz),BG);d=ImageDraw.Draw(im)
 yaw=TAU/6*i/N+.25;tilt=.30;cyaw,syaw=math.cos(yaw),math.sin(yaw);ct,st=math.cos(tilt),math.sin(tilt)
 def p(v):
  x,y,z=v;x,z=x*cyaw+z*syaw,-x*syaw+z*cyaw;y,z=y*ct-z*st,y*st+z*ct
  return cx+x*R,cy+y*R,z
 for curve in rings:
  projected=[p(v) for v in curve]
  for a,b in zip(projected,projected[1:]):
   z=(a[2]+b[2])/2;f=max(0,z);c=(round(43+86*f),round(36+63*f),round(24+27*f))
   d.line((a[0],a[1],b[0],b[1]),fill=c,width=up)
 projected=[]
 for x,y,z,w in points:
  px,py,pz=p((x,y,z))
  if pz>=-.075:projected.append((pz,px,py,w))
 for z,x,y,w in sorted(projected):
  f=(.45+.55*max(0,z))*w; rr=(.6+1.15*f)*up
  col=tuple(round(a+(b-a)*f) for a,b in zip((112,78,40),(255,220,140)))
  if f>.7:d.ellipse((x-rr-2,y-rr-2,x+rr+2,y+rr+2),outline=(125,92,42),width=1)
  d.ellipse((x-rr,y-rr,x+rr,y+rr),fill=col)
 return im.resize((SIZE,SIZE),Image.Resampling.LANCZOS)
if __name__=='__main__':
 atlas=Image.new('RGB',(SIZE*12,SIZE*10),BG)
 for i in range(N):atlas.paste(frame(i),((i%12)*SIZE,(i//12)*SIZE))
 (ROOT/'assets').mkdir(exist_ok=True);atlas.save(ROOT/'assets'/'orb-atlas.png',optimize=True)
 print('Atlas:',(ROOT/'assets'/'orb-atlas.png').stat().st_size,'bytes')
