import pandas as pd
from collections import OrderedDict


def simulate(requests, size, policy):
    cache = OrderedDict()
    hits = 0
    for b in requests:
        if b in cache:
            hits += 1
            if policy == "LRU":
                cache.move_to_end(b)
        else:
            if len(cache) == size:
                cache.popitem(last=False)
            cache[b] = True
    return hits / len(requests)


def selftest():
    trace = ["A", "B", "C", "A", "D", "A", "B", "E", "A", "B"]
    fifo_hits = simulate(trace, 3, "FIFO") * len(trace)
    lru_hits = simulate(trace, 3, "LRU") * len(trace)
    print("FIFO hits:", round(fifo_hits), "(should be 3)")
    print("LRU hits:", round(lru_hits), "(should be 4)")


import math
import random


def experiment(requests):
    U = len(set(requests))
    wins = 0
    print("Requests:", len(requests), " Distinct blocks:", U)
    for p in [0.01, 0.02, 0.05, 0.10, 0.20]:
        size = math.ceil(p * U)
        fifo = simulate(requests, size, "FIFO")
        lru = simulate(requests, size, "LRU")
        gap = lru - fifo
        if gap >= 0.05:
            wins += 1
        print(f"{p:.0%}  size={size}  FIFO={fifo:.2%}  LRU={lru:.2%}  gap={gap*100:.2f} points")
    if wins >= 3:
        print("RESULT: LRU is better")
    else:
        print("RESULT: LRU is NOT better")


random.seed(1)
fake = random.choices(range(5000), weights=[1 / (i + 1) for i in range(5000)], k=200000)
experiment(fake)

def load_trace(path, limit=None):
    df = pd.read_csv(path, usecols=["op_time", "block_id", "op_name"], nrows=limit)
    df = df[df["op_name"].str.startswith("getChunkData")]
    df = df.dropna(subset=["block_id"])
    df = df.sort_values("op_time", kind="stable")
    return df["block_id"].tolist()


requests = load_trace("block_traces_1.csv.zst", limit=1000000)
experiment(requests)