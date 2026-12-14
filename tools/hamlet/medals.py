import cv2, numpy as np
r=cv2.imread('ref720.png')
lab=cv2.cvtColor(r,cv2.COLOR_BGR2LAB).astype(np.float32)
CY=1031
sprites={}
for cx,n,rad in ((151,'iron_fangs',60),(360,'blood_scent',60),(569,'alpha_howl',60)):
    x0,y0=cx-64,CY-64
    c=r[y0:y0+128,x0:x0+128].copy(); L=lab[y0:y0+128,x0:x0+128]
    par=np.median(np.concatenate([L[:6,:6].reshape(-1,3),L[-6:,:6].reshape(-1,3),L[:6,-6:].reshape(-1,3),L[-6:,-6:].reshape(-1,3)]),0)
    d=np.linalg.norm(L-par,axis=2)
    dark=(L[...,0] < par[0]-35).astype(np.uint8)
    fg=np.zeros(d.shape,np.uint8); cv2.circle(fg,(64,64),54,1,-1)
    ann=np.zeros_like(fg); cv2.circle(ann,(64,64),59,1,-1); ann&=(1-fg)
    fg|=(ann&dark)
    fg=cv2.morphologyEx(fg,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    n_,lbl,st,_=cv2.connectedComponentsWithStats(fg,8); k=1+np.argmax(st[1:,4]); fg=(lbl==k).astype(np.uint8)
    # fill holes
    ff=fg.copy()*255; h,w=ff.shape; m=np.zeros((h+2,w+2),np.uint8); inv=ff.copy(); cv2.floodFill(inv,m,(0,0),255); fg=((ff|(255-inv))>0).astype(np.uint8)
    a=cv2.GaussianBlur(fg.astype(np.float32),(3,3),0.8)
    sprites[n]=(c.astype(np.float32),a)
# brightness normalisation to blood_scent (the "available" look)
ref_c,ref_a=sprites['blood_scent']; refm=(ref_c*ref_a[...,None]).sum((0,1))/ref_a.sum()
out={}
for n,(c,a) in sprites.items():
    m=(c*a[...,None]).sum((0,1))/a.sum()
    c2=np.clip(c*(refm/m),0,255)
    out[n]=[c2,a]
# padlock out of alpha_howl: rect in sprite coords
c,a=out['alpha_howl']; px0,py0=557-(569-64),1059-(CY-64); px1,py1=583-(569-64),1092-(CY-64)
orig=r[CY-64:CY+64,569-64:569+64].astype(np.float32)
reg=orig[py0:py1,px0:px1]; hsv=cv2.cvtColor(reg.astype(np.uint8),cv2.COLOR_BGR2HSV)
lock=((hsv[...,1]<60)&(hsv[...,2]>35)).astype(np.uint8)
lock=cv2.morphologyEx(lock,cv2.MORPH_OPEN,np.ones((2,2),np.uint8))
n_,lbl,st,_=cv2.connectedComponentsWithStats(lock,8); k=1+np.argmax(st[1:,4]); lock=(lbl==k).astype(np.uint8)
lock=cv2.morphologyEx(lock,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
ff=lock*255; mm_=np.zeros((ff.shape[0]+2,ff.shape[1]+2),np.uint8); inv=ff.copy(); cv2.floodFill(inv,mm_,(0,0),255); lock=((ff|(255-inv))>0).astype(np.uint8)
lock=cv2.dilate(lock,np.ones((2,2),np.uint8))
la=cv2.GaussianBlur(lock.astype(np.float32),(3,3),0.7)
cv2.imwrite('padlock.png',np.dstack([reg.astype(np.uint8),(la*255).astype(np.uint8)]))
# remove padlock from medallion: inpaint
mm=np.zeros(c.shape[:2],np.uint8); mm[py0:py1,px0:px1]=cv2.dilate(lock,np.ones((3,3),np.uint8))*255
c8=np.clip(c,0,255).astype(np.uint8).copy()
bs=out['blood_scent'][0]; c8[py0-2:py1+2,px0-2:px1+2]=np.clip(bs[py0-2:py1+2,px0-2:px1+2]*0.97,0,255).astype(np.uint8)
out['alpha_howl'][1][py0-2:py1+2,px0-2:px1+2]=out['blood_scent'][1][py0-2:py1+2,px0-2:px1+2]
# padlock region also covers the bottom spike; alpha there stays (spike under padlock)
out['alpha_howl'][0]=c8.astype(np.float32)
for n,(c,a) in out.items():
    cv2.imwrite('medal_%s.png'%n,np.dstack([np.clip(c,0,255).astype(np.uint8),(a*255).astype(np.uint8)]))
# glow halo
g=np.zeros((180,180),np.float32); yy,xx=np.mgrid[0:180,0:180]; d=np.sqrt((xx-90)**2+(yy-90)**2)
al=np.clip(1-(d-50)/38,0,1)**1.6; al[d<50]=1
halo=np.dstack([np.full_like(g,70),np.full_like(g,170),np.full_like(g,255),al*235]).astype(np.uint8)
cv2.imwrite('medal_glow.png',halo)
# preview
pv=np.full((140,128*4+40,3),(170,195,215),np.uint8)
for i,n in enumerate(['iron_fangs','blood_scent','alpha_howl']):
    s=cv2.imread('medal_%s.png'%n,cv2.IMREAD_UNCHANGED).astype(np.float32); a=s[...,3:]/255.
    pv[6:134,10+i*130:138+i*130]=(s[...,:3]*a+pv[6:134,10+i*130:138+i*130]*(1-a)).astype(np.uint8)
p=cv2.imread('padlock.png',cv2.IMREAD_UNCHANGED).astype(np.float32); a=p[...,3:]/255.
pv[40:40+p.shape[0],420:420+p.shape[1]]=(p[...,:3]*a+pv[40:40+p.shape[0],420:420+p.shape[1]]*(1-a)).astype(np.uint8)
cv2.imwrite('medal_prev.png',cv2.resize(pv,None,fx=2,fy=2))
