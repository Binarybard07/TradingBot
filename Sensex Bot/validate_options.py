# =============================================================================
# VALIDATE OPTIONS
# =============================================================================
#
# Validates:
#   data/{TARGET_DATE}/options/*.parquet
#
# Cross-checks against:
#   data/{TARGET_DATE}/index/*.parquet
#
# Checks:
#   - Schema
#   - Nulls
#   - Duplicate (timestamp, contract_symbol) keys
#   - Timestamps outside trading hours
#   - option_type / distance_steps domain
#   - strike rounding (mod 100)
#   - Negative / zero prices
#   - OHLC sanity (mid_low > mid_high)
#   - Inverted quotes (best_bid > best_ask)
#   - atm_snapshot / expiry consistency vs index
#   - Top 20 largest option moves (diagnostic)
#
# =============================================================================

import sys
from datetime import time, datetime
from pathlib import Path
from collections import Counter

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

OPTIONS_COLUMNS = [
    "timestamp", "contract_symbol", "strike", "option_type",
    "distance_steps", "atm_snapshot", "expiry",
    "mid_open", "mid_high", "mid_low", "mid_close",
    "spread_avg",
    "best_bid", "best_ask",
    "best_bid_qty", "best_ask_qty",
    "ltp_close",
    "tick_count",
]

NEGATIVE_CHECK_FIELDS = [
    "mid_open", "mid_high", "mid_low", "mid_close",
    "spread_avg", "best_bid", "best_ask", "ltp_close",
]

ZERO_CHECK_FIELDS = [
    "mid_open", "mid_high", "mid_low", "mid_close",
    "best_bid", "best_ask", "ltp_close",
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


def count_negatives(df, columns):
    """Return {column_name: count} for rows where value < 0."""

    return {col: df.filter(pl.col(col) < 0).height for col in columns}


def count_zeros(df, columns):
    """Return {column_name: count} for rows where value == 0."""

    return {col: df.filter(pl.col(col) == 0).height for col in columns}


# =============================================================================
# VALIDATION — OPTIONS
# =============================================================================

def validate_options(df, out):

    out("OPTIONS DATA")
    out(f"  Rows:                  {df.height}")

    # 1. Schema
    if df.columns == OPTIONS_COLUMNS:
        out("  Schema:                PASS")
    else:
        out("  Schema:                FAIL")
        missing = [c for c in OPTIONS_COLUMNS if c not in df.columns]
        extra = [c for c in df.columns if c not in OPTIONS_COLUMNS]
        if missing:
            out(f"    Missing: {missing}")
        if extra:
            out(f"    Extra:   {extra}")

    # 2. Nulls
    out("")
    out("  Nulls:")
    for col, n in count_nulls(df).items():
        out(f"    {col:<20} {n}")

    # 3. Duplicate (timestamp, contract_symbol) keys
    total = df.height
    unique_keys = df.select("timestamp", "contract_symbol").unique().height
    dup_keys = total - unique_keys
    out("")
    out(f"  Duplicate keys:        {dup_keys}")

    # 4. Outside trading hours
    outside = count_outside_hours(df)
    out(f"  Outside trading hours: {outside}")

    # 5. option_type values
    opt_types = sorted(df.get_column("option_type").unique().to_list())
    invalid_types = [t for t in opt_types if t not in ("CE", "PE")]
    out("")
    out(f"  option_type values:    {opt_types}")
    if invalid_types:
        invalid_count = df.filter(
            ~pl.col("option_type").is_in(["CE", "PE"])
        ).height
        out(f"  Invalid option_type:   {invalid_count} rows  {invalid_types}")

    # 6. distance_steps values
    dist_vals = sorted(df.get_column("distance_steps").unique().to_list())
    invalid_dist = [d for d in dist_vals if d not in (-1, 0, 1)]
    out(f"  distance_steps values: {dist_vals}")
    if invalid_dist:
        invalid_count = df.filter(
            ~pl.col("distance_steps").is_in([-1, 0, 1])
        ).height
        out(f"  Invalid distance:      {invalid_count} rows  {invalid_dist}")

    # 7. strike mod 100
    bad_strike = df.filter(pl.col("strike") % 100 != 0).height
    out(f"  strike % 100:          {bad_strike}")

    # 8. Negative prices
    out("")
    out("  Negatives:")
    for col, n in count_negatives(df, NEGATIVE_CHECK_FIELDS).items():
        out(f"    {col:<20} {n}")

    # 9. Zero prices
    out("")
    out("  Zeros:")
    for col, n in count_zeros(df, ZERO_CHECK_FIELDS).items():
        out(f"    {col:<20} {n}")

    # 10. OHLC sanity: mid_low > mid_high
    ohlc_bad = df.filter(pl.col("mid_low") > pl.col("mid_high")).height
    out("")
    out(f"  mid_low > mid_high:    {ohlc_bad}")

    # 11. Inverted quotes: best_bid > best_ask
    inverted = df.filter(pl.col("best_bid") > pl.col("best_ask")).height
    out(f"  best_bid > best_ask:   {inverted}")


# =============================================================================
# DIAGNOSTICS — OPTIONS
# =============================================================================

def diagnostics_options(df, out):

    out("")
    out("DIAGNOSTICS — TOP 20 OPTION MOVES")

    moves = (
        df.sort("contract_symbol", "timestamp")
        .with_columns([
            pl.col("mid_close")
            .diff()
            .over("contract_symbol")
            .alias("move"),
            pl.col("mid_close")
            .shift(1)
            .over("contract_symbol")
            .alias("prev_mid_close"),
        ])
        .filter(
            pl.col("move").is_not_null()
            & pl.col("prev_mid_close").is_not_null()
            & (pl.col("prev_mid_close") != 0)
        )
        .with_columns(pl.col("move").abs().alias("abs_move"))
        .sort("abs_move", descending=True)
        .head(20)
        .select("timestamp", "contract_symbol", "mid_close", "move")
    )

    if moves.height == 0:
        out("  (no moves to display)")
        return

    out(
        f"  {'timestamp':<28} {'contract_symbol':<30}"
        f" {'mid_close':>10} {'move':>10}"
    )

    for row in moves.iter_rows(named=True):
        ts = row["timestamp"].strftime("%Y-%m-%d %H:%M:%S")
        sym = row["contract_symbol"]
        mc = f"{row['mid_close']:.2f}"
        mv = f"{row['move']:+.2f}"
        out(f"  {ts:<28} {sym:<30} {mc:>10} {mv:>10}")


# =============================================================================
# CONSISTENCY vs INDEX
# =============================================================================

def validate_consistency(options_df, index_df, out):

    out("")
    out("CONSISTENCY vs INDEX")

    # One row per timestamp from index
    idx = (
        index_df
        .select(
            "timestamp",
            pl.col("atm_snapshot").alias("idx_atm"),
            pl.col("expiry").alias("idx_expiry"),
        )
        .unique(subset=["timestamp"])
    )

    # Join to find matches
    joined = options_df.select(
        "timestamp", "atm_snapshot", "expiry"
    ).join(idx, on="timestamp", how="inner")

    total = options_df.height
    matched = joined.height
    unmatched = total - matched
    pct = (matched / total * 100) if total > 0 else 0.0

    out(f"  Matched rows:          {matched}")
    out(f"  Unmatched rows:        {unmatched}")
    out(f"  Match percentage:      {pct:.2f}%")

    # Show first 20 unmatched timestamps
    if unmatched > 0:
        opt_ts = options_df.get_column("timestamp").unique()
        idx_ts = index_df.get_column("timestamp").unique()

        missing_ts = opt_ts.filter(~opt_ts.is_in(idx_ts)).sort()

        out("")
        out(f"  Unmatched unique ts:   {missing_ts.len()}")
        out("  First 20 unmatched timestamps:")
        for ts_val in missing_ts.head(20).to_list():
            if hasattr(ts_val, "strftime"):
                out(f"    {ts_val.strftime('%Y-%m-%d %H:%M:%S')}")
            else:
                out(f"    {ts_val}")

    # atm_snapshot agreement (only where both are non-null)
    atm_mismatch = joined.filter(
        pl.col("atm_snapshot").is_not_null()
        & pl.col("idx_atm").is_not_null()
        & (pl.col("atm_snapshot") != pl.col("idx_atm"))
    ).height
    out("")
    out(f"  atm_snapshot mismatch: {atm_mismatch}")

    # expiry agreement
    expiry_mismatch = joined.filter(
        pl.col("expiry").is_not_null()
        & pl.col("idx_expiry").is_not_null()
        & (pl.col("expiry") != pl.col("idx_expiry"))
    ).height
    out(f"  expiry mismatch:       {expiry_mismatch}")


# =============================================================================
# ANALYSIS — CONTRACT COVERAGE
# =============================================================================

def contract_coverage_analysis(df, out):
    """Per-contract coverage of the full 09:15:00–15:30:00 trading session.

    Informational only — gaps are expected when no ticks arrive for a contract.
    """

    out("")
    out("CONTRACT COVERAGE ANALYSIS")

    # Derive the session date from the first timestamp in the data
    date_str = df.get_column("timestamp")[0].strftime("%Y-%m-%d")
    session_start = datetime.strptime(f"{date_str} 09:15:00", "%Y-%m-%d %H:%M:%S")
    session_end   = datetime.strptime(f"{date_str} 15:30:00", "%Y-%m-%d %H:%M:%S")

    expected_series = pl.datetime_range(
        session_start, session_end, interval="1s", eager=True
    )
    expected_set = set(expected_series.to_list())
    expected_count = len(expected_set)

    contracts = sorted(df.get_column("contract_symbol").unique().to_list())

    # Accumulate summary rows for the table printed at the end
    summary = []  # (contract, expected, actual, missing, coverage_pct)

    for symbol in contracts:

        sub = (
            df.filter(pl.col("contract_symbol") == symbol)
            .get_column("timestamp")
            .dt.truncate("1s")
            .unique()
            .sort()
        )
        actual_set = set(sub.to_list())
        missing_set = expected_set - actual_set
        actual_count  = len(actual_set)
        missing_count = len(missing_set)
        coverage_pct  = (actual_count / expected_count * 100) if expected_count > 0 else 0.0

        summary.append((symbol, expected_count, actual_count, missing_count, coverage_pct))

        out("")
        out(f"  {symbol}")
        out(f"    Expected seconds:    {expected_count}")
        out(f"    Actual seconds:      {actual_count}")
        out(f"    Missing seconds:     {missing_count}")
        out(f"    Coverage:            {coverage_pct:.2f}%")

        if missing_count == 0:
            continue

        # Gap-length distribution for this contract
        missing_sorted = sorted(missing_set)
        diffs = [
            int((missing_sorted[i] - missing_sorted[i - 1]).total_seconds())
            for i in range(1, len(missing_sorted))
        ]
        gap_lengths = []
        run = 1
        for d in diffs:
            if d == 1:
                run += 1
            else:
                gap_lengths.append(run)
                run = 1
        gap_lengths.append(run)
        gap_counts = Counter(gap_lengths)

        out("")
        out("    Gap Length Distribution:")
        for length in sorted(gap_counts):
            label = f"{length} second gap" if length == 1 else f"{length} second gaps"
            out(f"      {label:<22} {gap_counts[length]}")

        # First 10 missing timestamps for this contract
        out("")
        out("    First 10 missing timestamps:")
        for ts in missing_sorted[:10]:
            out(f"      {ts.strftime('%Y-%m-%d %H:%M:%S')}")

    # Summary table — sorted by lowest coverage first
    out("")
    out("  " + "-" * 75)
    out("  SUMMARY TABLE  (sorted by coverage ascending)")
    out("  " + "-" * 75)
    out(
        f"  {'Contract':<32} {'Expected':>9} {'Actual':>9}"
        f" {'Missing':>9} {'Coverage':>10}"
    )
    out("  " + "-" * 75)
    for symbol, exp, act, mis, cov in sorted(summary, key=lambda r: r[4]):
        out(
            f"  {symbol:<32} {exp:>9} {act:>9}"
            f" {mis:>9} {cov:>9.2f}%"
        )
    out("  " + "-" * 75)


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
    out(f"VALIDATE OPTIONS — {TARGET_DATE}")
    out(f"Generated: {generated}")
    out("=" * 59)

    # -----------------------------------------------------------------
    # LOAD OPTIONS
    # -----------------------------------------------------------------

    options_dir = DAY_DIR / "options"

    if not options_dir.exists():
        out("")
        out("OPTIONS DATA")
        out("  [ERROR] Folder not found")
        out("")
        out("=" * 59)
        report = "\n".join(lines)
        print(report)
        sys.exit(1)

    raw_options = load_parts(options_dir)

    if raw_options is None:
        out("")
        out("OPTIONS DATA")
        out("  [ERROR] No parquet files found")
        out("")
        out("=" * 59)
        report = "\n".join(lines)
        print(report)
        sys.exit(1)

    # Timestamp diagnostics — options
    raw_ts = raw_options.get_column("timestamp")
    out("")
    out("TIMESTAMP DIAGNOSTICS — OPTIONS")
    out(f"  Raw min:               {raw_ts.min()}")
    out(f"  Raw max:               {raw_ts.max()}")

    options_df = convert_to_ist(raw_options)

    ist_ts = options_df.get_column("timestamp")
    out(f"  IST min:               {ist_ts.min()}")
    out(f"  IST max:               {ist_ts.max()}")
    out("")

    # -----------------------------------------------------------------
    # VALIDATE OPTIONS
    # -----------------------------------------------------------------

    validate_options(options_df, out)
    diagnostics_options(options_df, out)

    # -----------------------------------------------------------------
    # CONSISTENCY vs INDEX
    # -----------------------------------------------------------------

    index_dir = DAY_DIR / "index"

    if not index_dir.exists():
        out("")
        out("CONSISTENCY vs INDEX")
        out("  [WARN] Index folder not found — skipping")
    else:
        raw_index = load_parts(index_dir)

        if raw_index is None:
            out("")
            out("CONSISTENCY vs INDEX")
            out("  [WARN] No index parquet files — skipping")
        else:
            index_df = convert_to_ist(raw_index)
            validate_consistency(options_df, index_df, out)

    # -----------------------------------------------------------------
    # CONTRACT COVERAGE ANALYSIS
    # -----------------------------------------------------------------

    contract_coverage_analysis(options_df, out)

    out("")
    out("=" * 59)

    # --- Output ---

    report = "\n".join(lines)
    print(report)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_name = f"validate_options_{TARGET_DATE.replace('-', '')}.txt"
    report_path = REPORT_DIR / report_name
    report_path.write_text(report, encoding="utf-8")
    print(f"\nReport saved: {report_path}")


if __name__ == "__main__":
    main()
