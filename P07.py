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

def packed_fields(rng,n):
    p=Pack()
    for i in range(n):
        a,b,c=(rng.randrange(1,90001) for _ in range(3))
        p.add(b'\x08'+vint(a),['value',a])
        p.add(b'\x0a'+vint(len(vint(b)+vint(c))))
        p.add(vint(b),['value',b]);p.add(vint(c),['value',c])
        payload=bytes([8,10,18,255])*rng.randrange(1,60)
        p.add(b'\x12'+vint(len(payload))+payload)

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = packed_fields(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
