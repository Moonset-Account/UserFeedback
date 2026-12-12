"""Event-time bucket corrections. A and B are multisets; indices below are immutable observation IDs."""
import sys
import numpy as np
def fixture(seed):
 rng=np.random.default_rng(seed)
 a=rng.integers(0,71300,4300);b=rng.integers(0,71300,4293)
 a[:240]=b[:240]=900
 edits=[(j%2,int(rng.integers(0,300)),int(rng.choice([900,899,901,1500]))) for j in range(96)]
 return a,b,np.array([-80,-31,-1,0,1,7,23,300,1200]),edits
def snapshot(a,b,edges):
 b=np.sort(b)
 return np.diff([np.searchsorted(b,a+v,side='left').sum() for v in edges])
def reference(seed):
 a,b,edges,edits=fixture(seed);out=[snapshot(a,b,edges)]
 for which,i,v in edits:
  (b if which else a)[i]=v
  out.append(snapshot(a,b,edges))
 return np.array(out)
if __name__=='__main__':print(reference(int(sys.argv[1]) if len(sys.argv)>1 else 17))
