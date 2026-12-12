import argparse
import base64
import json
import random
import re

class Pack:
    def __init__(self):
        self.data=bytearray(); self.events=[]
    def add(self, data, *events):
        if isinstance(data,str):data=data.encode()
        self.data.extend(data)
        self.events.extend([len(self.data),e] for e in events)
    def many(self, text, events):
        self.add(text,*events)

def vint(x):
    b=bytearray()
    while x>=128:b.append((x&127)|128);x>>=7
    b.append(x);return bytes(b)

def clock_epochs(rng,n):
    p=Pack()
    for i in range(n):
        day=100+i;off=rng.choice([-420,0,345])
        p.add(f'ZONE {day} {off}\n')
        t=1436
        for z in (t,t+3,0,8,22):
            if z==0:day+=1
            p.add(f'AT {z} token-{i}\n',['utc-minute',day*1440+z-off,f'token-{i}'])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = clock_epochs(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
