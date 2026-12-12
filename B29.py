"""Calibration episodes for a CPU prototype classifier. Run with an integer seed."""
import sys,time,torch
torch.set_num_threads(1)
def fixture(seed,n=96):
 g=torch.Generator().manual_seed(seed)
 x=torch.randint(-8,9,(n,80,9),generator=g,dtype=torch.long)
 labels=torch.randint(0,8,(n,80),generator=g);labels[:,1:][labels[:,1:]==7]=0;labels[:,0]=7
 live=torch.rand((n,80),generator=g)>.19;live[:,0]=True
 x[:,1:5]=0
 return x,labels,live
def reference(x,labels,live):
 out=torch.full(labels.shape,-1,dtype=torch.long)
 for i in range(len(x)):
  for j in range(x.shape[1]):
   if not live[i,j]:continue
   active=live[i].clone();active[j]=False
   choices=[]
   for c in range(8):
    samples=x[i,(labels[i]==c)&active]
    if len(samples):
     score=(samples.sum(0)-len(samples)*x[i,j]).square().sum().item()
     from fractions import Fraction
     choices.append((Fraction(score,len(samples)**2),c))
   if choices:out[i,j]=min(choices)[1]
 return out
if __name__=='__main__':
 seed=int(sys.argv[1]) if len(sys.argv)>1 else 17
 x,y,m=fixture(seed);r=reference(x,y,m);print(r.shape,r.flatten()[:20].tolist())
