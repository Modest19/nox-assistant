"""Local enrolment-based keyword detector. Stores only spectral templates, not recordings."""
from __future__ import annotations
import math
from collections import deque
import numpy as np

class Segmenter:
    def __init__(self,rate):
        self.rate=rate;self.noise=.002;self.buffer=[];self.pre=None;self.silence=0.;self.duration=0.;self.overflow=False
    def reset(self):self.buffer=[];self.pre=None;self.silence=0.;self.duration=0.;self.overflow=False
    def feed(self,samples,rms):
        sec=len(samples)/self.rate;threshold=max(.009,min(.055,self.noise*3.6));active=rms>=threshold
        if not self.buffer and not self.overflow:
            if not active:
                self.noise=.95*self.noise+.05*min(rms,.018);self.pre=samples.copy();return None
            self.buffer=[self.pre] if self.pre is not None else [];self.pre=None
        if not self.overflow:self.buffer.append(samples.copy())
        self.duration+=sec
        if self.duration>2.0:self.overflow=True;self.buffer=[]
        self.silence=0. if active else self.silence+sec
        if self.silence<.28:return None
        result=np.concatenate(self.buffer) if self.buffer and not self.overflow else None
        self.reset()
        return result

def mel_filters():
    nfft=512;freq=np.linspace(0,8000,nfft//2+1)
    mel=lambda x:2595*np.log10(1+x/700)
    hz=lambda x:700*(10**(x/2595)-1)
    edges=hz(np.linspace(mel(90),mel(7400),26));bands=[]
    for a,b,c in zip(edges,edges[1:],edges[2:]):bands.append(np.maximum(0,np.minimum((freq-a)/(b-a),(c-freq)/(c-b))))
    return np.asarray(bands,dtype=np.float32)
FILTERS=mel_filters()
WINDOW=np.hanning(400).astype(np.float32)

def features(samples,rate):
    x=np.asarray(samples,dtype=np.float32)/32768
    if not len(x) or np.max(np.abs(x))<.012:return None
    if rate!=16000:
        x=np.interp(np.linspace(0,len(x)-1,max(1,round(len(x)*16000/rate))),np.arange(len(x)),x).astype(np.float32)
    if len(x)<400:return None
    starts=np.arange(0,len(x)-399,160)
    frames=np.lib.stride_tricks.sliding_window_view(x,400)[starts]
    energy=np.sqrt(np.mean(frames**2,axis=1));indices=np.where(energy>max(.004,np.max(energy)*.10))[0]
    if len(indices)<12:return None
    lo=max(0,int(indices[0])-2);hi=min(len(frames),int(indices[-1])+3);frames=frames[lo:hi]
    seconds=(hi-lo)*.01
    if not .13<=seconds<=1.5:return None
    # Remove energy and emphasis differences; retain spectral envelope of the spoken word.
    emph=np.concatenate((frames[:,:1],frames[:,1:]-.96*frames[:,:-1]),axis=1)*WINDOW
    spectra=np.abs(np.fft.rfft(emph,n=512,axis=1))**2
    spec=np.log(np.maximum(spectra@FILTERS.T,1e-8));spec-=spec.mean(axis=1,keepdims=True)
    spec/=np.maximum(np.linalg.norm(spec,axis=1,keepdims=True),1e-6)
    # Normalize duration to 28 time slices, then allow additional local warping in matching.
    old=np.linspace(0,1,len(spec));new=np.linspace(0,1,28)
    out=np.stack([np.interp(new,old,spec[:,j]) for j in range(spec.shape[1])],axis=1)
    out/=np.maximum(np.linalg.norm(out,axis=1,keepdims=True),1e-6)
    return {'duration':float(seconds),'vectors':out.astype(np.float32).tolist()}

def distance(left,right):
    duration_ratio=left['duration']/max(.001,right['duration'])
    if not .55<=duration_ratio<=1.82:return 2.0
    a=np.asarray(left['vectors'],dtype=np.float32);b=np.asarray(right['vectors'],dtype=np.float32)
    if a.shape!=(28,24) or b.shape!=(28,24):return 2.0
    metric=np.clip(1.-a@b.T,0,2);cost=np.full((29,29),np.inf);steps=np.zeros((29,29),dtype=np.int16);cost[0,0]=0
    for i in range(1,29):
        for j in range(max(1,i-5),min(28,i+5)+1):
            v,k=min((cost[i-1,j-1],0),(cost[i-1,j],1),(cost[i,j-1],2))
            if k==0:n=steps[i-1,j-1]
            elif k==1:n=steps[i-1,j]
            else:n=steps[i,j-1]
            cost[i,j]=v+metric[i-1,j-1];steps[i,j]=n+1
    return float(cost[28,28]/max(1,steps[28,28]))+.025*abs(math.log(duration_ratio))

def calibrate(samples):
    if len(samples)!=3:return None
    pairs=[distance(samples[i],samples[j]) for i in range(3) for j in range(i+1,3)]
    if max(pairs)>.44:return None
    return {'templates':samples,'threshold':float(max(.10,min(.36,np.median(pairs)+.09)))}

def matches(profile,feature):
    if not isinstance(profile,dict) or feature is None:return False
    try:
        ds=sorted(distance(t,feature) for t in profile['templates']);threshold=float(profile['threshold'])
        return len(ds)>=3 and (ds[0]+ds[1])/2<=threshold and ds[0]<=threshold
    except (ValueError,TypeError,KeyError,IndexError):return False
