import cv2, numpy as np
r=cv2.imread('ref720.png').astype(np.float32)
H,W=r.shape[:2]
rng=np.random.default_rng(3)
noise=cv2.GaussianBlur(rng.normal(0,1,(H,W)).astype(np.float32),(0,0),1.0)
def hfill(F,m,iters=3000,amp=3.0):
    hm=m>0
    ring=(cv2.dilate(m,np.ones((3,3),np.uint8))>0)&~hm
    F[hm]=F[ring].mean(0)
    # multigrid-ish: start blurred
    for _ in range(iters):
        A=cv2.blur(F,(3,3)); F[hm]=A[hm]
    F[hm]+=noise[hm][:,None]*amp
    return F
def rect(m,x0,y0,x1,y1): cv2.rectangle(m,(x0,y0),(x1,y1),255,-1)
out=r.copy()
# 1 resource numbers
for b in ([458,55,499,92],[558,55,596,92],[654,55,689,92]):
    m=np.zeros((H,W),np.uint8); rect(m,*b); out=hfill(out,m,1500)
offs=[0,158,317,475]
for o in offs:
    cx=123+o
    m=np.zeros((H,W),np.uint8); rect(m,cx-28,604,cx+28,629); out=hfill(out,m,1500)   # LV.x
    col=np.median(r[692:704,154:176],axis=1)                                          # empty-track column profile
    out[692:704,71+o:182+o]=col[:,None,:]+noise[692:704,71+o:182+o][:,:,None]*2; out[691,71+o:182+o]=out[690,71+o:182+o]
    m=np.zeros((H,W),np.uint8); rect(m,62+o,757,179+o,813); out=hfill(out,m,2500)  # cost row
# sparkle
m=np.zeros((H,W),np.uint8); cv2.circle(m,(608,1170),24,255,-1); out=hfill(out,m,1500)
np.save('bg.npy',out)
cv2.imwrite('bg_pre_medal.png',np.clip(out,0,255).astype(np.uint8))
# medallions out (sprites are drawn per state in Godot)
for cx,rad in ((151,72),(360,62),(569,62)):
    m=np.zeros((H,W),np.uint8); cv2.circle(m,(cx,1031),rad,255,-1)
    if cx==151: m[1021:1043,207:]=0; m[:972,120:182]=0   # keep the chain to blood scent and the top chain
    ring=(cv2.dilate(m,np.ones((15,15),np.uint8))>0)&(m==0)
    px=out[ring]; lum=px.mean(1); par=np.median(px[lum>np.percentile(lum,40)],0)
    out=hfill(out,m,2500,2.5)
    hm=m>0; out[hm]=out[hm]*0.35+par*0.65+noise[hm][:,None]*2.5
cv2.imwrite('bg_hamlet.png',np.clip(out,0,255).astype(np.uint8))
