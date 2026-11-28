import pandas as pd

df = pd.read_csv("block_traces_1.csv.zst", sep=None, engine="python", nrows=5)
print(df.columns.tolist())
print(df.head())