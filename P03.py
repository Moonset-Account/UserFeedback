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

def folded_text(rng,n):
    p=Pack();pending=[]
    def lines_to_value(rows, mode):
        result=''
        for i,s in enumerate(rows):
            if i: result+=' ' if mode=='>' and rows[i-1] and s else '\n'
            result+=s
        return result
    for i in range(n):
        mode=rng.choice('|>'); name='t'+str(i)
        p.add(name+': '+mode+'\n',*pending)
        rows=[rng.choice(['alpha','标注',' x','']) for _ in range(4+rng.randrange(5))]
        for s in rows:p.add('  '+s+'\n')
        pending=[['note',name,lines_to_value(rows,mode)]]
    p.add('.\n',*pending)

    return p

if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("records", type=int, nargs="?", default=4)
    cli.add_argument("seed", type=int, nargs="?", default=17)
    args = cli.parse_args()
    example = folded_text(random.Random(args.seed), args.records)
    print(json.dumps({"wire_base64": base64.b64encode(example.data).decode("ascii"),
                      "events": example.events},
                     ensure_ascii=False))
