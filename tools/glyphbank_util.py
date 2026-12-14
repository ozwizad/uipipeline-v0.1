import re, glob, numpy as np, cv2
from PIL import Image, ImageFont, ImageDraw
def load_fnt(base):
    s=open(base+'.fnt').read(); A=np.array(Image.open(base+'.png').convert('RGBA'))
    g={}
    for m in re.finditer(r'char id=(\d+) x=(\d+) y=(\d+) width=(\d+) height=(\d+) xoffset=(-?\d+) yoffset=(-?\d+) xadvance=(\d+)',s):
        i,x,y,w,h,xo,yo,xa=map(int,m.groups())
        if w: g[chr(i)]=dict(img=A[y:y+h,x:x+w].copy(),xo=xo,yo=yo,xa=xa)
    base_=int(re.search(r'base=(\d+)',s).group(1)); return g,base_
def fillmask(rgba):
    a=rgba[:,:,3]/255.; l=rgba[:,:,:3].mean(2)/255.
    return ((a>0.5)&(l>0.55)).astype(np.uint8)
def norm(m,size=(24,32)):
    ys,xs=np.nonzero(m)
    if len(ys)==0: return np.zeros(size[::-1],np.float32)
    c=m[ys.min():ys.max()+1,xs.min():xs.max()+1].astype(np.float32)
    return cv2.resize(c,size,interpolation=cv2.INTER_AREA)
