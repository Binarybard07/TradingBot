#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import NormalDist
from typing import Iterable

import matplotlib  # pyright: ignore[reportMissingImports]

matplotlib.use("Agg")

import matplotlib.dates as mdates  # pyright: ignore[reportMissingImports]
import matplotlib.pyplot as plt  # pyright: ignore[reportMissingImports]
import numpy as np
import pandas as pd


LOGGER = logging.getLogger("sensex_data_analysis")

OPTION_COLUMNS = [
    "timestamp",
    "contract_symbol",
    "strike",
    "option_type",
    "distance_steps",
    "atm_snapshot",
    "expiry",
    "last_exchange_timestamp",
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

INDEX_COLUMNS = [
    "timestamp",
    "index_ltp",
    "open",
    "high",
    "low",
    "close",
    "atm_snapshot",
    "expiry",
    "last_exchange_timestamp",
]

ATM_COLUMNS = [
    "timestamp",
    "old_atm",
    "new_atm",
    "index_price",
    "atm_snapshot",
    "expiry",
    "last_exchange_timestamp",
]

RETURN_HORIZONS = [1, 5, 10, 30]
ACF_LAGS = [1, 2, 5, 10, 20, 30, 60]
EVENT_WINDOW_BEFORE = 60
EVENT_WINDOW_AFTER = 120
EVENT_LIMIT = 50
ROLLING_WINDOW_SECONDS = 300


@dataclass
class DatasetBundle:
    raw: pd.DataFrame
    cleaned: pd.DataFrame
    per_day_missing: pd.DataFrame
    summary: pd.DataFrame
    schema: pd.DataFrame
    frequency: pd.DataFrame


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sensex ATM options data audit and microstructure analysis")
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="Root folder containing date-partitioned parquet data",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "analysis_outputs",
        help="Folder where tables, plots, and the markdown report will be written",
    )
    parser.add_argument(
        "--event-limit",
        type=int,
        default=EVENT_LIMIT,
        help="Number of top positive and negative residual events to plot per side",
    )
    return parser.parse_args()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def discover_dataset_files(data_root: Path) -> dict[str, list[tuple[str, Path]]]:
    datasets = {"index": [], "options": [], "atm_switches": []}
    if not data_root.exists():
        raise FileNotFoundError(f"Data root not found: {data_root}")

    for day_dir in sorted([p for p in data_root.iterdir() if p.is_dir()]):
        for dataset_name in datasets:
            dataset_dir = day_dir / dataset_name
            if not dataset_dir.exists():
                continue
            for file_path in sorted(dataset_dir.glob("*.parquet")):
                datasets[dataset_name].append((day_dir.name, file_path))
    return datasets


def read_parquet_bundle(files: list[tuple[str, Path]]) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for trade_date, file_path in files:
        frame = pd.read_parquet(file_path)
        frame = frame.copy()
        frame["trade_date"] = trade_date
        frame["source_file"] = file_path.name
        frames.append(frame)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def parse_timestamp_series(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce")


def parse_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def infer_side(frame: pd.DataFrame) -> pd.Series:
    if "option_type" in frame.columns:
        side = frame["option_type"].astype(str).str.upper().str.extract(r"(CE|PE)", expand=False)
        return side.fillna("")
    if "contract_symbol" in frame.columns:
        side = frame["contract_symbol"].astype(str).str.upper().str.extract(r"(CE|PE)$", expand=False)
        return side.fillna("")
    return pd.Series([""] * len(frame), index=frame.index)


def instrument_key(frame: pd.DataFrame) -> pd.Series:
    if "contract_symbol" in frame.columns:
        return frame["contract_symbol"].astype(str)
    if "option_type" in frame.columns:
        return frame["option_type"].astype(str)
    return pd.Series(["instrument"] * len(frame), index=frame.index)


def standardize_common_fields(frame: pd.DataFrame, dataset_name: str) -> pd.DataFrame:
    frame = frame.copy()
    if "timestamp" in frame.columns:
        frame["timestamp"] = parse_timestamp_series(frame["timestamp"])
    if "last_exchange_timestamp" in frame.columns:
        frame["last_exchange_timestamp"] = parse_timestamp_series(frame["last_exchange_timestamp"])
    if "atm_snapshot" in frame.columns:
        frame["atm_snapshot"] = parse_numeric(frame["atm_snapshot"])
    if "strike" in frame.columns:
        frame["strike"] = parse_numeric(frame["strike"])
    if "distance_steps" in frame.columns:
        frame["distance_steps"] = parse_numeric(frame["distance_steps"])
    if "index_price" in frame.columns:
        frame["index_price"] = parse_numeric(frame["index_price"])
    if "index_ltp" in frame.columns:
        frame["index_ltp"] = parse_numeric(frame["index_ltp"])

    numeric_candidates = [
        "open",
        "high",
        "low",
        "close",
        "index_ltp",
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
        "old_atm",
        "new_atm",
    ]
    for column in numeric_candidates:
        if column in frame.columns:
            frame[column] = parse_numeric(frame[column])

    if dataset_name == "options":
        frame["side"] = infer_side(frame)
        frame["instrument_key"] = instrument_key(frame)
        if "distance_steps" not in frame.columns:
            frame["distance_steps"] = np.nan
    elif dataset_name == "index":
        if "index_price" not in frame.columns:
            if "index_ltp" in frame.columns:
                frame["index_price"] = frame["index_ltp"]
            elif "close" in frame.columns:
                frame["index_price"] = frame["close"]
            elif "open" in frame.columns:
                frame["index_price"] = frame["open"]
        if "open" in frame.columns and "close" not in frame.columns and "index_ltp" in frame.columns:
            frame["close"] = frame["index_ltp"]
    elif dataset_name == "atm_switches":
        if "index_price" not in frame.columns and "index_ltp" in frame.columns:
            frame["index_price"] = frame["index_ltp"]

    return frame


def make_schema_table(frame: pd.DataFrame, expected_columns: list[str]) -> pd.DataFrame:
    rows = []
    for column in frame.columns:
        series = frame[column]
        rows.append(
            {
                "column": column,
                "dtype": str(series.dtype),
                "nulls": int(series.isna().sum()),
                "null_pct": float(series.isna().mean() * 100.0),
                "non_null_example": series.dropna().iloc[0] if not series.dropna().empty else "",
                "expected": "yes" if column in expected_columns else "extra",
            }
        )
    for column in expected_columns:
        if column not in frame.columns:
            rows.append(
                {
                    "column": column,
                    "dtype": "missing",
                    "nulls": len(frame),
                    "null_pct": 100.0 if len(frame) else 0.0,
                    "non_null_example": "",
                    "expected": "missing",
                }
            )
    schema = pd.DataFrame(rows)
    return schema.sort_values(["expected", "column"]).reset_index(drop=True)


def summarize_frequency(unique_timestamps: pd.Series) -> pd.DataFrame:
    if unique_timestamps.empty or len(unique_timestamps) < 2:
        return pd.DataFrame(
            [
                {
                    "delta_seconds": np.nan,
                    "count": 0,
                    "pct": np.nan,
                }
            ]
        )
    diffs = unique_timestamps.sort_values().diff().dropna()
    diff_seconds = diffs.dt.total_seconds().round(6)
    counts = diff_seconds.value_counts(dropna=False).sort_index()
    frequency = pd.DataFrame(
        {
            "delta_seconds": counts.index.astype(float),
            "count": counts.values.astype(int),
        }
    )
    frequency["pct"] = frequency["count"] / frequency["count"].sum() * 100.0
    return frequency.sort_values(["count", "delta_seconds"], ascending=[False, True]).reset_index(drop=True)


def timestamp_audit(frame: pd.DataFrame, dataset_name: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    if frame.empty:
        empty = pd.DataFrame()
        return empty, empty, empty

    summary_rows = []
    per_day_missing_rows = []
    unique_rows = []

    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp"]).sort_values("timestamp")
        if day_frame.empty:
            continue

        unique_ts = day_frame["timestamp"].dropna().drop_duplicates().sort_values()
        start_ts = unique_ts.iloc[0]
        end_ts = unique_ts.iloc[-1]
        expected_index = pd.date_range(start=start_ts, end=end_ts, freq="1s")
        missing = expected_index.difference(unique_ts)
        duplicate_count = int(len(day_frame) - len(unique_ts))
        raw_duplicate_timestamp_rows = int(len(day_frame) - len(unique_ts))
        diff_frequency = summarize_frequency(unique_ts)
        pct_1s = float((unique_ts.diff().dropna().dt.total_seconds() == 1.0).mean() * 100.0) if len(unique_ts) > 1 else np.nan

        summary_rows.append(
            {
                "dataset": dataset_name,
                "trade_date": trade_date,
                "row_count": int(len(day_frame)),
                "start_timestamp": start_ts,
                "end_timestamp": end_ts,
                "unique_timestamps": int(len(unique_ts)),
                "duplicate_timestamps": duplicate_count,
                "raw_duplicate_timestamp_rows": raw_duplicate_timestamp_rows,
                "missing_timestamps": int(len(missing)),
                "expected_seconds": int(len(expected_index)),
                "coverage_pct": float(len(unique_ts) / len(expected_index) * 100.0) if len(expected_index) else np.nan,
                "pct_1s_intervals": pct_1s,
            }
        )

        if not missing.empty:
            missing_df = pd.DataFrame({"timestamp": missing})
            missing_df["trade_date"] = trade_date
            missing_df["dataset"] = dataset_name
            missing_df["minute_bucket"] = missing_df["timestamp"].dt.floor("min")
            missing_df["second_bucket"] = missing_df["timestamp"].dt.second
            per_day_missing_rows.append(missing_df)

        unique_rows.append(diff_frequency.assign(dataset=dataset_name, trade_date=trade_date))

    summary = pd.DataFrame(summary_rows)
    missing = pd.concat(per_day_missing_rows, ignore_index=True) if per_day_missing_rows else pd.DataFrame()
    frequency = pd.concat(unique_rows, ignore_index=True) if unique_rows else pd.DataFrame()
    return summary, missing, frequency


def null_table(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=["column", "nulls", "null_pct"])
    rows = []
    total = len(frame)
    for column in frame.columns:
        nulls = int(frame[column].isna().sum())
        rows.append({"column": column, "nulls": nulls, "null_pct": float(nulls / total * 100.0) if total else np.nan})
    return pd.DataFrame(rows).sort_values(["nulls", "column"], ascending=[False, True]).reset_index(drop=True)


def value_column_for_index(frame: pd.DataFrame) -> str:
    if "index_price" in frame.columns:
        return "index_price"
    if "index_ltp" in frame.columns:
        return "index_ltp"
    if "close" in frame.columns:
        return "close"
    if "open" in frame.columns:
        return "open"
    raise KeyError("No usable index value column found")


def option_atm_mask(frame: pd.DataFrame) -> pd.Series:
    mask = pd.Series(True, index=frame.index)
    if "distance_steps" in frame.columns and frame["distance_steps"].notna().any():
        mask = mask & (frame["distance_steps"].fillna(9999).astype(float).abs() == 0)
    elif {"strike", "atm_snapshot"}.issubset(frame.columns):
        mask = mask & (frame["strike"].round(0) == frame["atm_snapshot"].round(0))
    return mask


def dedupe_options(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    if "instrument_key" not in frame.columns:
        frame["instrument_key"] = instrument_key(frame)
    sort_cols = [c for c in ["trade_date", "timestamp", "source_file"] if c in frame.columns]
    if sort_cols:
        frame = frame.sort_values(sort_cols)
    return frame.drop_duplicates(subset=["trade_date", "timestamp", "instrument_key"], keep="last")


def dedupe_single_series(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    sort_cols = [c for c in ["trade_date", "timestamp", "source_file"] if c in frame.columns]
    if sort_cols:
        frame = frame.sort_values(sort_cols)
    return frame.drop_duplicates(subset=["trade_date", "timestamp"], keep="last")


def quantile_extremes(series: pd.Series, lower_q: float = 0.01, upper_q: float = 0.99) -> tuple[float, float]:
    clean = series.dropna()
    if clean.empty:
        return np.nan, np.nan
    return float(clean.quantile(lower_q)), float(clean.quantile(upper_q))


def run_length_encoding(series: pd.Series) -> pd.DataFrame:
    clean = series.dropna().reset_index(drop=True)
    if clean.empty:
        return pd.DataFrame(columns=["value", "length", "start_idx", "end_idx"])
    starts = [0]
    values = [clean.iloc[0]]
    lengths = []
    for idx in range(1, len(clean)):
        if clean.iloc[idx] != clean.iloc[idx - 1]:
            lengths.append(idx - starts[-1])
            starts.append(idx)
            values.append(clean.iloc[idx])
    lengths.append(len(clean) - starts[-1])
    return pd.DataFrame(
        {
            "value": values,
            "length": lengths,
            "start_idx": starts,
            "end_idx": [start + length - 1 for start, length in zip(starts, lengths)],
        }
    )


def plot_line(df: pd.DataFrame, x: str, y: str, title: str, output_path: Path, color: str = "tab:blue") -> None:
    fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
    ax.plot(df[x], df[y], color=color, linewidth=1.0)
    ax.set_title(title)
    ax.set_xlabel(x)
    ax.set_ylabel(y)
    ax.grid(True, alpha=0.25)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def plot_hist_kde(series: pd.Series, title: str, output_path: Path, bins: int = 80) -> None:
    clean = series.dropna().astype(float).values
    fig, ax = plt.subplots(figsize=(12, 5), dpi=160)
    ax.hist(clean, bins=bins, density=True, alpha=0.55, color="steelblue", edgecolor="white")
    if clean.size > 3:
        grid = np.linspace(np.nanpercentile(clean, 1), np.nanpercentile(clean, 99), 400)
        sample = clean
        if sample.size > 5000:
            step = max(1, sample.size // 5000)
            sample = sample[::step]
        std = float(np.std(sample, ddof=1)) if sample.size > 1 else 0.0
        bandwidth = max(1e-6, 1.06 * std * (sample.size ** (-1.0 / 5.0))) if std > 0 else max(1e-6, float(np.ptp(sample)) * 0.1)
        diffs = (grid[:, None] - sample[None, :]) / bandwidth
        kde = np.exp(-0.5 * diffs ** 2).sum(axis=1) / (sample.size * bandwidth * math.sqrt(2.0 * math.pi))
        ax.plot(grid, kde, color="darkred", linewidth=1.5)
    ax.set_title(title)
    ax.set_ylabel("Density")
    ax.grid(True, alpha=0.25)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def plot_heatmap(matrix: pd.DataFrame, title: str, output_path: Path, cmap: str = "magma") -> None:
    fig, ax = plt.subplots(figsize=(14, 4.5), dpi=160)
    im = ax.imshow(matrix.values, aspect="auto", cmap=cmap, interpolation="nearest")
    ax.set_title(title)
    ax.set_xlabel(matrix.columns.name or "bucket")
    ax.set_ylabel(matrix.index.name or "date")
    ax.set_xticks(np.linspace(0, max(0, len(matrix.columns) - 1), min(12, len(matrix.columns))).astype(int))
    ax.set_xticklabels([str(matrix.columns[i]) for i in np.linspace(0, max(0, len(matrix.columns) - 1), min(12, len(matrix.columns))).astype(int)], rotation=45, ha="right")
    ax.set_yticks(range(len(matrix.index)))
    ax.set_yticklabels([str(idx) for idx in matrix.index])
    fig.colorbar(im, ax=ax, shrink=0.9)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def plot_scatter(x: pd.Series, y: pd.Series, title: str, output_path: Path, xlabel: str, ylabel: str) -> None:
    fig, ax = plt.subplots(figsize=(6.5, 6.5), dpi=160)
    ax.scatter(x, y, s=6, alpha=0.20, color="navy", edgecolors="none")
    ax.axhline(0.0, color="black", linewidth=0.7, alpha=0.6)
    ax.axvline(0.0, color="black", linewidth=0.7, alpha=0.6)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, alpha=0.2)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def plot_qq(series: pd.Series, title: str, output_path: Path) -> None:
    clean = series.dropna().astype(float).values
    fig, ax = plt.subplots(figsize=(6.5, 6.5), dpi=160)
    if clean.size:
        clean = np.sort(clean)
        n = clean.size
        probs = (np.arange(1, n + 1) - 0.5) / n
        theoretical = np.array([NormalDist().inv_cdf(p) for p in probs])
        ax.scatter(theoretical, clean, s=8, alpha=0.35, color="darkslateblue")
        lim_min = min(theoretical.min(), clean.min())
        lim_max = max(theoretical.max(), clean.max())
        ax.plot([lim_min, lim_max], [lim_min, lim_max], color="darkred", linewidth=1.2)
    ax.set_title(title)
    ax.set_xlabel("Theoretical normal quantiles")
    ax.set_ylabel("Empirical quantiles")
    ax.grid(True, alpha=0.2)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def plot_acf(series: pd.Series, lags: list[int], title: str, output_path: Path) -> pd.DataFrame:
    clean = series.dropna().astype(float)
    rows = []
    n = len(clean)
    for lag in lags:
        value = clean.autocorr(lag=lag) if n > lag + 2 else np.nan
        rows.append({"lag": lag, "autocorrelation": value})
    acf_df = pd.DataFrame(rows)

    fig, ax = plt.subplots(figsize=(10, 4.5), dpi=160)
    ax.bar(acf_df["lag"].astype(str), acf_df["autocorrelation"], color="teal", alpha=0.85)
    if n > 0:
        band = 1.96 / math.sqrt(n)
        ax.axhline(band, color="darkred", linestyle="--", linewidth=1)
        ax.axhline(-band, color="darkred", linestyle="--", linewidth=1)
    ax.axhline(0.0, color="black", linewidth=0.8)
    ax.set_title(title)
    ax.set_xlabel("Lag (seconds)")
    ax.set_ylabel("Autocorrelation")
    ax.grid(True, axis="y", alpha=0.2)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)
    return acf_df


def rolling_beta(option_returns: pd.Series, index_returns: pd.Series, window: int) -> pd.Series:
    cov = option_returns.rolling(window=window, min_periods=max(20, window // 3)).cov(index_returns)
    var = index_returns.rolling(window=window, min_periods=max(20, window // 3)).var()
    return cov / var.replace(0.0, np.nan)


def rolling_corr(option_returns: pd.Series, index_returns: pd.Series, window: int) -> pd.Series:
    return option_returns.rolling(window=window, min_periods=max(20, window // 3)).corr(index_returns)


def return_series_by_day(frame: pd.DataFrame, value_col: str, horizons: list[int]) -> dict[int, pd.Series]:
    series_by_horizon = {h: [] for h in horizons}
    for _, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp", value_col]).sort_values("timestamp")
        price = day_frame.set_index("timestamp")[value_col].astype(float)
        for horizon in horizons:
            ret = price.pct_change(periods=horizon)
            series_by_horizon[horizon].append(ret)
    return {horizon: pd.concat(parts).sort_index() if parts else pd.Series(dtype=float) for horizon, parts in series_by_horizon.items()}


def one_second_returns_by_day(frame: pd.DataFrame, value_col: str) -> pd.Series:
    parts = []
    for _, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp", value_col]).sort_values("timestamp")
        price = day_frame.set_index("timestamp")[value_col].astype(float)
        parts.append(price.pct_change())
    return pd.concat(parts).sort_index() if parts else pd.Series(dtype=float)


def detect_flat_runs(series: pd.Series, min_length: int = 30) -> pd.DataFrame:
    runs = run_length_encoding(series)
    if runs.empty:
        return runs
    return runs[runs["length"] >= min_length].reset_index(drop=True)


def detect_price_issues(frame: pd.DataFrame, side: str) -> pd.DataFrame:
    price_columns = [c for c in ["mid_open", "mid_high", "mid_low", "mid_close", "ltp_close"] if c in frame.columns]
    if not price_columns:
        return pd.DataFrame()

    issues = pd.DataFrame(index=frame.index)
    for column in price_columns:
        issues[f"negative_{column}"] = frame[column] < 0
        issues[f"zero_{column}"] = frame[column] == 0

    if {"mid_low", "mid_high"}.issubset(frame.columns):
        issues["low_gt_high"] = frame["mid_low"] > frame["mid_high"]
    if {"mid_open", "mid_high", "mid_low"}.issubset(frame.columns):
        issues["open_outside_range"] = (frame["mid_open"] > frame["mid_high"]) | (frame["mid_open"] < frame["mid_low"])
    if {"mid_close", "mid_high", "mid_low"}.issubset(frame.columns):
        issues["close_outside_range"] = (frame["mid_close"] > frame["mid_high"]) | (frame["mid_close"] < frame["mid_low"])
    if {"best_bid", "best_ask"}.issubset(frame.columns):
        issues["bid_gt_ask"] = frame["best_bid"] > frame["best_ask"]
    if "spread_avg" in frame.columns:
        issues["negative_spread"] = frame["spread_avg"] < 0

    issue_flags = issues.fillna(False).any(axis=1)
    issue_rows = frame.loc[issue_flags, [c for c in ["timestamp", "trade_date", "instrument_key", "side", "mid_close", "ltp_close", "spread_avg", "tick_count"] if c in frame.columns]].copy()
    issue_rows["issue_count"] = issues.loc[issue_flags].sum(axis=1).astype(int)
    issue_types = issues.loc[issue_flags].apply(
        lambda row: ", ".join(row.index[row.to_numpy(dtype=bool)]),
        axis=1,
    )
    issue_rows["issue_types"] = issue_types.to_numpy()

    price_ref = frame["mid_close"] if "mid_close" in frame.columns else frame[price_columns[0]]
    returns = price_ref.pct_change()
    threshold = returns.abs().quantile(0.995)
    spike_rows = frame.loc[returns.abs() >= threshold, [c for c in ["timestamp", "trade_date", "instrument_key", "side", "mid_close", "ltp_close", "spread_avg", "tick_count"] if c in frame.columns]].copy()
    if not spike_rows.empty:
        spike_rows["issue_count"] = 1
        spike_rows["issue_types"] = f"abs_return_ge_{threshold:.6f}"

    if not issue_rows.empty and not spike_rows.empty:
        combined = pd.concat([issue_rows, spike_rows], ignore_index=True).drop_duplicates()
    elif not issue_rows.empty:
        combined = issue_rows
    else:
        combined = spike_rows
    combined["side_name"] = side
    return combined.reset_index(drop=True)


def time_bucket_profile(frame: pd.DataFrame, value_col: str, bucket: str = "minute") -> pd.DataFrame:
    work = frame.dropna(subset=["timestamp", value_col]).copy()
    if work.empty:
        return pd.DataFrame()
    work["bucket"] = work["timestamp"].dt.floor("min") if bucket == "minute" else work["timestamp"]
    prof = work.groupby("bucket")[value_col].agg(["mean", "median", "std", "count"])
    prof = prof.reset_index()
    return prof


def minute_of_day_profile(frame: pd.DataFrame, value_col: str) -> pd.DataFrame:
    work = frame.dropna(subset=["timestamp", value_col]).copy()
    if work.empty:
        return pd.DataFrame()
    work["minute_of_day"] = work["timestamp"].dt.strftime("%H:%M")
    profile = work.groupby("minute_of_day")[value_col].agg(["mean", "median", "count"]).reset_index()
    profile["sort_key"] = pd.to_datetime(profile["minute_of_day"], format="%H:%M")
    return profile.sort_values("sort_key").drop(columns=["sort_key"]).reset_index(drop=True)


def assemble_day_matrix(frame: pd.DataFrame, value_col: str, agg: str = "count") -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    work = frame.dropna(subset=["timestamp"]).copy()
    work["minute_bucket"] = work["timestamp"].dt.floor("min")
    work["second_of_minute"] = work["timestamp"].dt.second
    if agg == "count":
        minute_counts = work.groupby(["trade_date", "minute_bucket"]).size().reset_index(name="value")
        pivot = minute_counts.pivot(index="trade_date", columns="minute_bucket", values="value").fillna(0)
        return pivot.sort_index(axis=1)
    if agg == "missing_seconds":
        seconds_seen = work.groupby(["trade_date", "minute_bucket"])["second_of_minute"].nunique().reset_index(name="seen")
        seconds_seen["missing"] = 60 - seconds_seen["seen"]
        pivot = seconds_seen.pivot(index="trade_date", columns="minute_bucket", values="missing").fillna(60)
        return pivot.sort_index(axis=1)
    return pd.DataFrame()


def save_dataframe(df: pd.DataFrame, path: Path) -> None:
    ensure_dir(path.parent)
    df.to_csv(path, index=False)


def markdown_table(df: pd.DataFrame, max_rows: int | None = None) -> str:
    if df.empty:
        return "_No rows_"
    work = df.copy()
    if max_rows is not None:
        work = work.head(max_rows)
    columns = list(work.columns)
    lines = ["| " + " | ".join(map(str, columns)) + " |"]
    lines.append("| " + " | ".join(["---"] * len(columns)) + " |")
    for _, row in work.iterrows():
        values = []
        for value in row.tolist():
            if isinstance(value, (pd.Timestamp, datetime)):
                values.append(pd.Timestamp(value).isoformat())
            elif pd.isna(value):
                values.append("")
            else:
                values.append(str(value))
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def write_section(report: list[str], title: str) -> None:
    report.append(f"\n## {title}\n")


def describe_dataset(name: str, frame: pd.DataFrame, expected_columns: list[str], out_dir: Path) -> DatasetBundle:
    frame = standardize_common_fields(frame, name)
    frame = frame.copy()
    if "timestamp" in frame.columns:
        frame = frame.sort_values([c for c in ["trade_date", "timestamp", "source_file"] if c in frame.columns])

    schema = make_schema_table(frame, expected_columns)
    summary, per_day_missing, frequency = timestamp_audit(frame, name)

    if name == "options":
        cleaned = dedupe_options(frame)
    else:
        cleaned = dedupe_single_series(frame)

    cleaned = cleaned.sort_values([c for c in ["trade_date", "timestamp", "source_file"] if c in cleaned.columns]).reset_index(drop=True)

    save_dataframe(schema, out_dir / "tables" / f"{name}_schema.csv")
    save_dataframe(summary, out_dir / "tables" / f"{name}_timestamp_audit.csv")
    if not per_day_missing.empty:
        save_dataframe(per_day_missing, out_dir / "tables" / f"{name}_missing_timestamps.csv")
    if not frequency.empty:
        save_dataframe(frequency, out_dir / "tables" / f"{name}_frequency_distribution.csv")
    save_dataframe(null_table(frame), out_dir / "tables" / f"{name}_nulls.csv")

    return DatasetBundle(raw=frame, cleaned=cleaned, per_day_missing=per_day_missing, summary=summary, schema=schema, frequency=frequency)


def add_schema_section(report: list[str], dataset_name: str, bundle: DatasetBundle, table_paths: dict[str, Path]) -> None:
    write_section(report, f"{dataset_name.upper()} schema and quality summary")
    report.append(markdown_table(bundle.schema, max_rows=40))
    report.append("")
    report.append(markdown_table(bundle.summary))
    report.append("")
    if not bundle.frequency.empty:
        report.append("Frequency distribution (delta seconds):")
        report.append(markdown_table(bundle.frequency.head(15)))
        report.append("")
    report.append(f"Outputs: [{table_paths['schema'].name}]({table_paths['schema'].as_posix()}), [{table_paths['audit'].name}]({table_paths['audit'].as_posix()})")


def plot_phase1_quality(name: str, frame: pd.DataFrame, out_dir: Path) -> list[Path]:
    plots: list[Path] = []
    if frame.empty:
        return plots

    if "timestamp" not in frame.columns:
        return plots

    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp"]).sort_values("timestamp")
        if day_frame.empty:
            continue
        minute_counts = day_frame.set_index("timestamp").resample("1min").size().reset_index(name="records")
        second_counts = day_frame.set_index("timestamp").resample("1s").size().reset_index(name="records")

        minute_path = out_dir / "plots" / "phase1_quality" / f"{name}_{trade_date}_records_per_minute.png"
        second_path = out_dir / "plots" / "phase1_quality" / f"{name}_{trade_date}_records_per_second.png"
        plot_line(minute_counts, "timestamp", "records", f"{name.upper()} records per minute - {trade_date}", minute_path, color="tab:blue")
        plot_line(second_counts, "timestamp", "records", f"{name.upper()} records per second - {trade_date}", second_path, color="tab:orange")
        plots.extend([minute_path, second_path])

    missing = assemble_day_matrix(frame, "timestamp", agg="missing_seconds")
    if not missing.empty:
        heatmap_path = out_dir / "plots" / "phase1_quality" / f"{name}_missing_seconds_heatmap.png"
        plot_heatmap(missing, f"{name.upper()} missing seconds heatmap", heatmap_path, cmap="viridis")
        plots.append(heatmap_path)
    return plots


def phase2_atm_switch_validation(atm_frame: pd.DataFrame, options_frame: pd.DataFrame, out_dir: Path) -> tuple[pd.DataFrame, list[Path], dict[str, object]]:
    if atm_frame.empty:
        return pd.DataFrame(), [], {"can_construct": False}

    frame = atm_frame.copy()
    frame = frame.dropna(subset=["timestamp"]).sort_values([c for c in ["trade_date", "timestamp", "source_file"] if c in frame.columns])
    frame = frame.drop_duplicates(subset=["trade_date", "timestamp", "old_atm", "new_atm"], keep="last")

    frame["switch_size"] = frame["new_atm"] - frame["old_atm"]
    frame["switch_size_abs"] = frame["switch_size"].abs()
    frame["switch_steps"] = frame["switch_size"] / 100.0
    frame["switch_gap_seconds"] = frame.groupby("trade_date")["timestamp"].diff().dt.total_seconds()
    frame["duplicate_timestamp"] = frame.duplicated(subset=["trade_date", "timestamp"], keep=False)
    frame["duplicate_pair"] = frame.duplicated(subset=["trade_date", "timestamp", "old_atm", "new_atm"], keep=False)
    frame["non_100_multiple"] = (frame["switch_size_abs"] % 100.0).fillna(0) != 0

    transitions = frame.groupby("switch_size").size().reset_index(name="count").sort_values(["count", "switch_size"], ascending=[False, True])
    abs_transitions = frame.groupby("switch_size_abs").size().reset_index(name="count").sort_values(["count", "switch_size_abs"], ascending=[False, True])

    summary = pd.DataFrame(
        [
            {"metric": "rows", "value": int(len(frame))},
            {"metric": "unique_timestamps", "value": int(frame["timestamp"].drop_duplicates().shape[0])},
            {"metric": "duplicate_timestamps", "value": int(frame.duplicated(subset=["trade_date", "timestamp"]).sum())},
            {"metric": "duplicate_switch_pairs", "value": int(frame.duplicated(subset=["trade_date", "timestamp", "old_atm", "new_atm"]).sum())},
            {"metric": "non_100_multiple_transitions", "value": int(frame["non_100_multiple"].sum())},
            {"metric": "number_of_switches", "value": int((frame["switch_size"] != 0).sum())},
            {"metric": "median_gap_seconds", "value": float(frame["switch_gap_seconds"].median(skipna=True))},
            {"metric": "mean_gap_seconds", "value": float(frame["switch_gap_seconds"].mean(skipna=True))},
            {"metric": "median_abs_transition", "value": float(frame["switch_size_abs"].median(skipna=True))},
            {"metric": "max_abs_transition", "value": float(frame["switch_size_abs"].max(skipna=True))},
        ]
    )

    plots: list[Path] = []
    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.sort_values("timestamp")
        if day_frame.empty:
            continue
        strike_path = out_dir / "plots" / "phase2_atm" / f"atm_strike_{trade_date}.png"
        event_path = out_dir / "plots" / "phase2_atm" / f"atm_switches_{trade_date}.png"

        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        ax.step(day_frame["timestamp"], day_frame["new_atm"], where="post", color="tab:blue", linewidth=1.2)
        ax.scatter(day_frame["timestamp"], day_frame["new_atm"], s=12, color="darkred", alpha=0.6)
        ax.set_title(f"ATM strike over time - {trade_date}")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("ATM strike")
        ax.grid(True, alpha=0.25)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(strike_path, bbox_inches="tight")
        plt.close(fig)

        fig, ax = plt.subplots(figsize=(14, 4.5), dpi=160)
        ax.vlines(day_frame["timestamp"], 0, 1, color="darkorange", alpha=0.8, linewidth=1.0)
        ax.set_ylim(0, 1)
        ax.set_yticks([])
        ax.set_title(f"ATM switch events - {trade_date}")
        ax.set_xlabel("timestamp")
        ax.grid(True, axis="x", alpha=0.2)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(event_path, bbox_inches="tight")
        plt.close(fig)
        plots.extend([strike_path, event_path])

    continuous_check = construct_continuous_atm_series(frame)
    aligned = compare_constructed_atm_to_options(continuous_check, options_frame)
    summary = pd.concat(
        [
            summary,
            pd.DataFrame(
                [
                    {"metric": "continuous_series_coverage_pct", "value": float(aligned.get("coverage_pct", np.nan))},
                    {"metric": "continuous_series_match_pct", "value": float(aligned.get("match_pct", np.nan))},
                    {"metric": "continuous_series_missing_pct", "value": float(aligned.get("missing_pct", np.nan))},
                ]
            ),
        ],
        ignore_index=True,
    )

    can_construct = bool(aligned.get("coverage_pct", 0.0) >= 80.0 and aligned.get("match_pct", 0.0) >= 95.0)
    details = {
        "can_construct": can_construct,
        "construction": aligned,
        "transitions": transitions,
        "abs_transitions": abs_transitions,
    }
    save_dataframe(frame, out_dir / "tables" / "atm_switches_cleaned.csv")
    save_dataframe(summary, out_dir / "tables" / "atm_switch_summary.csv")
    save_dataframe(transitions, out_dir / "tables" / "atm_switch_transition_counts.csv")
    save_dataframe(abs_transitions, out_dir / "tables" / "atm_switch_transition_abs_counts.csv")
    return summary, plots, details


def construct_continuous_atm_series(atm_frame: pd.DataFrame) -> pd.DataFrame:
    if atm_frame.empty or "timestamp" not in atm_frame.columns:
        return pd.DataFrame()
    rows = []
    for trade_date, day_frame in atm_frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp", "new_atm"]).sort_values("timestamp")
        if day_frame.empty:
            continue
        first_atm = day_frame["old_atm"].dropna().iloc[0] if day_frame["old_atm"].notna().any() else day_frame["new_atm"].dropna().iloc[0]
        start_ts = day_frame["timestamp"].min()
        end_ts = day_frame["timestamp"].max()
        grid = pd.DataFrame({"timestamp": pd.date_range(start=start_ts, end=end_ts, freq="1s")})
        grid["trade_date"] = trade_date
        merged = pd.merge_asof(grid.sort_values("timestamp"), day_frame[["timestamp", "new_atm"]].sort_values("timestamp"), on="timestamp", direction="backward")
        merged["new_atm"] = merged["new_atm"].fillna(first_atm)
        rows.append(merged)
    if not rows:
        return pd.DataFrame()
    return pd.concat(rows, ignore_index=True)


def compare_constructed_atm_to_options(atm_series: pd.DataFrame, options_frame: pd.DataFrame) -> dict[str, float]:
    if atm_series.empty or options_frame.empty:
        return {"coverage_pct": np.nan, "match_pct": np.nan, "missing_pct": np.nan}
    options = options_frame.copy()
    options = options.dropna(subset=["timestamp"])
    if "atm_snapshot" not in options.columns:
        return {"coverage_pct": np.nan, "match_pct": np.nan, "missing_pct": np.nan}
    options = options.sort_values([c for c in ["trade_date", "timestamp", "source_file"] if c in options.columns])
    options = options.drop_duplicates(subset=["trade_date", "timestamp"], keep="last")
    merged = options[[c for c in ["trade_date", "timestamp", "atm_snapshot"] if c in options.columns]].merge(
        atm_series[[c for c in ["trade_date", "timestamp", "new_atm"] if c in atm_series.columns]],
        on=["trade_date", "timestamp"],
        how="left",
    )
    coverage = float(merged["new_atm"].notna().mean() * 100.0) if not merged.empty else np.nan
    match = float((merged["atm_snapshot"].round(0) == merged["new_atm"].round(0)).mean() * 100.0) if merged["new_atm"].notna().any() else np.nan
    missing = float(merged["new_atm"].isna().mean() * 100.0) if not merged.empty else np.nan
    return {"coverage_pct": coverage, "match_pct": match, "missing_pct": missing}


def align_option_index_returns(options_frame: pd.DataFrame, index_frame: pd.DataFrame, side: str) -> pd.DataFrame:
    option_work = options_frame.copy()
    index_work = index_frame.copy()

    if "side" in option_work.columns:
        option_work = option_work[option_work["side"].str.upper() == side.upper()]
    else:
        option_work = option_work[infer_side(option_work).str.upper() == side.upper()]

    option_work = option_work.loc[option_atm_mask(option_work)].copy()
    option_work = dedupe_single_series(option_work)

    option_work = option_work.dropna(subset=["timestamp", "mid_close"]).sort_values([c for c in ["trade_date", "timestamp"] if c in option_work.columns])
    index_work = index_work.dropna(subset=["timestamp"]).sort_values([c for c in ["trade_date", "timestamp"] if c in index_work.columns])

    option_value = option_work[[c for c in ["trade_date", "timestamp", "mid_close", "spread_avg", "tick_count", "best_bid_qty", "best_ask_qty"] if c in option_work.columns]].copy()
    index_value_name = value_column_for_index(index_work)
    index_value = index_work[[c for c in ["trade_date", "timestamp", index_value_name] if c in index_work.columns]].copy()

    aligned_parts = []
    for trade_date in sorted(set(option_value["trade_date"]).intersection(index_value["trade_date"])):
        opt_day = option_value[option_value["trade_date"] == trade_date].sort_values("timestamp")
        idx_day = index_value[index_value["trade_date"] == trade_date].sort_values("timestamp")
        merged = opt_day.merge(idx_day, on=["trade_date", "timestamp"], how="inner", suffixes=("_option", "_index"))
        if merged.empty:
            continue
        merged = merged.rename(columns={index_value_name: "index_price"})
        merged["option_return_1s"] = merged["mid_close"].pct_change()
        merged["index_return_1s"] = merged["index_price"].pct_change()
        aligned_parts.append(merged)

    if not aligned_parts:
        return pd.DataFrame()
    return pd.concat(aligned_parts, ignore_index=True)


def summarize_returns(series: pd.Series) -> pd.DataFrame:
    clean = series.dropna().astype(float)
    if clean.empty:
        return pd.DataFrame(columns=["mean", "median", "std", "skew", "kurtosis", "min", "max"])
    return pd.DataFrame(
        [
            {
                "mean": float(clean.mean()),
                "median": float(clean.median()),
                "std": float(clean.std(ddof=1)),
                "skew": float(clean.skew()),
                "kurtosis": float(clean.kurtosis()),
                "min": float(clean.min()),
                "max": float(clean.max()),
            }
        ]
    )


def phase3_price_sanity(side_frame: pd.DataFrame, side: str, out_dir: Path) -> tuple[pd.DataFrame, list[Path], pd.DataFrame]:
    frame = side_frame.copy()
    price_cols = [c for c in ["mid_open", "mid_high", "mid_low", "mid_close", "ltp_close"] if c in frame.columns]
    issue_rows = detect_price_issues(frame, side)

    price_ref = frame["mid_close"] if "mid_close" in frame.columns else frame[price_cols[0]]
    flat_runs = []
    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_series = day_frame.sort_values("timestamp")["mid_close" if "mid_close" in day_frame.columns else price_cols[0]]
        flat = detect_flat_runs(day_series, min_length=30)
        if not flat.empty:
            flat["trade_date"] = trade_date
            flat_runs.append(flat)
    flat_df = pd.concat(flat_runs, ignore_index=True) if flat_runs else pd.DataFrame(columns=["value", "length", "start_idx", "end_idx", "trade_date"])

    plots = []
    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.dropna(subset=["timestamp", "mid_close"]).sort_values("timestamp")
        if day_frame.empty:
            continue
        plot_path = out_dir / "plots" / "phase3_price_sanity" / f"{side.lower()}_price_{trade_date}.png"
        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        ax.plot(day_frame["timestamp"], day_frame["mid_close"], label="mid_close", color="tab:blue", linewidth=1.0)
        if "ltp_close" in day_frame.columns:
            ax.plot(day_frame["timestamp"], day_frame["ltp_close"], label="ltp_close", color="tab:orange", linewidth=0.8, alpha=0.8)
        if not issue_rows.empty:
            issue_day = issue_rows[issue_rows["trade_date"] == trade_date]
            if not issue_day.empty:
                ax.scatter(issue_day["timestamp"], issue_day.get("mid_close", pd.Series(dtype=float)), color="darkred", s=18, alpha=0.9, label="flagged issue")
        ax.set_title(f"{side} ATM option price sanity check - {trade_date}")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("price")
        ax.grid(True, alpha=0.25)
        ax.legend(loc="best")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(plot_path, bbox_inches="tight")
        plt.close(fig)
        plots.append(plot_path)

    save_dataframe(issue_rows, out_dir / "tables" / f"{side.lower()}_price_issues.csv")
    save_dataframe(flat_df, out_dir / "tables" / f"{side.lower()}_flat_runs.csv")
    summary = pd.DataFrame(
        [
            {"metric": "rows", "value": int(len(frame))},
            {"metric": "issue_rows", "value": int(len(issue_rows))},
            {"metric": "negative_price_rows", "value": int((frame[price_cols].fillna(np.inf) < 0).any(axis=1).sum()) if price_cols else 0},
            {"metric": "flat_runs_ge_30s", "value": int(len(flat_df))},
            {"metric": "max_flat_run_length", "value": float(flat_df["length"].max()) if not flat_df.empty else np.nan},
            {"metric": "spike_threshold_abs_return_99p5", "value": float((price_ref.pct_change().abs().quantile(0.995))) if len(price_ref.dropna()) else np.nan},
        ]
    )
    save_dataframe(summary, out_dir / "tables" / f"{side.lower()}_price_sanity_summary.csv")
    return summary, plots, issue_rows


def phase4_spread_analysis(side_frame: pd.DataFrame, side: str, out_dir: Path) -> tuple[pd.DataFrame, list[Path], pd.DataFrame]:
    if "spread_avg" not in side_frame.columns:
        return pd.DataFrame(), [], pd.DataFrame()
    frame = side_frame.dropna(subset=["spread_avg"]).copy()
    stats = pd.DataFrame(
        [
            {
                "mean": float(frame["spread_avg"].mean()),
                "median": float(frame["spread_avg"].median()),
                "std": float(frame["spread_avg"].std(ddof=1)),
                "p5": float(frame["spread_avg"].quantile(0.05)),
                "p25": float(frame["spread_avg"].quantile(0.25)),
                "p75": float(frame["spread_avg"].quantile(0.75)),
                "p95": float(frame["spread_avg"].quantile(0.95)),
                "max": float(frame["spread_avg"].max()),
            }
        ]
    )

    plots = []
    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.sort_values("timestamp")
        if day_frame.empty:
            continue
        ts_plot = out_dir / "plots" / "phase4_spread" / f"{side.lower()}_spread_time_{trade_date}.png"
        hist_plot = out_dir / "plots" / "phase4_spread" / f"{side.lower()}_spread_hist_{trade_date}.png"
        plot_line(day_frame, "timestamp", "spread_avg", f"{side} spread over time - {trade_date}", ts_plot, color="tab:green")
        plot_hist_kde(day_frame["spread_avg"], f"{side} spread distribution - {trade_date}", hist_plot)
        plots.extend([ts_plot, hist_plot])

    minute_profile = minute_of_day_profile(frame, "spread_avg")
    if not minute_profile.empty:
        profile_path = out_dir / "tables" / f"{side.lower()}_spread_minute_profile.csv"
        save_dataframe(minute_profile, profile_path)

    extreme_threshold = frame["spread_avg"].quantile(0.95)
    extreme = frame[frame["spread_avg"] >= extreme_threshold].copy()
    save_dataframe(extreme, out_dir / "tables" / f"{side.lower()}_spread_extremes.csv")
    save_dataframe(stats, out_dir / "tables" / f"{side.lower()}_spread_stats.csv")
    return stats, plots, extreme


def phase5_liquidity_analysis(side_frame: pd.DataFrame, side: str, out_dir: Path) -> tuple[pd.DataFrame, list[Path]]:
    frame = side_frame.copy()
    liquidity_cols = [c for c in ["tick_count", "best_bid_qty", "best_ask_qty"] if c in frame.columns]
    if not liquidity_cols:
        return pd.DataFrame(), []

    rows = []
    for column in liquidity_cols:
        clean = frame[column].dropna().astype(float)
        rows.append(
            {
                "field": column,
                "mean": float(clean.mean()),
                "median": float(clean.median()),
                "std": float(clean.std(ddof=1)),
                "p5": float(clean.quantile(0.05)),
                "p25": float(clean.quantile(0.25)),
                "p75": float(clean.quantile(0.75)),
                "p95": float(clean.quantile(0.95)),
                "max": float(clean.max()),
            }
        )
    summary = pd.DataFrame(rows)

    plots = []
    for trade_date, day_frame in frame.groupby("trade_date", sort=True):
        day_frame = day_frame.sort_values("timestamp")
        if day_frame.empty:
            continue
        ts_path = out_dir / "plots" / "phase5_liquidity" / f"{side.lower()}_liquidity_time_{trade_date}.png"
        hist_path = out_dir / "plots" / "phase5_liquidity" / f"{side.lower()}_liquidity_hist_{trade_date}.png"
        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        if "tick_count" in day_frame.columns:
            ax.plot(day_frame["timestamp"], day_frame["tick_count"], label="tick_count", color="tab:blue", linewidth=0.9)
        if "best_bid_qty" in day_frame.columns:
            ax.plot(day_frame["timestamp"], day_frame["best_bid_qty"], label="best_bid_qty", color="tab:green", linewidth=0.9, alpha=0.85)
        if "best_ask_qty" in day_frame.columns:
            ax.plot(day_frame["timestamp"], day_frame["best_ask_qty"], label="best_ask_qty", color="tab:orange", linewidth=0.9, alpha=0.85)
        ax.set_title(f"{side} liquidity through time - {trade_date}")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("count / quantity")
        ax.grid(True, alpha=0.25)
        ax.legend(loc="best")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(ts_path, bbox_inches="tight")
        plt.close(fig)

        fig, axes = plt.subplots(1, len(liquidity_cols), figsize=(5 * len(liquidity_cols), 4.2), dpi=160)
        if len(liquidity_cols) == 1:
            axes = [axes]
        for ax, column in zip(axes, liquidity_cols):
            ax.hist(day_frame[column].dropna().astype(float), bins=60, color="slateblue", alpha=0.75, edgecolor="white")
            ax.set_title(column)
            ax.grid(True, alpha=0.2)
        fig.suptitle(f"{side} liquidity distribution - {trade_date}")
        fig.tight_layout()
        fig.savefig(hist_path, bbox_inches="tight")
        plt.close(fig)
        plots.extend([ts_path, hist_path])

    intraday_rows = []
    work = frame.dropna(subset=["timestamp"]).copy()
    if not work.empty:
        work["minute_of_day"] = work["timestamp"].dt.strftime("%H:%M")
        grouped = work.groupby("minute_of_day")
        for minute, minute_frame in grouped:
            entry = {"minute_of_day": minute}
            for column in liquidity_cols:
                entry[f"{column}_mean"] = float(minute_frame[column].mean())
                entry[f"{column}_median"] = float(minute_frame[column].median())
            intraday_rows.append(entry)
    intraday = pd.DataFrame(intraday_rows)
    if not intraday.empty:
        intraday["sort_key"] = pd.to_datetime(intraday["minute_of_day"], format="%H:%M")
        intraday = intraday.sort_values("sort_key").drop(columns=["sort_key"]).reset_index(drop=True)
    save_dataframe(summary, out_dir / "tables" / f"{side.lower()}_liquidity_stats.csv")
    save_dataframe(intraday, out_dir / "tables" / f"{side.lower()}_liquidity_intraday_profile.csv")
    return summary, plots


def phase6_return_distribution_analysis(side_frame: pd.DataFrame, side: str, out_dir: Path) -> tuple[pd.DataFrame, list[Path], dict[int, pd.Series]]:
    if "mid_close" not in side_frame.columns:
        return pd.DataFrame(), [], {}

    returns_by_horizon = return_series_by_day(side_frame, "mid_close", RETURN_HORIZONS)
    summary_rows = []
    plots = []
    for horizon, series in returns_by_horizon.items():
        stats = summarize_returns(series)
        if stats.empty:
            continue
        row = stats.iloc[0].to_dict()
        row["horizon_seconds"] = horizon
        summary_rows.append(row)
        hist_path = out_dir / "plots" / "phase6_returns" / f"{side.lower()}_return_hist_{horizon}s.png"
        qq_path = out_dir / "plots" / "phase6_returns" / f"{side.lower()}_return_qq_{horizon}s.png"
        plot_hist_kde(series, f"{side} {horizon}-second returns", hist_path)
        plot_qq(series, f"{side} {horizon}-second return QQ plot", qq_path)
        plots.extend([hist_path, qq_path])
    summary = pd.DataFrame(summary_rows)
    save_dataframe(summary, out_dir / "tables" / f"{side.lower()}_return_distribution_summary.csv")
    return summary, plots, returns_by_horizon


def phase7_autocorrelation_analysis(side_frame: pd.DataFrame, side: str, out_dir: Path) -> tuple[pd.DataFrame, list[Path], pd.Series]:
    if "mid_close" not in side_frame.columns:
        return pd.DataFrame(), [], pd.Series(dtype=float)
    returns = one_second_returns_by_day(side_frame, "mid_close")
    acf_path = out_dir / "plots" / "phase7_acf" / f"{side.lower()}_acf.png"
    acf_df = plot_acf(returns, ACF_LAGS, f"{side} return autocorrelation", acf_path)
    save_dataframe(acf_df, out_dir / "tables" / f"{side.lower()}_autocorrelation.csv")
    return acf_df, [acf_path], returns


def phase8_option_index_relationship(options_frame: pd.DataFrame, index_frame: pd.DataFrame, out_dir: Path) -> tuple[pd.DataFrame, list[Path], pd.DataFrame]:
    ce_aligned = align_option_index_returns(options_frame, index_frame, "CE")
    pe_aligned = align_option_index_returns(options_frame, index_frame, "PE")
    aligned = pd.concat([ce_aligned.assign(side="CE"), pe_aligned.assign(side="PE")], ignore_index=True)
    if aligned.empty:
        return pd.DataFrame(), [], pd.DataFrame()

    plots = []
    summary_rows = []
    for side, side_frame in aligned.groupby("side", sort=True):
        side_frame = side_frame.dropna(subset=["option_return_1s", "index_return_1s"]).copy()
        if side_frame.empty:
            continue
        corr = float(side_frame["option_return_1s"].corr(side_frame["index_return_1s"]))
        beta = float(side_frame["option_return_1s"].cov(side_frame["index_return_1s"]) / side_frame["index_return_1s"].var()) if side_frame["index_return_1s"].var() not in (0.0, np.nan) else np.nan
        summary_rows.append({"side": side, "correlation": corr, "beta": beta, "rows": int(len(side_frame))})
        scatter_path = out_dir / "plots" / "phase8_relationship" / f"{side.lower()}_scatter.png"
        corr_path = out_dir / "plots" / "phase8_relationship" / f"{side.lower()}_rolling_corr.png"
        beta_path = out_dir / "plots" / "phase8_relationship" / f"{side.lower()}_rolling_beta.png"
        plot_scatter(side_frame["index_return_1s"], side_frame["option_return_1s"], f"{side} option vs index returns", scatter_path, "Index return", "Option return")
        rolling_corr_series = rolling_corr(side_frame["option_return_1s"], side_frame["index_return_1s"], ROLLING_WINDOW_SECONDS)
        rolling_beta_series = rolling_beta(side_frame["option_return_1s"], side_frame["index_return_1s"], ROLLING_WINDOW_SECONDS)
        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        ax.plot(side_frame["timestamp"], rolling_corr_series, color="tab:purple", linewidth=1.0)
        ax.axhline(0.0, color="black", linewidth=0.8)
        ax.set_title(f"{side} rolling correlation ({ROLLING_WINDOW_SECONDS}s)")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("correlation")
        ax.grid(True, alpha=0.25)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(corr_path, bbox_inches="tight")
        plt.close(fig)

        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        ax.plot(side_frame["timestamp"], rolling_beta_series, color="tab:green", linewidth=1.0)
        ax.axhline(0.0, color="black", linewidth=0.8)
        ax.set_title(f"{side} rolling beta ({ROLLING_WINDOW_SECONDS}s)")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("beta")
        ax.grid(True, alpha=0.25)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(beta_path, bbox_inches="tight")
        plt.close(fig)
        plots.extend([scatter_path, corr_path, beta_path])

    summary = pd.DataFrame(summary_rows)
    save_dataframe(summary, out_dir / "tables" / "option_index_relationship_summary.csv")
    save_dataframe(aligned, out_dir / "tables" / "option_index_aligned_returns.csv")
    return summary, plots, aligned


def phase9_residual_analysis(aligned_returns: pd.DataFrame, out_dir: Path) -> tuple[pd.DataFrame, list[Path], dict[str, pd.DataFrame]]:
    if aligned_returns.empty:
        return pd.DataFrame(), [], {}
    work = aligned_returns.copy()
    work["residual"] = work["option_return_1s"] - 0.5 * work["index_return_1s"]
    work["abs_residual"] = work["residual"].abs()

    summary = pd.DataFrame(
        [
            {
                "mean": float(work["residual"].mean()),
                "median": float(work["residual"].median()),
                "std": float(work["residual"].std(ddof=1)),
                "skew": float(work["residual"].skew()),
                "kurtosis": float(work["residual"].kurtosis()),
                "min": float(work["residual"].min()),
                "max": float(work["residual"].max()),
            }
        ]
    )

    plots = []
    by_side = {}
    for side, side_frame in work.groupby("side", sort=True):
        residual_hist = out_dir / "plots" / "phase9_residuals" / f"{side.lower()}_residual_hist.png"
        residual_ts = out_dir / "plots" / "phase9_residuals" / f"{side.lower()}_residual_time.png"
        plot_hist_kde(side_frame["residual"], f"{side} residual distribution", residual_hist)
        fig, ax = plt.subplots(figsize=(14, 5), dpi=160)
        ax.plot(side_frame["timestamp"], side_frame["residual"], color="tab:red", linewidth=0.9)
        ax.axhline(0.0, color="black", linewidth=0.8)
        ax.set_title(f"{side} residual time series")
        ax.set_xlabel("timestamp")
        ax.set_ylabel("residual")
        ax.grid(True, alpha=0.25)
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(residual_ts, bbox_inches="tight")
        plt.close(fig)
        plots.extend([residual_hist, residual_ts])
        by_side[side] = side_frame

    top_pos = work.nlargest(50, "residual").copy()
    top_neg = work.nsmallest(50, "residual").copy()
    save_dataframe(top_pos, out_dir / "tables" / "top_positive_residuals.csv")
    save_dataframe(top_neg, out_dir / "tables" / "top_negative_residuals.csv")
    save_dataframe(summary, out_dir / "tables" / "residual_summary.csv")
    return summary, plots, by_side


def event_window_plot(event_row: pd.Series, side_frame: pd.DataFrame, side: str, rank_label: str, out_dir: Path) -> Path | None:
    event_ts = event_row["timestamp"]
    trade_date = event_row["trade_date"]
    day_frame = side_frame[side_frame["trade_date"] == trade_date].sort_values("timestamp").copy()
    if day_frame.empty:
        return None
    window_start = event_ts - pd.Timedelta(seconds=EVENT_WINDOW_BEFORE)
    window_end = event_ts + pd.Timedelta(seconds=EVENT_WINDOW_AFTER)
    window = day_frame[(day_frame["timestamp"] >= window_start) & (day_frame["timestamp"] <= window_end)].copy()
    if window.empty:
        return None

    fig, axes = plt.subplots(5, 1, figsize=(14, 12), dpi=160, sharex=True)
    axes[0].plot(window["timestamp"], window["mid_close"], color="tab:blue", linewidth=1.0)
    axes[0].axvline(event_ts, color="darkred", linestyle="--", linewidth=1.2)
    axes[0].set_ylabel("Option price")
    axes[0].set_title(f"{side} {rank_label} residual event - {trade_date} {event_ts}")
    axes[0].grid(True, alpha=0.2)

    axes[1].plot(window["timestamp"], window["residual"], color="tab:red", linewidth=1.0)
    axes[1].axvline(event_ts, color="darkred", linestyle="--", linewidth=1.2)
    axes[1].axhline(0.0, color="black", linewidth=0.8)
    axes[1].set_ylabel("Residual")
    axes[1].grid(True, alpha=0.2)

    axes[2].plot(window["timestamp"], window["index_price"], color="tab:green", linewidth=1.0)
    axes[2].axvline(event_ts, color="darkred", linestyle="--", linewidth=1.2)
    axes[2].set_ylabel("Index")
    axes[2].grid(True, alpha=0.2)

    if "spread_avg" in window.columns:
        axes[3].plot(window["timestamp"], window["spread_avg"], color="tab:orange", linewidth=1.0)
        axes[3].axvline(event_ts, color="darkred", linestyle="--", linewidth=1.2)
        axes[3].set_ylabel("Spread")
        axes[3].grid(True, alpha=0.2)

    if "tick_count" in window.columns:
        axes[4].plot(window["timestamp"], window["tick_count"], color="tab:purple", linewidth=1.0)
        axes[4].axvline(event_ts, color="darkred", linestyle="--", linewidth=1.2)
        axes[4].set_ylabel("Ticks")
        axes[4].grid(True, alpha=0.2)

    axes[-1].set_xlabel("timestamp")
    fig.autofmt_xdate()
    fig.tight_layout()
    event_dir = ensure_dir(out_dir / "plots" / "phase10_events" / side.lower())
    file_name = f"{rank_label.lower()}_{pd.Timestamp(event_ts).strftime('%Y%m%d_%H%M%S')}.png"
    output_path = event_dir / file_name
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)
    return output_path


def phase10_event_exploration(residual_frames: dict[str, pd.DataFrame], out_dir: Path, event_limit: int) -> tuple[pd.DataFrame, list[Path]]:
    rows = []
    plots = []
    for side, frame in residual_frames.items():
        if frame.empty:
            continue
        top_negative = frame.nsmallest(event_limit, "residual").copy()
        top_positive = frame.nlargest(event_limit, "residual").copy()
        save_dataframe(top_negative, out_dir / "tables" / f"{side.lower()}_top_negative_events.csv")
        save_dataframe(top_positive, out_dir / "tables" / f"{side.lower()}_top_positive_events.csv")

        for rank_label, events in [("negative", top_negative), ("positive", top_positive)]:
            for _, event_row in events.iterrows():
                event_row = event_row.copy()
                event_row["side"] = side
                event_row["rank_label"] = rank_label
                rows.append(event_row[[c for c in event_row.index if c in {"side", "timestamp", "trade_date", "residual", "option_return_1s", "index_return_1s", "mid_close", "index_price", "spread_avg", "tick_count", "rank_label"}]].to_dict())
                plot_path = event_window_plot(event_row, frame, side, rank_label, out_dir)
                if plot_path is not None:
                    plots.append(plot_path)

    event_summary = pd.DataFrame(rows)
    save_dataframe(event_summary, out_dir / "tables" / "event_exploration_summary.csv")
    return event_summary, plots


def best_figure_link(path: Path, report_root: Path) -> str:
    try:
        return path.relative_to(report_root).as_posix()
    except ValueError:
        return path.as_posix()


def build_report(
    report_root: Path,
    datasets: dict[str, DatasetBundle],
    phase_outputs: dict[str, object],
    output_dir: Path,
) -> Path:
    report: list[str] = []
    report.append("# Sensex data audit and microstructure analysis\n")
    report.append("This report audits the collected 1-second ATM option, index, and ATM switch data. It does not build or optimize a trading strategy and does not perform a backtest. The focus is data reliability, market microstructure, and whether short-horizon snapback behavior is visible or falsified by the evidence.\n")

    write_section(report, "Data schema")
    for dataset_name, bundle in datasets.items():
        report.append(f"### {dataset_name.upper()}\n")
        report.append(markdown_table(bundle.schema, max_rows=30))
        report.append("")
        report.append(markdown_table(bundle.summary))
        report.append("")

    write_section(report, "Phase 1 - data quality audit")
    report.append("Phase-1 figures are written under `analysis_outputs/plots/phase1_quality/` and include records-per-minute, records-per-second, and missing-timestamp heatmaps for each dataset.")
    report.append("")
    for dataset_name in ["index", "options", "atm_switches"]:
        bundle = datasets[dataset_name]
        report.append(f"### {dataset_name.upper()}\n")
        report.append(markdown_table(bundle.summary))
        report.append("")
        if not bundle.frequency.empty:
            report.append("Observed frequency distribution (delta seconds):")
            report.append(markdown_table(bundle.frequency.head(10)))
            report.append("")
        report.append(f"Schema table: [{dataset_name}_schema.csv](tables/{dataset_name}_schema.csv)")
        report.append(f"Null table: [ {dataset_name}_nulls.csv ](tables/{dataset_name}_nulls.csv)")
        report.append("")

    write_section(report, "Phase 2 - ATM switch validation")
    atm_phase = phase_outputs["atm"]
    report.append(markdown_table(atm_phase["summary"]))
    report.append("")
    report.append(f"Continuous ATM series can be constructed: **{atm_phase['details'].get('can_construct', False)}**")
    report.append("")
    report.append("Transition counts:")
    report.append(markdown_table(atm_phase["details"]["transitions"].head(20)))
    report.append("")
    report.append("Absolute transition counts:")
    report.append(markdown_table(atm_phase["details"]["abs_transitions"].head(20)))
    report.append("")

    write_section(report, "Phase 3 - option price sanity check")
    for side in ["CE", "PE"]:
        report.append(f"### {side}\n")
        report.append(markdown_table(phase_outputs["price_sanity"][side]["summary"]))
        report.append("")
        report.append(markdown_table(phase_outputs["price_sanity"][side]["issues"].head(20)))
        report.append("")

    write_section(report, "Phase 4 - spread analysis")
    for side in ["CE", "PE"]:
        report.append(f"### {side}\n")
        report.append(markdown_table(phase_outputs["spread"][side]["stats"]))
        report.append("")

    write_section(report, "Phase 5 - liquidity analysis")
    for side in ["CE", "PE"]:
        report.append(f"### {side}\n")
        report.append(markdown_table(phase_outputs["liquidity"][side]["summary"]))
        report.append("")

    write_section(report, "Phase 6 - return distribution analysis")
    for side in ["CE", "PE"]:
        report.append(f"### {side}\n")
        report.append(markdown_table(phase_outputs["returns"][side]["summary"]))
        report.append("")

    write_section(report, "Phase 7 - autocorrelation analysis")
    for side in ["CE", "PE"]:
        report.append(f"### {side}\n")
        report.append(markdown_table(phase_outputs["acf"][side]["acf"]))
        report.append("")

    write_section(report, "Phase 8 - option vs index relationship")
    report.append(markdown_table(phase_outputs["relationship"]["summary"]))
    report.append("")

    write_section(report, "Phase 9 - residual analysis")
    report.append(markdown_table(phase_outputs["residual"]["summary"]))
    report.append("")
    report.append("Top positive residuals:")
    report.append(markdown_table(phase_outputs["residual"]["top_positive"].head(10)))
    report.append("")
    report.append("Top negative residuals:")
    report.append(markdown_table(phase_outputs["residual"]["top_negative"].head(10)))
    report.append("")

    write_section(report, "Phase 10 - event exploration")
    report.append(markdown_table(phase_outputs["events"]["summary"].head(20)))
    report.append("")
    report.append("Selected outputs include per-event before/after plots for the top positive and negative residual events in each side folder under plots/phase10_events.")
    report.append("")

    conclusion = [
        "## Final findings\n",
        "Use the tables and plots above to judge whether the collection is trustworthy enough for downstream research. The report is intentionally skeptical: it highlights missing seconds, duplicate timestamps, ATM switch discontinuities, spread regime shifts, liquidity instability, and any sign of residual mean reversion or snapback. The answer to whether snapback exists should be based on the sign and persistence of autocorrelation, the shape of the residual distribution, and whether extreme residual shocks tend to reverse in the event windows.\n",
    ]
    report.extend(conclusion)

    report_path = output_dir / "research_report.md"
    report_path.write_text("\n".join(report), encoding="utf-8")
    return report_path


def ensure_plot_dirs(output_dir: Path) -> None:
    for subdir in [
        "plots/phase1_quality",
        "plots/phase2_atm",
        "plots/phase3_price_sanity",
        "plots/phase4_spread",
        "plots/phase5_liquidity",
        "plots/phase6_returns",
        "plots/phase7_acf",
        "plots/phase8_relationship",
        "plots/phase9_residuals",
        "plots/phase10_events/ce",
        "plots/phase10_events/pe",
        "tables",
    ]:
        ensure_dir(output_dir / subdir)


def main() -> None:
    configure_logging()
    args = parse_args()

    data_root = args.data_root
    output_dir = ensure_dir(args.output_dir)
    ensure_plot_dirs(output_dir)

    LOGGER.info("Discovering parquet files under %s", data_root)
    file_map = discover_dataset_files(data_root)
    if not any(file_map.values()):
        raise FileNotFoundError(f"No parquet files found under {data_root}")

    LOGGER.info("Loading parquet datasets")
    raw_datasets = {name: read_parquet_bundle(files) for name, files in file_map.items()}

    bundles: dict[str, DatasetBundle] = {}
    bundles["index"] = describe_dataset("index", raw_datasets["index"], INDEX_COLUMNS, output_dir)
    bundles["options"] = describe_dataset("options", raw_datasets["options"], OPTION_COLUMNS, output_dir)
    bundles["atm_switches"] = describe_dataset("atm_switches", raw_datasets["atm_switches"], ATM_COLUMNS, output_dir)

    phase_outputs: dict[str, object] = {}

    LOGGER.info("Running ATM switch validation")
    atm_summary, atm_plots, atm_details = phase2_atm_switch_validation(bundles["atm_switches"].cleaned, bundles["options"].cleaned, output_dir)
    phase_outputs["atm"] = {"summary": atm_summary, "plots": atm_plots, "details": atm_details}

    LOGGER.info("Generating phase 1 quality plots")
    phase1_plots = {}
    for dataset_name, bundle in bundles.items():
        phase1_plots[dataset_name] = plot_phase1_quality(dataset_name, bundle.cleaned, output_dir)
    phase_outputs["phase1_plots"] = phase1_plots

    LOGGER.info("Running option price sanity checks")
    phase_outputs["price_sanity"] = {}
    phase_outputs["spread"] = {}
    phase_outputs["liquidity"] = {}
    phase_outputs["returns"] = {}
    phase_outputs["acf"] = {}
    residual_frames: dict[str, pd.DataFrame] = {}

    for side in ["CE", "PE"]:
        side_frame = bundles["options"].cleaned.copy()
        if "side" in side_frame.columns:
            side_frame = side_frame[side_frame["side"].str.upper() == side].copy()
        else:
            side_frame = side_frame[infer_side(side_frame).str.upper() == side].copy()
        side_frame = side_frame.loc[option_atm_mask(side_frame)].copy()
        side_frame = side_frame.sort_values([c for c in ["trade_date", "timestamp", "source_file"] if c in side_frame.columns]).reset_index(drop=True)

        price_summary, price_plots, price_issues = phase3_price_sanity(side_frame, side, output_dir)
        spread_summary, spread_plots, spread_extreme = phase4_spread_analysis(side_frame, side, output_dir)
        liquidity_summary, liquidity_plots = phase5_liquidity_analysis(side_frame, side, output_dir)
        return_summary, return_plots, returns_by_horizon = phase6_return_distribution_analysis(side_frame, side, output_dir)
        acf_df, acf_plots, one_sec_returns = phase7_autocorrelation_analysis(side_frame, side, output_dir)

        phase_outputs["price_sanity"][side] = {"summary": price_summary, "plots": price_plots, "issues": price_issues}
        phase_outputs["spread"][side] = {"stats": spread_summary, "plots": spread_plots, "extreme": spread_extreme}
        phase_outputs["liquidity"][side] = {"summary": liquidity_summary, "plots": liquidity_plots}
        phase_outputs["returns"][side] = {"summary": return_summary, "plots": return_plots, "horizons": returns_by_horizon}
        phase_outputs["acf"][side] = {"acf": acf_df, "plots": acf_plots, "returns": one_sec_returns}

    LOGGER.info("Running option vs index relationship analysis")
    relationship_summary, relationship_plots, aligned_returns = phase8_option_index_relationship(bundles["options"].cleaned, bundles["index"].cleaned, output_dir)
    phase_outputs["relationship"] = {"summary": relationship_summary, "plots": relationship_plots, "aligned": aligned_returns}

    LOGGER.info("Running residual analysis")
    residual_summary, residual_plots, residual_frames = phase9_residual_analysis(aligned_returns, output_dir)
    phase_outputs["residual"] = {
        "summary": residual_summary,
        "plots": residual_plots,
        "frames": residual_frames,
        "top_positive": pd.read_csv(output_dir / "tables" / "top_positive_residuals.csv") if (output_dir / "tables" / "top_positive_residuals.csv").exists() else pd.DataFrame(),
        "top_negative": pd.read_csv(output_dir / "tables" / "top_negative_residuals.csv") if (output_dir / "tables" / "top_negative_residuals.csv").exists() else pd.DataFrame(),
    }

    LOGGER.info("Running event exploration")
    event_summary, event_plots = phase10_event_exploration(residual_frames, output_dir, args.event_limit)
    phase_outputs["events"] = {"summary": event_summary, "plots": event_plots}

    LOGGER.info("Writing markdown report")
    report_path = build_report(output_dir, bundles, phase_outputs, output_dir)

    manifest = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "data_root": str(data_root),
        "output_dir": str(output_dir),
        "report_path": str(report_path),
        "files_found": {k: len(v) for k, v in file_map.items()},
        "can_construct_continuous_atm_series": bool(atm_details.get("can_construct", False)),
    }
    (output_dir / "manifest.json").write_text(pd.Series(manifest).to_json(indent=2), encoding="utf-8")

    LOGGER.info("Analysis complete. Report written to %s", report_path)


if __name__ == "__main__":
    main()