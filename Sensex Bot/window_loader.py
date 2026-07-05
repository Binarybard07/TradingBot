# =============================================================================
# SENSEX OPTIONS RESEARCH TERMINAL: WINDOW DATA LOADER
# =============================================================================

import polars as pl
import json
from typing import Tuple, Dict, Any, List
import cache
from models import Layer, WindowResponse, Snapshot, SnapshotContract

# Colors mapping matching traceStyles in frontend
COLOR_MAP = {
    "-3_CE": "#a832a4", "-3_PE": "#e05de8",  # Purple shades
    "-2_CE": "#ff00d4", "-2_PE": "#f582f0",  # Pink shades
    "-1_CE": "#00ffd0", "-1_PE": "#ff5500",  # Cyan & Orange
    "0_CE":  "#00ff66", "0_PE":  "#ff003c",  # Green & Red
    "1_CE":  "#00aaff", "1_PE":  "#ffaa00",  # Blue & Gold
    "2_CE":  "#3252a8", "2_PE":  "#7fa2ff",  # Dark Blue & Light Blue
    "3_CE":  "#85a832", "3_PE":  "#cbf562",  # Olive & Lime
}

def get_window_data(start_epoch: int, end_epoch: int, price_metric: str) -> Tuple[WindowResponse, Dict[int, Dict[str, Any]]]:
    """
    Slices the global cache and formats data using the Layer and Snapshot models.
    """
    df = cache.get_df()

    # Filter to requested time range bounds
    df_slice = df.filter(
        (pl.col("time") >= start_epoch) & (pl.col("time") <= end_epoch)
    )

    layers: List[Layer] = []

    # 1. Build Index Layer
    idx_df = (
        df_slice.select("time", "index_ltp")
        .unique(subset=["time"])
        .filter(pl.col("index_ltp").is_not_null())
        .sort("time")
    )
    
    idx_data = [{"time": int(row["time"]), "value": float(row["index_ltp"])} for row in idx_df.iter_rows(named=True)]
    
    layers.append(Layer(
        id="index",
        name="Index Price",
        type="index",
        visible=True,
        color="#ffffff",
        renderer="line",
        data=idx_data
    ))

    # 2. Build Options Layers (Generic dynamically populated layer grid)
    offsets = [-3, -2, -1, 0, 1, 2, 3]
    opt_types = ["CE", "PE"]

    for dist in offsets:
        for opt_type in opt_types:
            key = f"{dist}_{opt_type}"
            color = COLOR_MAP.get(key, "#888888")

            # Filter rows for this specific offset & type
            opt_sub = (
                df_slice.filter(
                    (pl.col("distance_steps") == dist) & 
                    (pl.col("option_type") == opt_type)
                )
                .select("time", price_metric)
                .filter(pl.col(price_metric).is_not_null())
                .sort("time")
            )

            if opt_sub.height > 0:
                opt_data = [{"time": int(row["time"]), "value": float(row[price_metric])} for row in opt_sub.iter_rows(named=True)]
                
                layers.append(Layer(
                    id=f"opt_{key}",
                    name=f"ATM{dist:+.0f} {opt_type}" if dist != 0 else f"ATM {opt_type}",
                    type="option",
                    visible=True,
                    color=color,
                    renderer="line",
                    data=opt_data
                ))

    # Compile the final WindowResponse
    response = WindowResponse(
        layers=[lyr.to_dict() for lyr in layers],
        loaded_range=[start_epoch, end_epoch]
    )

    # 3. Build Hover Snapshot Lookup payload
    hover_lookup = build_hover_lookup(df_slice)

    return response, hover_lookup


def build_hover_lookup(df_slice: pl.DataFrame) -> Dict[int, Dict[str, Any]]:
    """Builds O(1) hover snapshots for the sliced data."""
    if df_slice.height == 0:
        return {}

    # Group by timestamp (epoch seconds)
    grouped = df_slice.group_by("time", maintain_order=True).all()
    
    hover_lookup = {}
    
    times = grouped["time"]
    timestamps = grouped["timestamp"]
    atm_snapshots = grouped["atm_snapshot"]
    index_ltps = grouped["index_ltp"]
    
    contract_symbols = grouped["contract_symbol"]
    strikes = grouped["strike"]
    option_types = grouped["option_type"]
    distance_steps = grouped["distance_steps"]
    expiries = grouped["expiry"]
    mid_opens = grouped["mid_open"]
    mid_highs = grouped["mid_high"]
    mid_lows = grouped["mid_low"]
    mid_closes = grouped["mid_close"]
    ltp_closes = grouped["ltp_close"]
    spread_avgs = grouped["spread_avg"]
    best_bids = grouped["best_bid"]
    best_asks = grouped["best_ask"]
    best_bid_qtys = grouped["best_bid_qty"]
    best_ask_qtys = grouped["best_ask_qty"]
    tick_counts = grouped["tick_count"]

    for i in range(len(grouped)):
        time_sec = int(times[i])
        ts_str = timestamps[i][0].strftime("%Y-%m-%d %H:%M:%S")

        # Get index values for this second
        atm_val = None
        ltp_val = None
        for v in atm_snapshots[i]:
            if v is not None:
                atm_val = int(v)
                break
        for v in index_ltps[i]:
            if v is not None:
                ltp_val = float(v)
                break

        contracts = []
        n_contracts = len(contract_symbols[i])
        for c in range(n_contracts):
            contracts.append(SnapshotContract(
                contract_symbol=contract_symbols[i][c],
                strike=int(strikes[i][c]) if strikes[i][c] is not None else None,
                option_type=option_types[i][c],
                distance_steps=int(distance_steps[i][c]) if distance_steps[i][c] is not None else None,
                expiry=expiries[i][c],
                mid_open=float(mid_opens[i][c]) if mid_opens[i][c] is not None else None,
                mid_high=float(mid_highs[i][c]) if mid_highs[i][c] is not None else None,
                mid_low=float(mid_lows[i][c]) if mid_lows[i][c] is not None else None,
                mid_close=float(mid_closes[i][c]) if mid_closes[i][c] is not None else None,
                ltp_close=float(ltp_closes[i][c]) if ltp_closes[i][c] is not None else None,
                spread_avg=float(spread_avgs[i][c]) if spread_avgs[i][c] is not None else None,
                best_bid=float(best_bids[i][c]) if best_bids[i][c] is not None else None,
                best_ask=float(best_asks[i][c]) if best_asks[i][c] is not None else None,
                best_bid_qty=int(best_bid_qtys[i][c]) if best_bid_qtys[i][c] is not None else None,
                best_ask_qty=int(best_ask_qtys[i][c]) if best_ask_qtys[i][c] is not None else None,
                tick_count=int(tick_counts[i][c]) if tick_counts[i][c] is not None else None,
            ))

        snap = Snapshot(
            timestamp_str=ts_str,
            index_ltp=ltp_val,
            atm_snapshot=atm_val,
            contracts=contracts
        )
        hover_lookup[time_sec] = snap.to_dict()

    return hover_lookup
