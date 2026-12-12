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

def subtitle_rows(rng,n):
    p=Pack()
    for i in range(n):
        p.add('NOTE draft\n00:01 --> 00:03\nlabel\n\n')
        p.add('cue-'+str(i)+'\n')
        timing=f'{i}:01 --> {i}:03';p.add(timing+'\n')
        body=[rng.choice(['one','text --> word','标注']) for _ in range(3)]
        for x in body:p.add(x+'\n')
        p.add('\n',['cue','cue-'+str(i),timing,body])

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = subtitle_rows(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
