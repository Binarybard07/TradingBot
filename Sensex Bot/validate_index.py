# =============================================================================
# VALIDATE INDEX + ATM SWITCHES
# =============================================================================
#
# Validates:
#   data/{TARGET_DATE}/index/*.parquet
#   data/{TARGET_DATE}/atm_switches/*.parquet
#
# Checks:
#   - Schema
#   - Nulls
#   - Duplicate timestamps
#   - Timestamps outside trading hours
#   - Negative / zero values
#   - ATM rounding (mod 100)
#   - Missing session seconds
#   - Top 20 largest index moves (diagnostic)
#   - Missing timestamp analysis (full session grid vs actual)
#
# =============================================================================

import sys
from datetime import time, datetime, date
from pathlib import Path

import polars as pl


# =============================================================================
# CONFIG
# =============================================================================

TARGET_DATE = "2026-06-04"

DATA_ROOT = Path(__file__).parent / "data"
DAY_DIR = DATA_ROOT / TARGET_DATE
REPORT_DIR = DATA_ROOT / "validation_reports"

MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)

INDEX_COLUMNS = ["timestamp", "index_ltp", "atm_snapshot", "expiry"]

ATM_SWITCH_COLUMNS = [
    "timestamp", "old_atm", "new_atm",
    "index_price", "atm_snapshot", "expiry",
]


# =============================================================================
# HELPERS
# =============================================================================

def load_parts(folder):
    """Read all parquet parts from a folder, sorted by timestamp."""

    files = sorted(folder.glob("part_*.parquet"))

    if not files:
        return None

    return pl.read_parquet(files).sort("timestamp")


def convert_to_ist(df):
    """Convert timestamp column from UTC to IST (Asia/Kolkata).

    Handles both epoch-millisecond integers and naive-UTC datetimes.
    Returns a DataFrame with naive datetime timestamps in IST.
    """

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
        .alias("timestamp")
    )


def count_nulls(df):
    """Return {column_name: null_count} for every column."""

    return {col: df[col].null_count() for col in df.columns}


def count_outside_hours(df):
    """Count rows with timestamps outside 09:15 – 15:30."""

    return df.filter(
        (pl.col("timestamp").dt.time() < MARKET_OPEN)
        | (pl.col("timestamp").dt.time() > MARKET_CLOSE)
    ).height


def missing_seconds(df):
    """
    Compare actual unique timestamps against an expected 1-second grid
    spanning from the first to last recorded timestamp.

    Returns (first_ts, last_ts, expected_count, actual_count, missing_count).
    """

    unique_ts = df.get_column("timestamp").dt.truncate("1s").unique().sort()

    first_ts = unique_ts[0]
    last_ts = unique_ts[-1]

    expected = pl.datetime_range(
        first_ts, last_ts, interval="1s", eager=True
    )

    expected_set = set(expected.to_list())
    actual_set = set(unique_ts.to_list())
    missing_count = len(expected_set - actual_set)

    return first_ts, last_ts, len(expected), len(unique_ts), missing_count


# =============================================================================
# VALIDATION — INDEX
# =============================================================================

def validate_index(df, out):

    out("INDEX DATA")
    out(f"  Rows:                  {df.height}")

    # 1. Schema
    if df.columns == INDEX_COLUMNS:
        out("  Schema:                PASS")
    else:
        out("  Schema:                FAIL")
        missing = [c for c in INDEX_COLUMNS if c not in df.columns]
        extra = [c for c in df.columns if c not in INDEX_COLUMNS]
        if missing:
            out(f"    Missing: {missing}")
        if extra:
            out(f"    Extra:   {extra}")

    # 2. Nulls
    out("")
    out("  Nulls:")
    for col, n in count_nulls(df).items():
        out(f"    {col:<20} {n}")

    # 3. Duplicate timestamps
    dup_count = df.height - df.get_column("timestamp").n_unique()
    out("")
    out(f"  Duplicate timestamps:  {dup_count}")

    # 4. Outside trading hours
    outside = count_outside_hours(df)
    out(f"  Outside trading hours: {outside}")

    # 5. Negatives
    neg_ltp = df.filter(pl.col("index_ltp") < 0).height
    neg_atm = df.filter(
        pl.col("atm_snapshot").is_not_null() & (pl.col("atm_snapshot") < 0)
    ).height
    out(f"  index_ltp < 0:         {neg_ltp}")
    out(f"  atm_snapshot < 0:      {neg_atm}")

    # 6. Zeros
    zero_ltp = df.filter(pl.col("index_ltp") == 0).height
    zero_atm = df.filter(
        pl.col("atm_snapshot").is_not_null() & (pl.col("atm_snapshot") == 0)
    ).height
    out(f"  index_ltp == 0:        {zero_ltp}")
    out(f"  atm_snapshot == 0:     {zero_atm}")

    # 7. ATM rounding
    bad_mod = df.filter(
        pl.col("atm_snapshot").is_not_null()
        & (pl.col("atm_snapshot") % 100 != 0)
    ).height
    out(f"  atm_snapshot % 100:    {bad_mod}")

    # 8. Missing session seconds
    first_ts, last_ts, expected, actual, missing = missing_seconds(df)
    out("")
    out("  Session Coverage:")
    out(f"    First timestamp:     {first_ts}")
    out(f"    Last timestamp:      {last_ts}")
    out(f"    Expected seconds:    {expected}")
    out(f"    Actual seconds:      {actual}")
    out(f"    Missing seconds:     {missing}")


# =============================================================================
# DIAGNOSTICS — INDEX
# =============================================================================

def diagnostics_index(df, out):

    out("")
    out("DIAGNOSTICS — TOP 20 INDEX MOVES")

    moves = (
        df.with_columns(pl.col("index_ltp").diff().alias("move"))
        .filter(pl.col("move").is_not_null())
        .with_columns(pl.col("move").abs().alias("abs_move"))
        .sort("abs_move", descending=True)
        .head(20)
        .select("timestamp", "index_ltp", "move")
    )

    if moves.height == 0:
        out("  (no moves to display)")
        return

    out(f"  {'timestamp':<28} {'index_ltp':>12} {'move':>12}")

    for row in moves.iter_rows(named=True):
        ts = row["timestamp"].strftime("%Y-%m-%d %H:%M:%S")
        ltp = f"{row['index_ltp']:.2f}"
        mv = f"{row['move']:+.2f}"
        out(f"  {ts:<28} {ltp:>12} {mv:>12}")


# =============================================================================
# ANALYSIS — MISSING TIMESTAMPS (INDEX)
# =============================================================================

def missing_timestamp_analysis(df, out):
    """Compare actual index timestamps against full 09:15:00–15:30:00 session grid.

    Informational only — missing seconds are expected when no ticks arrive.
    """

    out("")
    out("MISSING TIMESTAMP ANALYSIS")

    # Build expected 1-second grid for the full trading session
    date_str = df.get_column("timestamp")[0].strftime("%Y-%m-%d")
    session_start = datetime.strptime(f"{date_str} 09:15:00", "%Y-%m-%d %H:%M:%S")
    session_end   = datetime.strptime(f"{date_str} 15:30:00", "%Y-%m-%d %H:%M:%S")

    expected_series = pl.datetime_range(
        session_start, session_end, interval="1s", eager=True
    )
    expected_set = set(expected_series.to_list())

    # Actual unique timestamps truncated to 1-second resolution
    actual_series = df.get_column("timestamp").dt.truncate("1s").unique().sort()
    actual_set = set(actual_series.to_list())

    missing_set = expected_set - actual_set
    expected_count = len(expected_set)
    actual_count   = len(actual_set)
    missing_count  = len(missing_set)
    coverage_pct   = (actual_count / expected_count * 100) if expected_count > 0 else 0.0

    out(f"  Session:               09:15:00 – 15:30:00 IST")
    out(f"  Expected seconds:      {expected_count}")
    out(f"  Actual seconds:        {actual_count}")
    out(f"  Missing seconds:       {missing_count}")
    out(f"  Coverage:              {coverage_pct:.2f}%")

    if missing_count == 0:
        return

    # Gap-length distribution
    # Sort missing timestamps and compute consecutive run lengths
    missing_sorted = sorted(missing_set)
    missing_pl = pl.Series(missing_sorted)

    # Compute differences in seconds between consecutive missing timestamps
    diffs = [
        int((missing_sorted[i] - missing_sorted[i - 1]).total_seconds())
        for i in range(1, len(missing_sorted))
    ]

    # Split into runs: a new run starts whenever diff > 1
    gap_lengths = []
    run = 1
    for d in diffs:
        if d == 1:
            run += 1
        else:
            gap_lengths.append(run)
            run = 1
    gap_lengths.append(run)

    # Count occurrences of each gap length
    from collections import Counter
    gap_counts = Counter(gap_lengths)

    out("")
    out("  Gap Length Distribution:")
    for length in sorted(gap_counts):
        label = f"{length} second gap" if length == 1 else f"{length} second gaps"
        out(f"    {label:<22} {gap_counts[length]}")

    # First 20 missing timestamps
    out("")
    out("  First 20 missing timestamps:")
    for ts in missing_sorted[:20]:
        out(f"    {ts.strftime('%Y-%m-%d %H:%M:%S')}")


# =============================================================================
# VALIDATION — ATM SWITCHES
# =============================================================================

def validate_atm_switches(df, out):

    out("")
    out("ATM SWITCH DATA")
    out(f"  Rows:                  {df.height}")

    # 1. Schema
    if df.columns == ATM_SWITCH_COLUMNS:
        out("  Schema:                PASS")
    else:
        out("  Schema:                FAIL")
        missing = [c for c in ATM_SWITCH_COLUMNS if c not in df.columns]
        extra = [c for c in df.columns if c not in ATM_SWITCH_COLUMNS]
        if missing:
            out(f"    Missing: {missing}")
        if extra:
            out(f"    Extra:   {extra}")

    # 2. Nulls
    out("")
    out("  Nulls:")
    for col, n in count_nulls(df).items():
        out(f"    {col:<20} {n}")

    # 3. No-op switches
    noop = df.filter(pl.col("old_atm") == pl.col("new_atm")).height
    out("")
    out(f"  No-op switches:        {noop}")

    # 4. ATM rounding
    bad_old = df.filter(pl.col("old_atm") % 100 != 0).height
    bad_new = df.filter(pl.col("new_atm") % 100 != 0).height
    out(f"  old_atm % 100:         {bad_old}")
    out(f"  new_atm % 100:         {bad_new}")

    # 5. Outside trading hours
    outside = count_outside_hours(df)
    out(f"  Outside trading hours: {outside}")


# =============================================================================
# MAIN
# =============================================================================

def main():

    if not DAY_DIR.exists():
        print(f"[ERROR] Data folder not found: {DAY_DIR}")
        sys.exit(1)

    lines = []
    out = lines.append

    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    out("=" * 59)
    out(f"VALIDATE INDEX — {TARGET_DATE}")
    out(f"Generated: {generated}")
    out("=" * 59)

    # -----------------------------------------------------------------
    # INDEX
    # -----------------------------------------------------------------

    index_dir = DAY_DIR / "index"
    index_df = None

    if not index_dir.exists():
        out("")
        out("INDEX DATA")
        out("  [ERROR] Folder not found")
    else:
        raw_df = load_parts(index_dir)

        if raw_df is None:
            out("")
            out("INDEX DATA")
            out("  [ERROR] No parquet files found")
        else:
            # Timestamp diagnostics
            raw_ts = raw_df.get_column("timestamp")
            out("")
            out("TIMESTAMP DIAGNOSTICS — INDEX")
            out(f"  Raw min:               {raw_ts.min()}")
            out(f"  Raw max:               {raw_ts.max()}")

            index_df = convert_to_ist(raw_df)

            ist_ts = index_df.get_column("timestamp")
            out(f"  IST min:               {ist_ts.min()}")
            out(f"  IST max:               {ist_ts.max()}")
            out("")

            validate_index(index_df, out)
            diagnostics_index(index_df, out)

    # -----------------------------------------------------------------
    # ATM SWITCHES
    # -----------------------------------------------------------------

    atm_dir = DAY_DIR / "atm_switches"

    if not atm_dir.exists():
        out("")
        out("ATM SWITCH DATA")
        out("  [WARN] Folder not found")
    else:
        raw_atm = load_parts(atm_dir)

        if raw_atm is None:
            out("")
            out("ATM SWITCH DATA")
            out("  [WARN] No parquet files found")
        else:
            # Timestamp diagnostics
            raw_ats = raw_atm.get_column("timestamp")
            out("")
            out("TIMESTAMP DIAGNOSTICS — ATM SWITCHES")
            out(f"  Raw min:               {raw_ats.min()}")
            out(f"  Raw max:               {raw_ats.max()}")

            atm_df = convert_to_ist(raw_atm)

            ist_ats = atm_df.get_column("timestamp")
            out(f"  IST min:               {ist_ats.min()}")
            out(f"  IST max:               {ist_ats.max()}")

            validate_atm_switches(atm_df, out)

    # -----------------------------------------------------------------
    # MISSING TIMESTAMP ANALYSIS — INDEX
    # -----------------------------------------------------------------

    if index_df is not None:
        missing_timestamp_analysis(index_df, out)

    out("")
    out("=" * 59)

    # --- Output ---

    report = "\n".join(lines)
    print(report)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_name = f"validate_index_{TARGET_DATE.replace('-', '')}.txt"
    report_path = REPORT_DIR / report_name
    report_path.write_text(report, encoding="utf-8")
    print(f"\nReport saved: {report_path}")


if __name__ == "__main__":
    main()
