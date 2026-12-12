import json,os,tempfile
from pathlib import Path
import torch,torch.distributed as dist,torch.multiprocessing as mp
def evaluate(seed,rank):
 g=torch.Generator().manual_seed(seed+rank*43); n=13000
 t=torch.randint(0,64,(n,),generator=g);ids=2*torch.arange(n)+rank
 family=torch.randint(0,5,(n,),generator=g);v=torch.randint(-200,200,(n,),generator=g)
 live=torch.rand(n,generator=g)>.76
 if seed==103 and rank:live[:]=False
 results=[];last=-1;last_family=-1;words=0
 for step in range(24):
  cut=(seed+step*17)%64
  if step and step%3:live[ids==last]=False
  mask=live&(t<=cut)&(family!=last_family)
  rows=torch.stack([t,ids,family,v,mask.long()],1)
  local=rows
  peers=[torch.empty_like(local) for _ in range(2)];dist.all_gather(peers,local);words+=local.numel()
  full=torch.stack(peers).reshape(-1,5); candidates=full[full[:,4]!=0]
  best=candidates[(candidates[:,0]*(4*n)-candidates[:,1]).argmax()] if len(candidates) else torch.tensor([-1,-1,-1,0,0])
  last=int(best[1]);last_family=int(best[2]);results.append(best.tolist())
 return results,words
def worker(rank,addr,seeds):
 torch.set_num_threads(1)
 dist.init_process_group('gloo',init_method='file://'+addr,world_size=2,rank=rank)
 for seed in seeds:
  values,words=evaluate(seed,rank)
  if rank==0: print(json.dumps(dict(seed=seed, rounds=values, reference_words=2*words)))
 dist.destroy_process_group()
if __name__=='__main__':
 import sys
 with tempfile.TemporaryDirectory() as t:
  mp.spawn(worker,args=(str(Path(t)/'rdv'),[int(sys.argv[1]) if len(sys.argv)>1 else 17]),nprocs=2)
