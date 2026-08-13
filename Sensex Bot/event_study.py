# =============================================================================
# SENSEX ATM OPTIONS EVENT STUDY ANALYSIS
# =============================================================================
#
# Analyzes whether large negative Z-score events in ATM options exhibit
# statistical mean reversion.
#
# Methodology:
#   1. Filter out NULL option prices.
#   2. Segment the data for each contract to handle discontinuities (gap > 1s).
#   3. Discard segments shorter than WINDOW + MAX_HORIZON (180s).
#   4. Compute rolling Z-score within each segment.
#   5. Identify entry events using a cross-down trigger.
#   6. Calculate future returns, MFE, and MAE strictly within segments.
#   7. Save results, print statistical summary, and plot horizon return curve.
#
# =============================================================================

import sys
from pathlib import Path
import polars as pl
import matplotlib.pyplot as plt


# =============================================================================
# RESEARCH CONFIGURATION
# =============================================================================

TARGET_DATE = "2026-06-04"

# Paths
DATA_ROOT = Path(__file__).parent
CANONICAL_FILE = DATA_ROOT / "processed" / "canonical" / f"canonical_{TARGET_DATE}.parquet"
OUTPUT_DIR     = DATA_ROOT / "processed" / "research"
OUTPUT_PARQUET = OUTPUT_DIR / f"events_{TARGET_DATE}.parquet"
OUTPUT_PLOT    = OUTPUT_DIR / f"event_study_{TARGET_DATE}.png"

# Analysis parameters
WINDOW = 60
ZSCORE_THRESHOLD = -2.0
PRICE_COLUMN = "ltp_close"
GROUP_COLUMN = "contract_symbol"

FUTURE_HORIZONS = [1, 2, 5, 10, 20, 30, 60, 120]
MAX_HORIZON = max(FUTURE_HORIZONS)
MIN_SEGMENT_LEN = WINDOW + MAX_HORIZON


# =============================================================================
# MAIN PIPELINE
# =============================================================================

def main():

    # 1. Load canonical dataset
    if not CANONICAL_FILE.exists():
        print(f"[ERROR] Canonical dataset not found at: {CANONICAL_FILE}")
        sys.exit(1)

    print(f"Loading canonical dataset from {CANONICAL_FILE}...")
    df = pl.read_parquet(CANONICAL_FILE)

    # -------------------------------------------------------------------------
    # STEP 1: INITIAL CLEANING & SORTING
    # -------------------------------------------------------------------------
    print("Filtering NULL prices and sorting...")
    df = (
        df.filter(pl.col(PRICE_COLUMN).is_not_null())
        .sort([GROUP_COLUMN, "timestamp"])
    )

    # -------------------------------------------------------------------------
    # STEP 2: DISCONTINUITY DETECTION & SEGMENTATION
    # -------------------------------------------------------------------------
    print("Detecting continuous segments...")
    # Calculate difference in seconds between consecutive rows for each contract
    diff = pl.col("timestamp").diff().over(GROUP_COLUMN)
    
    # A gap occurs if timestamp diff > 1s, or if it is the first row
    is_gap = (diff > pl.duration(seconds=1)) | diff.is_null()

    # Generate incremental segment IDs per contract using cumulative sum
    df = df.with_columns(
        is_gap.cum_sum().over(GROUP_COLUMN).alias("segment_id")
    )

    # Filter out segments that are too short to yield meaningful metrics
    df = df.with_columns(
        pl.len().over([GROUP_COLUMN, "segment_id"]).alias("segment_len")
    )
    df = df.filter(pl.col("segment_len") >= MIN_SEGMENT_LEN)

    if df.height == 0:
        print("[ERROR] No segments satisfied the minimum length requirement (180 observations).")
        sys.exit(1)

    print(f"Retained {df.height:,} observations across {df.select(GROUP_COLUMN, 'segment_id').n_unique()} valid segments.")

    # -------------------------------------------------------------------------
    # STEP 3: COMPUTE ROLLING Z-SCORE
    # -------------------------------------------------------------------------
    print(f"Computing rolling Z-scores over {WINDOW}s window...")
    # Compute rolling mean and std over the previous WINDOW seconds within each segment
    rolling_stats = (
        df.rolling(
            index_column="timestamp",
            period=f"{WINDOW}s",
            group_by=[GROUP_COLUMN, "segment_id"],
            closed="right"
        )
        .agg([
            pl.col(PRICE_COLUMN).mean().alias("rolling_mean"),
            pl.col(PRICE_COLUMN).std().alias("rolling_std")
        ])
    )

    # Join stats back and calculate Z-scores
    df = df.join(rolling_stats, on=["timestamp", GROUP_COLUMN, "segment_id"], how="left")
    
    # Avoid division by zero
    df = df.filter(pl.col("rolling_std").is_not_null() & (pl.col("rolling_std") > 0))
    
    df = df.with_columns(
        ((pl.col(PRICE_COLUMN) - pl.col("rolling_mean")) / pl.col("rolling_std")).alias("z_score")
    )

    # -------------------------------------------------------------------------
    # STEP 4: COMPUTE FUTURE RETURNS & EXCURSION BOUNDS
    # -------------------------------------------------------------------------
    print("Pre-calculating future returns and MFE/MAE...")
    
    # Compute future returns for each configured horizon within segment boundaries
    for h in FUTURE_HORIZONS:
        future_price = pl.col(PRICE_COLUMN).shift(-h).over([GROUP_COLUMN, "segment_id"])
        df = df.with_columns(
            ((future_price - pl.col(PRICE_COLUMN)) / pl.col(PRICE_COLUMN)).alias(f"return_{h}s")
        )

    # Shift price by -1 to exclude the entry price itself from MFE/MAE path calculations
    shifted_price = pl.col(PRICE_COLUMN).shift(-1).over([GROUP_COLUMN, "segment_id"])

    # Compute max/min prices over the future window by reversing the series
    future_max = shifted_price.reverse().rolling_max(window_size=MAX_HORIZON).over([GROUP_COLUMN, "segment_id"]).reverse()
    future_min = shifted_price.reverse().rolling_min(window_size=MAX_HORIZON).over([GROUP_COLUMN, "segment_id"]).reverse()

    df = df.with_columns([
        ((future_max - pl.col(PRICE_COLUMN)) / pl.col(PRICE_COLUMN)).alias("mfe"),
        ((future_min - pl.col(PRICE_COLUMN)) / pl.col(PRICE_COLUMN)).alias("mae")
    ])

    # -------------------------------------------------------------------------
    # STEP 5: EVENT GENERATION & DE-DUPLICATION (CROSS-DOWN TRIGGER)
    # -------------------------------------------------------------------------
    print("Generating and de-duplicating entry events...")
    is_below = pl.col("z_score") <= ZSCORE_THRESHOLD
    prev_is_below = is_below.shift(1).over([GROUP_COLUMN, "segment_id"])
    
    # An entry event occurs only on the first transition below the threshold
    is_entry = is_below & (prev_is_below.is_null() | (prev_is_below == False))

    df_events = df.filter(is_entry)

    # Generate an incremental event_id for the parquet export
    df_events = df_events.with_row_index("event_id")

    n_events = df_events.height
    if n_events == 0:
        print(f"No events found matching threshold {ZSCORE_THRESHOLD}.")
        sys.exit(0)

    # -------------------------------------------------------------------------
    # STEP 6: SAVE EVENT DATASET
    # -------------------------------------------------------------------------
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    
    # Save the detailed events table
    export_cols = [
        "event_id", "timestamp", GROUP_COLUMN, "option_type", "distance_steps",
        "strike", "segment_id", "index_ltp", "atm_snapshot", PRICE_COLUMN,
        "rolling_mean", "rolling_std", "z_score", "mfe", "mae"
    ] + [f"return_{h}s" for h in FUTURE_HORIZONS]
    
    df_events.select(export_cols).write_parquet(OUTPUT_PARQUET, compression="zstd")
    print(f"Saved {n_events} events to {OUTPUT_PARQUET}")

    # -------------------------------------------------------------------------
    # STEP 7: COMPUTE & PRINT SUMMARY STATISTICS
    # -------------------------------------------------------------------------
    print("\n" + "=" * 60)
    print(f"QUANTITATIVE RESEARCH TERMINAL: EVENT STUDY SUMMARY ({TARGET_DATE})")
    print("=" * 60)
    print(f"Total events:             {n_events}")
    print(f"CE option events:         {df_events.filter(pl.col('option_type') == 'CE').height}")
    print(f"PE option events:         {df_events.filter(pl.col('option_type') == 'PE').height}")
    print("\nEvents by distance_steps:")
    for dist in sorted(df_events["distance_steps"].unique().to_list()):
        count = df_events.filter(pl.col("distance_steps") == dist).height
        print(f"  Distance {dist:+d}:            {count}")

    # Excursion bounds
    avg_mfe = df_events["mfe"].mean()
    avg_mae = df_events["mae"].mean()
    avg_mfe_str = f"{avg_mfe * 100:+.3f}%" if avg_mfe is not None else "N/A"
    avg_mae_str = f"{avg_mae * 100:+.3f}%" if avg_mae is not None else "N/A"
    print(f"\nAverage MFE:              {avg_mfe_str}")
    print(f"Average MAE:              {avg_mae_str}")

    # Simple Sharpe Ratio (Mean Return / Std Dev of Return at MAX_HORIZON)
    max_return_col = f"return_{MAX_HORIZON}s"
    mean_max_ret = df_events[max_return_col].mean()
    std_max_ret = df_events[max_return_col].std()
    
    if std_max_ret is not None and std_max_ret > 0 and mean_max_ret is not None:
        simple_sharpe = mean_max_ret / std_max_ret
        print(f"Simple Sharpe ({MAX_HORIZON}s):       {simple_sharpe:.3f}")
    else:
        print(f"Simple Sharpe ({MAX_HORIZON}s):       N/A")

    # Horizon return matrix
    print("\nHorizon returns performance:")
    print(f"{'Horizon':<9} | {'Mean Return':<13} | {'Median Return':<13} | {'Win Rate':<10}")
    print("─" * 60)
    
    plot_means = []
    
    for h in FUTURE_HORIZONS:
        col = f"return_{h}s"
        mean_ret = df_events[col].mean()
        med_ret = df_events[col].median()
        
        # Win rate (percentage of events with return > 0)
        valid_rets = df_events[col].drop_nulls()
        n_valid = len(valid_rets)
        if n_valid > 0:
            win_rate = (valid_rets > 0).sum() / n_valid * 100
            win_rate_str = f"{win_rate:.2f}%"
        else:
            win_rate_str = "N/A"
            
        mean_str = f"{mean_ret * 100:+.3f}%" if mean_ret is not None else "N/A"
        med_str = f"{med_ret * 100:+.3f}%" if med_ret is not None else "N/A"
        
        print(f"{h:<8}s | {mean_str:<13} | {med_str:<13} | {win_rate_str:<10}")
        
        # Ensure plot_means has identical length to FUTURE_HORIZONS using NaN for missing values
        if mean_ret is not None:
            plot_means.append(mean_ret * 100)
        else:
            plot_means.append(float('nan'))

    print("=" * 60)

    # -------------------------------------------------------------------------
    # STEP 8: PLOT HORIZON RETURN CURVE
    # -------------------------------------------------------------------------
    plt.style.use('dark_background')
    fig, ax = plt.subplots(figsize=(10, 6))
    
    # Plot mean return curve
    ax.plot(FUTURE_HORIZONS, plot_means, marker='o', color='#00ffd0', linewidth=2, markersize=6)
    
    # Draw horizontal zero baseline
    ax.axhline(0, color='#ff003c', linestyle='--', linewidth=1, alpha=0.7)
    
    ax.set_title(f"SENSEX Options Horizon Return Curve (Negative Z-score Events) - {TARGET_DATE}", fontsize=12, pad=15)
    ax.set_xlabel("Future Horizon (Seconds)", fontsize=10)
    ax.set_ylabel("Average Return (%)", fontsize=10)
    ax.set_xticks(FUTURE_HORIZONS)
    ax.grid(True, color='#2c2c2c', linestyle=':', alpha=0.5)
    
    plt.tight_layout()
    plt.savefig(OUTPUT_PLOT, dpi=150)
    print(f"Saved horizon return curve plot to {OUTPUT_PLOT}")


if __name__ == "__main__":
    main()
