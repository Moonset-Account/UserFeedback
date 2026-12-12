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

def packed_bits(rng,n):
    p=Pack()
    for i in range(n):
        endian=i%2;size=rng.randrange(8,70);items=[]
        p.add(bytes([endian,size]))
        for _ in range(size):items.append(rng.randrange(32))
        digits=''
        for value in items:digits+=format(value,'05b') if not endian else format(value,'05b')[::-1]
        for j in range(0,len(digits),8):
            v=int(digits[j:j+8].ljust(8,'0'),2)
            out=[['label',items[k]] for k in range(size) if j<(k+1)*5<=j+8]
            p.add(bytes([v]),*out)

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = packed_bits(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
