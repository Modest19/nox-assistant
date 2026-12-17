"""The UI moves ONE pre-rendered image and a few thin lines; no 3D redraw on the Tk thread."""
from pathlib import Path
import math,threading
from PIL import Image,ImageTk

BASE=Path(__file__).resolve().parent
FRAMES=120;FPS=60;CELL=384;COLS=12;ROWS=10

def frame_index(seconds):return int(max(0,seconds)*FPS)%FRAMES

class DigitalOrb:
    def __init__(self,canvas):
        self.canvas=canvas;self.photos={};self.size=0;self.last_frame=None;self.last_static=None
        self.atlas=None;self.atlas_loading=False;self.atlas_error=None
        self.atlas_path=BASE/'assets'/'orb-atlas.png'
        self.request_atlas()
        self.bitmap=canvas.create_image(0,0,anchor='center')
        self.rings=[canvas.create_oval(0,0,0,0,outline=c,width=1) for c in ('#252620','#2a2a27','#1f2225')]
        self.arc=canvas.create_arc(0,0,0,0,start=0,extent=47,outline='#c49a52',style='arc',width=2)
        self.arc2=canvas.create_arc(0,0,0,0,start=180,extent=25,outline='#c49a52',style='arc',width=2)
        self.wave=canvas.create_line(0,0,0,0,fill='#d8b878',width=1,smooth=True)
    def prepare(self,size):
        if self.size==size:return
        self.photos.clear();self.size=size
        self.last_frame=None;self.last_static=None
    def request_atlas(self):
        if self.atlas is not None or self.atlas_loading or self.atlas_error:return
        self.atlas_loading=True
        def decode():
            try:
                with Image.open(self.atlas_path) as source:
                    if source.size!=(CELL*COLS,CELL*ROWS):raise ValueError('Wrong orb atlas size')
                    self.atlas=source.convert('RGB')
            except Exception as exc:self.atlas_error=str(exc)
            finally:self.atlas_loading=False
        threading.Thread(target=decode,daemon=True,name='orb-decode').start()
    def photo_for(self,i):
        if i not in self.photos:
            if self.atlas is None:
                self.request_atlas();return None
            x=(i%COLS)*CELL;y=(i//COLS)*CELL
            f=self.atlas.crop((x,y,x+CELL,y+CELL))
            if self.size!=CELL:f=f.resize((self.size,self.size),Image.Resampling.LANCZOS)
            self.photos[i]=ImageTk.PhotoImage(f)
            if len(self.photos)==FRAMES:self.atlas.close();self.atlas=None
        return self.photos[i]
    def draw(self,state='idle',now=0.,level=0.,animate=True):
        c=self.canvas;w,h=c.winfo_width(),c.winfo_height()
        if min(w,h)<90:return
        # Quantize resize dimensions so dragging doesn't regenerate all frames every pixel.
        target=min(CELL,max(96,(min(w,h)//32)*32-16))
        self.prepare(target)
        if not animate:
            static=(state,w,h)
            if self.last_static==static and self.last_frame is not None:return
            self.last_static=static;now=0.;level=0.
        else:self.last_static=None
        idx=frame_index(now)
        if idx!=self.last_frame:
            photo=self.photo_for(idx)
            if photo is not None:c.itemconfigure(self.bitmap,image=photo);self.last_frame=idx
        cx,cy=w/2,h/2;r=target*.465
        c.coords(self.bitmap,cx,cy)
        for item,ratio in zip(self.rings,(1.02,.985,.91)):
            a=r*ratio;c.coords(item,cx-a,cy-a,cx+a,cy+a)
        accent={'idle':'#77623a','ready':'#d6a957','armed':'#ffe094','speaking':'#eec272','loading':'#a48a61'}.get(state,'#d6a957')
        for item,shift,extent in ((self.arc,0,47),(self.arc2,155,25)):
            c.coords(item,cx-r,cy-r,cx+r,cy+r);c.itemconfigure(item,start=(now*32+shift)%360,extent=extent,outline=accent)
        amp=r*(.02+.11*max(0,min(1,level))) if state=='armed' else r*(.06+.04*math.sin(now*6)**2) if state=='speaking' else r*.014
        coords=[]
        for i in range(36):
            u=i/35;env=math.sin(math.pi*u)**1.4
            v=(math.sin(u*math.tau*3+now*4)+.3*math.sin(u*math.tau*7-now*3))*amp*env
            coords.extend((cx+(u-.5)*r*1.25,cy+v))
        c.coords(self.wave,*coords);c.itemconfigure(self.wave,fill=accent,width=2 if state in ('armed','speaking') else 1)
