from pathlib import Path
import pandas as pd

INDEX_FOLDER = "/home/ubuntu/TradingBot/Sensex Bot/data/2026-06-01/index"
OUTPUT_FOLDER = Path(INDEX_FOLDER).parent / "processed_data"

files = sorted(Path(INDEX_FOLDER).glob("*.parquet"))

print(f"Found {len(files)} parquet files")

dfs = []

for file in files:
    print(f"Loading {file.name}")
    dfs.append(pd.read_parquet(file))

index_df = pd.concat(dfs,ignore_index=True)

print("\nShape:")
print(index_df.shape)

print("\nColumns:")
print(index_df.columns.tolist())

print("\nDtypes:")
print(index_df.dtypes)

index_df["timestamp"] = pd.to_datetime(index_df["timestamp"], utc=True)

index_df["timestamp"] = (index_df["timestamp"] .dt.tz_convert("Asia/Kolkata"))

index_df = index_df.sort_values("timestamp").reset_index(drop=True)

index_df = (
    index_df
    .dropna(subset=["timestamp"])
    .drop_duplicates(subset=["timestamp"], keep="last")
    .sort_values("timestamp")
    .reset_index(drop=True)
)

print(index_df.head())

print("\nStart:")
print(index_df["timestamp"].min())

print("\nEnd:")
print(index_df["timestamp"].max())

full_range = pd.date_range(
    start=index_df["timestamp"].min(),
    end=index_df["timestamp"].max(),
    freq="1s"
)

actual = set(index_df["timestamp"])

missing = full_range.difference(actual)

print("\nValidation Report")
print("=" * 50)

print(f"Actual rows      : {len(index_df)}")
print(f"Expected seconds : {len(full_range)}")
print(f"Missing seconds  : {len(missing)}")

if len(missing) > 0:

    print("\nFirst 20 missing timestamps:")

    print(
        pd.Series(missing)
        .head(20)
        .to_string(index=False)
    )

else:

    print("\nNo missing timestamps found.")

duplicates = index_df[index_df["timestamp"].duplicated(keep=False)]

print(f"\nDuplicate timestamp rows: {len(duplicates)}")

diffs = index_df["timestamp"].diff()

print("\nTime Difference Distribution")
print("=" * 50)

print(diffs.value_counts().sort_index())

bad_gaps = index_df[index_df["timestamp"].diff() != pd.Timedelta(seconds=1)]

print("\nRows with abnormal gaps:")
print(len(bad_gaps))

bad_gaps = bad_gaps.iloc[1:]

print(f"Bad gaps:\n{bad_gaps.head()}")

index_df["last_exchange_timestamp"] = pd.to_datetime(index_df["last_exchange_timestamp"])
index_df["exchange_delay_ms"] = (index_df["last_exchange_timestamp"] - index_df["timestamp"].dt.tz_localize(None)).dt.total_seconds() * 1000

print(f"Exchange Delay Statistics:\n{index_df['exchange_delay_ms'].describe()}")
print(f"Exchange Delay Head:\n{index_df['exchange_delay_ms'].head(10)}")
print(f"Minimum Exchange Delay:\n{index_df.loc[index_df['exchange_delay_ms'].idxmin(), ['timestamp','last_exchange_timestamp','exchange_delay_ms']]}")
print(f"Maximum Exchange Delay:\n{index_df.loc[index_df['exchange_delay_ms'].idxmax(), ['timestamp','last_exchange_timestamp','exchange_delay_ms']]}")

processed_df = index_df.copy()

processed_df["return_pct"] = (
    processed_df["index_ltp"]
    .pct_change()
    * 100
)

print("\nReturn Statistics")
print("=" * 50)

print(processed_df["return_pct"].describe())

largest_moves = (processed_df[["timestamp", "index_ltp", "return_pct"]]
    
    .sort_values(
        "return_pct",
        key=abs,
        ascending=False
    )
)

print("\nTop 20 Largest 1s Moves")

print(largest_moves.head(20))


OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)

clean_path = OUTPUT_FOLDER / "index.parquet"

index_df.to_parquet(clean_path, index=False)

print("\nSaved outputs:")
print(f"Clean data     : {clean_path}")

