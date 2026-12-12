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

def text_clusters(rng,n):
    p=Pack();clusters=['a\u0301','b','e\u0308\u0301','👩\u200d🏫','x','字']
    for _ in range(n):
        words=[rng.choice(clusters) for i in range(7)]
        last=None
        for x in words:
            p.add(x[0],*([['cluster',last]] if last is not None else []))
            p.add(x[1:]);last=x
        p.add('|',['cluster',last],['end'])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = text_clusters(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
