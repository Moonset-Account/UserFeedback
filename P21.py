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

def skip_payload(rng,n):
    p=Pack()
    for i in range(n):
        k=900+rng.randrange(4500)
        raw=(b'K\x02xxM\x00\xff'*((k+6)//7))[:k]
        p.add(b'M'+len(raw).to_bytes(2,'little')+raw)
        name=str(i).encode()
        p.add(b'K'+len(name).to_bytes(2,'little')+name,['key',str(i)])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = skip_payload(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
