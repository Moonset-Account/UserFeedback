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

def runs_and_gaps(rng,n):
    p=Pack();off=0
    for j in range(n*4):
        sz=rng.randrange(1,900);value=0 if j%11==0 else rng.randrange(256)
        if j%5==4:
            p.add(b'G'+sz.to_bytes(2,'little'),['gap',off,sz])
        else:p.add(b'R'+sz.to_bytes(2,'little')+bytes([value]),['run',off,sz,value])
        off+=sz
        if j%17==16:p.add(b'Z',['end',off]);off=0
    p.add(b'Z',['end',off])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = runs_and_gaps(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
