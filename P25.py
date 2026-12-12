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

def credit_lanes(rng,n):
    p=Pack()
    for i in range(n):
        a,b,c=(rng.randrange(-99,100) for _ in range(3))
        p.add(f'D 0 {a}\n');p.add(f'C 1 2\n');p.add(f'D 1 {b}\n',['token',1,b])
        p.add(f'D 0 {c}\n');p.add('C 0 2\n',['token',0,a],['token',0,c])
        late=rng.randrange(-99,100);p.add(f'D 1 {late}\n',['token',1,late])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = credit_lanes(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
