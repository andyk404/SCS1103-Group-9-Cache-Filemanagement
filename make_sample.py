import pandas as pd

df = pd.read_csv("block_traces_1.csv.zst", nrows=1000000)
df.to_csv("meta_sample_used.csv.gz", index=False)
print("saved", len(df), "rows")