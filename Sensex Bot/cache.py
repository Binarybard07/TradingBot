# =============================================================================
# SENSEX OPTIONS RESEARCH TERMINAL: CACHE MANAGER
# =============================================================================

import polars as pl
from pathlib import Path

# Global reference to in-memory DataFrame
_df_global: pl.DataFrame = None

def initialize_cache(filepath: Path) -> None:
    """Loads the canonical parquet dataset and adds time-indexing helpers."""
    global _df_global
    
    if not filepath.exists():
        raise FileNotFoundError(f"Canonical dataset not found at: {filepath}")

    print(f"[Cache] Loading canonical dataset: {filepath}")
    df = pl.read_parquet(filepath).sort("timestamp")
    
    # Pre-add standard Unix seconds column for O(1) time scale matching
    df = df.with_columns(
        pl.col("timestamp").dt.epoch("s").alias("time")
    )
    _df_global = df
    print(f"[Cache] Cached {df.height:,} records successfully.")

def get_df() -> pl.DataFrame:
    """Access the in-memory global dataset."""
    global _df_global
    if _df_global is None:
        raise ValueError("Cache not initialized. Call initialize_cache() first.")
    return _df_global
