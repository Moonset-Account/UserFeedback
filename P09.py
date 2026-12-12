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

def numeric_entity(rng,n):
    p=Pack()
    dict0={'amp':'&','lt':'<','gt':'>'}
    options=[('&#65;','A'),('&#x9FA5;','龥'),('&amp;lt;','&lt;'),('&none;','&none;'),('字','字'),('Q','Q')]
    for _ in range(n):
        for j in range(5):
            raw,s=rng.choice(options)
            p.many(raw,[['text',c] for c in s])
        p.add('|',['end'])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = numeric_entity(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
