# =============================================================================
# BUILD CANONICAL DATASET
# =============================================================================
#
# Creates a 1-second canonical research dataset:
#   processed/canonical/canonical_{TARGET_DATE}.parquet
#
# Structure:
#   22,501 timestamps (09:15:00 – 15:30:00 IST) × 6 active contracts per second
#   Total maximum rows: 135,006
#
# Active contracts at each second are derived from the index atm_snapshot:
#   atm - 100  CE / PE   (distance_steps = -1)
#   atm        CE / PE   (distance_steps =  0)
#   atm + 100  CE / PE   (distance_steps = +1)
#
# For seconds where atm_snapshot is NULL (before first index tick):
#   Six rows are still emitted for that timestamp.
#   All contract identity and observation columns remain NULL.
#
# Joining:
#   Index data  : exact timestamp match only
#   Options data: exact (timestamp, contract_symbol) match only
#   No forward fill / backward fill / interpolation / as-of join.
#   Missing observations remain NULL.
#
# =============================================================================

import sys
from datetime import datetime
from pathlib import Path

import polars as pl


# =============================================================================
# CONFIG
# =============================================================================

TARGET_DATE = "2026-06-04"

DATA_ROOT   = Path(__file__).parent / "data"
DAY_DIR     = DATA_ROOT / TARGET_DATE
OUTPUT_DIR  = Path(__file__).parent / "processed" / "canonical"

SESSION_START = (9, 15, 0)
SESSION_END   = (15, 30, 0)

# (strike offset from ATM, distance_steps value)
OFFSETS = [(-100, -1), (0, 0), (100, 1)]
OPT_TYPES = ["CE", "PE"]

OUTPUT_COLUMNS = [
    "timestamp",
    "atm_snapshot",
    "index_ltp",
    "contract_symbol",
    "strike",
    "option_type",
    "distance_steps",
    "expiry",
    "mid_open",
    "mid_high",
    "mid_low",
    "mid_close",
    "spread_avg",
    "best_bid",
    "best_ask",
    "best_bid_qty",
    "best_ask_qty",
    "ltp_close",
    "tick_count",
]


# =============================================================================
# HELPERS
# =============================================================================

def load_parts(folder):
    """Read all part_*.parquet files from a folder, sorted by timestamp."""

    files = sorted(folder.glob("part_*.parquet"))

    if not files:
        return None

    return pl.read_parquet(files).sort("timestamp")


def convert_to_ist(df):
    """Convert timestamp column from UTC epoch-ms or naive-UTC to IST (Asia/Kolkata)."""

    ts_dtype = df.get_column("timestamp").dtype

    if ts_dtype in (pl.Int64, pl.UInt64):
        df = df.with_columns(
            pl.from_epoch(pl.col("timestamp"), time_unit="ms")
            .alias("timestamp")
        )

    return df.with_columns(
        pl.col("timestamp")
        .dt.replace_time_zone("UTC")
        .dt.convert_time_zone("Asia/Kolkata")
        .dt.replace_time_zone(None)
        .dt.cast_time_unit("us")
        .alias("timestamp")
    )


def build_session_timeline(date_str):
    """Build a single-column DataFrame with one row per second for the full session."""

    y, m, d = int(date_str[:4]), int(date_str[5:7]), int(date_str[8:10])
    start   = datetime(y, m, d, *SESSION_START)
    end     = datetime(y, m, d, *SESSION_END)

    return pl.DataFrame(
        {"timestamp": pl.datetime_range(start, end, interval="1s", eager=True)}
    )


# =============================================================================
# GRID CONSTRUCTION
# =============================================================================

def expand_null_atm_seconds(null_ts_df):
    """
    For seconds where atm_snapshot is NULL:
    Emit 6 rows per timestamp with all contract identity and observation
    columns as NULL. index_ltp is preserved as-is from the index join.

    null_ts_df columns: timestamp, atm_snapshot (null), index_ltp (null or value)
    """

    # Cross join against a 6-slot placeholder to replicate each timestamp 6 times
    slots = pl.DataFrame({"_slot": list(range(6))})

    return (
        null_ts_df
        .join(slots, how="cross")
        .drop("_slot")
        .with_columns([
            pl.lit(None).cast(pl.Utf8).alias("contract_symbol"),
            pl.lit(None).cast(pl.Int64).alias("strike"),
            pl.lit(None).cast(pl.Utf8).alias("option_type"),
            pl.lit(None).cast(pl.Int64).alias("distance_steps"),
            pl.lit(None).cast(pl.Utf8).alias("expiry"),
            pl.lit(None).cast(pl.Float64).alias("mid_open"),
            pl.lit(None).cast(pl.Float64).alias("mid_high"),
            pl.lit(None).cast(pl.Float64).alias("mid_low"),
            pl.lit(None).cast(pl.Float64).alias("mid_close"),
            pl.lit(None).cast(pl.Float64).alias("spread_avg"),
            pl.lit(None).cast(pl.Float64).alias("best_bid"),
            pl.lit(None).cast(pl.Float64).alias("best_ask"),
            pl.lit(None).cast(pl.Int64).alias("best_bid_qty"),
            pl.lit(None).cast(pl.Int64).alias("best_ask_qty"),
            pl.lit(None).cast(pl.Float64).alias("ltp_close"),
            pl.lit(None).cast(pl.Int64).alias("tick_count"),
        ])
    )


def expand_valid_atm_seconds(valid_ts_df):
    """
    For seconds where atm_snapshot is known:
    Generate exactly 6 active contract rows per timestamp.

    Uses vectorised frame concat — no Python iteration over rows.

    valid_ts_df columns: timestamp, atm_snapshot, expiry, index_ltp
    """

    frames = []

    for offset, dist_steps in OFFSETS:
        for opt_type in OPT_TYPES:

            strike_expr = pl.col("atm_snapshot") + offset

            symbol_expr = (
                pl.lit("SENSEX")
                + pl.col("expiry")
                + strike_expr.cast(pl.Utf8)
                + pl.lit(opt_type)
            )

            frame = valid_ts_df.with_columns([
                strike_expr.alias("strike"),
                pl.lit(dist_steps).cast(pl.Int64).alias("distance_steps"),
                pl.lit(opt_type).alias("option_type"),
                symbol_expr.alias("contract_symbol"),
            ])

            frames.append(frame)

    return pl.concat(frames)


# =============================================================================
# MAIN
# =============================================================================

def main():

    if not DAY_DIR.exists():
        print(f"[ERROR] Data folder not found: {DAY_DIR}")
        sys.exit(1)

    # -------------------------------------------------------------------------
    # 1. Load and convert raw data to IST
    # -------------------------------------------------------------------------

    print(f"Loading index data from {DAY_DIR / 'index'}...")
    raw_index = load_parts(DAY_DIR / "index")
    if raw_index is None:
        print("[ERROR] No index parquet files found")
        sys.exit(1)
    index_df = convert_to_ist(raw_index)

    print(f"Loading options data from {DAY_DIR / 'options'}...")
    raw_options = load_parts(DAY_DIR / "options")
    if raw_options is None:
        print("[ERROR] No options parquet files found")
        sys.exit(1)
    options_df = convert_to_ist(raw_options)

    # -------------------------------------------------------------------------
    # 2. Prepare index: truncate to 1s, one row per second, keep latest
    # -------------------------------------------------------------------------

    index_slim = (
        index_df
        .with_columns(pl.col("timestamp").dt.truncate("1s"))
        .select("timestamp", "atm_snapshot", "expiry", "index_ltp")
        .unique(subset=["timestamp"], keep="last")
    )

    # -------------------------------------------------------------------------
    # 3. Build full 1-second session timeline and join index
    # -------------------------------------------------------------------------

    print("Building 1-second session timeline (09:15:00 – 15:30:00 IST)...")
    timeline  = build_session_timeline(TARGET_DATE)
    grid_base = timeline.join(index_slim, on="timestamp", how="left")

    # -------------------------------------------------------------------------
    # 4. Split on ATM availability
    # -------------------------------------------------------------------------

    null_atm_ts  = grid_base.filter(pl.col("atm_snapshot").is_null()).select(
        "timestamp", "atm_snapshot", "index_ltp"
    )
    valid_atm_ts = grid_base.filter(pl.col("atm_snapshot").is_not_null())

    n_null  = null_atm_ts.height
    n_valid = valid_atm_ts.height
    print(f"  Null-ATM seconds:  {n_null}")
    print(f"  Valid-ATM seconds: {n_valid}")

    # -------------------------------------------------------------------------
    # 5. Expand each second to 6 rows
    # -------------------------------------------------------------------------

    null_expanded  = expand_null_atm_seconds(null_atm_ts)
    valid_expanded = expand_valid_atm_seconds(valid_atm_ts)

    # -------------------------------------------------------------------------
    # 6. Prepare options: truncate to 1s, deduplicate on (timestamp, symbol)
    # -------------------------------------------------------------------------

    options_slim = (
        options_df
        .with_columns(pl.col("timestamp").dt.truncate("1s"))
        .select(
            "timestamp",
            "contract_symbol",
            "mid_open",
            "mid_high",
            "mid_low",
            "mid_close",
            "spread_avg",
            "best_bid",
            "best_ask",
            "best_bid_qty",
            "best_ask_qty",
            "ltp_close",
            "tick_count",
        )
        .unique(subset=["timestamp", "contract_symbol"], keep="last")
    )

    # -------------------------------------------------------------------------
    # 7. Join options onto the valid-ATM grid (exact match only)
    # -------------------------------------------------------------------------

    valid_with_options = valid_expanded.join(
        options_slim,
        on=["timestamp", "contract_symbol"],
        how="left",
    )

    # -------------------------------------------------------------------------
    # 8. Combine null-ATM and valid-ATM sections, reorder, sort
    # -------------------------------------------------------------------------

    null_aligned = null_expanded.select(OUTPUT_COLUMNS)
    valid_aligned = valid_with_options.select(OUTPUT_COLUMNS)

    canonical = (
        pl.concat([null_aligned, valid_aligned], how="vertical")
        .sort(["timestamp", "contract_symbol"], nulls_last=True)
    )

    # -------------------------------------------------------------------------
    # 9. Write output
    # -------------------------------------------------------------------------

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"canonical_{TARGET_DATE}.parquet"

    canonical.write_parquet(output_path, compression="zstd")

    # -------------------------------------------------------------------------
    # Summary
    # -------------------------------------------------------------------------

    total_rows    = canonical.height
    total_ts      = canonical.get_column("timestamp").n_unique()
    rows_w_opts   = canonical.filter(pl.col("mid_close").is_not_null()).height
    rows_w_index  = canonical.filter(pl.col("index_ltp").is_not_null()).height
    null_atm_rows = canonical.filter(pl.col("atm_snapshot").is_null()).height

    print(f"\nCanonical dataset written: {output_path}")
    print(f"  Total rows:              {total_rows:,}  (expected 135,006)")
    print(f"  Unique timestamps:       {total_ts:,}    (expected 22,501)")
    print(f"  Rows — null-ATM:         {null_atm_rows:,}")
    print(f"  Rows — with index data:  {rows_w_index:,}")
    print(f"  Rows — with option data: {rows_w_opts:,}")
    print(f"  Options fill rate:       {rows_w_opts / total_rows * 100:.2f}%")


if __name__ == "__main__":
    main()
