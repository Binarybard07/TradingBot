# =============================================================================
# SENSEX ATM±1 DATA COLLECTOR
# =============================================================================
#
# Collects:
#   - Index 1-second LTP
#   - ATM-1 / ATM / ATM+1 CE
#   - ATM-1 / ATM / ATM+1 PE
#
# Stores:
#   data/YYYY-MM-DD/index/part_XXXXXX.parquet
#   data/YYYY-MM-DD/options/part_XXXXXX.parquet
#   data/YYYY-MM-DD/atm_switches/part_XXXXXX.parquet
#
# No signals.
# No features.
# No strategy logic.
# Pure market-state collection.
# =============================================================================

import os
import sys
import time
import threading
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from dotenv import load_dotenv
from openalgo import api

# =============================================================================
# CONFIG
# =============================================================================

load_dotenv()

API_KEY = os.getenv("OPENALGO_API_KEY")

HOST = os.getenv(
    "OPENALGO_HOST",
    "http://127.0.0.1:5000"
)

WS_URL = os.getenv(
    "OPENALGO_WS_URL",
    "ws://127.0.0.1:8765"
)

INDEX_EXCHANGE = "BSE_INDEX"
OPTION_EXCHANGE = "BFO"

INDEX_SYMBOL = "SENSEX"
EXPIRY = "04JUN26"

BASE_DIR = Path("/home/ubuntu/TradingBot/Sensex Bot/data")

MAX_ROWS_IN_MEMORY = 5000

LOCAL_TIMEZONE = "Asia/Kolkata"
TIMESTAMP_UNIT = "ms"

# =============================================================================
# LOGGING
# =============================================================================

logger = logging.getLogger("DATA_COLLECTOR")
logger.setLevel(logging.INFO)

handler = logging.StreamHandler(sys.stdout)

formatter = logging.Formatter(
    "%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S"
)

handler.setFormatter(formatter)
logger.handlers.clear()
logger.addHandler(handler)
logger.propagate = False


# =============================================================================
# COLLECTOR
# =============================================================================

class SensexCollector:

    def __init__(self):

        self.client = api(
            api_key=API_KEY,
            host=HOST,
            ws_url=WS_URL
        )

        self.stop_event = threading.Event()
        self.lock = threading.RLock()

        self.current_second = None

        self.latest_index_price = None
        self.current_atm = None

        self.subscribed_symbols = set()

        self.option_tick_buffers = {}
        self.prev_mid_close = {}
        self.prev_mid_exchange_timestamp = {}

        self.index_ticks = []
        self.prev_index_close = None
        self.prev_index_exchange_timestamp = None

        self.index_buffer = []
        self.options_buffer = []
        self.atm_switch_buffer = []

        self.current_date = datetime.now().date()
        self.part_counters = {}

        self._ensure_day_folder()

    # -------------------------------------------------------------------------

    def _ensure_day_folder(self):

        self.day_folder = BASE_DIR / str(self.current_date)
        self.day_folder.mkdir(parents=True, exist_ok=True)

        self.index_folder = self.day_folder / "index"
        self.options_folder = self.day_folder / "options"
        self.atm_folder = self.day_folder / "atm_switches"

        self.index_folder.mkdir(parents=True, exist_ok=True)
        self.options_folder.mkdir(parents=True, exist_ok=True)
        self.atm_folder.mkdir(parents=True, exist_ok=True)

        self.part_counters = {
            "index": self._next_part_number(self.index_folder),
            "options": self._next_part_number(self.options_folder),
            "atm_switches": self._next_part_number(self.atm_folder)
        }

    # -------------------------------------------------------------------------

    def _next_part_number(self, folder):

        existing_parts = sorted(folder.glob("part_*.parquet"))

        if not existing_parts:
            return 1

        last_part = existing_parts[-1].stem.replace("part_", "")

        try:
            return int(last_part) + 1
        except ValueError:
            return len(existing_parts) + 1

    # -------------------------------------------------------------------------

    def build_symbol(self, strike, option_type):

        return f"SENSEX{EXPIRY}{strike}{option_type}"

    # -------------------------------------------------------------------------

    def calculate_atm(self):

        if self.latest_index_price is None:
            return None

        new_atm = int(round(self.latest_index_price / 100)) * 100

        if self.current_atm is None:
            return new_atm

        if abs(self.latest_index_price - self.current_atm) < 50:
            return self.current_atm

        return new_atm

    # -------------------------------------------------------------------------

    def get_target_symbols(self, atm):

        strikes = [atm - 100, atm, atm + 100]

        symbols = {}

        for strike in strikes:
            symbols[self.build_symbol(strike, "CE")] = (strike, "CE", strike - atm)
            symbols[self.build_symbol(strike, "PE")] = (strike, "PE", strike - atm)

        return symbols

    # -------------------------------------------------------------------------

    def parse_exchange_timestamp(self, exchange_ts):

        return (
            pd.to_datetime(exchange_ts, unit=TIMESTAMP_UNIT, utc=True)
            .tz_convert(LOCAL_TIMEZONE)
            .tz_localize(None)
        )

    # -------------------------------------------------------------------------

    def start(self):

        logger.info("Connecting...")

        self.client.connect()

        self.client.subscribe_ltp(
            [
                {
                    "exchange": INDEX_EXCHANGE,
                    "symbol": INDEX_SYMBOL
                }
            ],
            on_data_received=self.on_tick
        )

        threading.Thread(
            target=self.aggregation_loop,
            daemon=True
        ).start()

        threading.Thread(
            target=self.health_loop,
            daemon=True
        ).start()

        logger.info("Collector started")

        while not self.stop_event.is_set():
            time.sleep(1)

    # -------------------------------------------------------------------------

    def on_tick(self, message):

        try:

            symbol = message.get("symbol")
            payload = message.get("data", {})

            exchange_ts = payload.get("timestamp")

            if exchange_ts is None:
                return

            ts = self.parse_exchange_timestamp(exchange_ts)

            with self.lock:

                if ts.date() != self.current_date:
                    self.flush_all()
                    self.current_date = ts.date()
                    self._ensure_day_folder()
                    self.reset_intraday_state()

                if symbol == INDEX_SYMBOL:

                    ltp = float(payload.get("ltp", 0))

                    self.latest_index_price = ltp

                    self.index_ticks.append(
                        {
                            "timestamp": ts,
                            "ltp": ltp,
                            "exchange_timestamp": ts
                        }
                    )

                    return

                depth = payload.get("depth", {})

                bids = depth.get("buy", [])
                asks = depth.get("sell", [])

                if not bids or not asks:
                    return

                best_bid = float(bids[0]["price"])
                best_ask = float(asks[0]["price"])

                tick = {
                    "timestamp": ts,
                    "exchange_timestamp": ts,
                    "mid": (best_bid + best_ask) / 2,
                    "spread": best_ask - best_bid,
                    "best_bid": best_bid,
                    "best_ask": best_ask,
                    "best_bid_qty": int(bids[0]["quantity"]),
                    "best_ask_qty": int(asks[0]["quantity"]),
                    "ltp": float(payload.get("ltp", 0))
                }

                self.option_tick_buffers.setdefault(symbol, []).append(tick)

        except Exception:
            logger.exception("Tick processing failed")

    # -------------------------------------------------------------------------

    def aggregation_loop(self):

        while not self.stop_event.is_set():

            now = datetime.now().replace(microsecond=0)

            if self.current_second is None:
                self.current_second = now

            elif now > self.current_second:

                try:
                    self.update_subscriptions()

                    with self.lock:
                        atm_snapshot = self.current_atm

                    self.aggregate_index(atm_snapshot)
                    self.aggregate_options(atm_snapshot)

                    self.current_second = now

                except Exception:
                    logger.exception("Aggregation cycle failed")

            time.sleep(0.05)

    # -------------------------------------------------------------------------

    def health_loop(self):

        while not self.stop_event.is_set():
            self.stop_event.wait(60)

            if self.stop_event.is_set():
                break

            with self.lock:
                option_ticks = sum(len(ticks) for ticks in self.option_tick_buffers.values())

                logger.info(
                    "HEALTH | date=%s | atm=%s | subscribed=%d | index_ticks=%d | "
                    "option_ticks=%d | buffered_index=%d | buffered_options=%d | "
                    "buffered_atm_switches=%d",
                    self.current_date,
                    self.current_atm,
                    len(self.subscribed_symbols),
                    len(self.index_ticks),
                    option_ticks,
                    len(self.index_buffer),
                    len(self.options_buffer),
                    len(self.atm_switch_buffer)
                )

    # -------------------------------------------------------------------------

    def update_subscriptions(self):

        with self.lock:
            atm = self.calculate_atm()

            if atm is None:
                return

            target_symbols = self.get_target_symbols(atm)

            if self.current_atm is None:

                initial_atm = atm
                instruments = [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": s
                    }
                    for s in target_symbols.keys()
                ]

                initial_symbols = set(target_symbols.keys())

            elif atm == self.current_atm:
                return

            else:
                old_atm = self.current_atm

                old_symbols = self.subscribed_symbols
                new_symbols = set(target_symbols.keys())

                to_unsub = old_symbols - new_symbols
                to_sub = new_symbols - old_symbols

                index_price = self.latest_index_price
                last_exchange_timestamp = (
                    self.index_ticks[-1]["exchange_timestamp"]
                    if self.index_ticks else self.prev_index_exchange_timestamp
                )

                initial_atm = None
                instruments = None

        if initial_atm is not None:
            self.client.subscribe_depth(
                instruments,
                on_data_received=self.on_tick
            )

            with self.lock:
                self.current_atm = initial_atm
                self.subscribed_symbols = initial_symbols

            logger.info(f"Initial ATM = {initial_atm}")
            return

        if to_sub:
            self.client.subscribe_depth(
                [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": s
                    }
                    for s in to_sub
                ],
                on_data_received=self.on_tick
            )

        if to_unsub:
            self.client.unsubscribe_depth(
                [
                    {
                        "exchange": OPTION_EXCHANGE,
                        "symbol": s
                    }
                    for s in to_unsub
                ]
            )

        with self.lock:
            self.atm_switch_buffer.append(
                {
                    "timestamp": datetime.now(),
                    "old_atm": old_atm,
                    "new_atm": atm,
                    "index_price": index_price,
                    "atm_snapshot": atm,
                    "expiry": EXPIRY,
                    "last_exchange_timestamp": last_exchange_timestamp
                }
            )

            self.current_atm = atm
            self.subscribed_symbols = new_symbols

        logger.info(f"ATM SWITCH {old_atm} -> {atm}")

    # -------------------------------------------------------------------------

    def reset_intraday_state(self):

        self.option_tick_buffers = {}
        self.prev_mid_close = {}
        self.prev_mid_exchange_timestamp = {}
        self.index_ticks = []
        self.prev_index_close = None
        self.prev_index_exchange_timestamp = None

    # -------------------------------------------------------------------------

    def aggregate_index(self, atm_snapshot):

        with self.lock:

            if len(self.index_ticks) == 0:

                if self.prev_index_close is None:
                    return

                close = self.prev_index_close
                last_exchange_timestamp = self.prev_index_exchange_timestamp

            else:

                close = self.index_ticks[-1]["ltp"]
                last_exchange_timestamp = self.index_ticks[-1]["exchange_timestamp"]

                self.prev_index_close = close
                self.prev_index_exchange_timestamp = last_exchange_timestamp

                self.index_ticks.clear()

            self.index_buffer.append(
                {
                    "timestamp": self.current_second,
                    "index_ltp": close,
                    "atm_snapshot": atm_snapshot,
                    "expiry": EXPIRY,
                    "last_exchange_timestamp": last_exchange_timestamp
                }
            )

            if len(self.index_buffer) >= MAX_ROWS_IN_MEMORY:
                self.flush_index()

    # -------------------------------------------------------------------------

    def aggregate_options(self, atm_snapshot):

        if atm_snapshot is None:
            return

        with self.lock:

            targets = self.get_target_symbols(atm_snapshot)

            for symbol, (strike, opt_type, distance) in targets.items():

                ticks = self.option_tick_buffers.get(symbol, [])

                prev_close = self.prev_mid_close.get(symbol)
                prev_exchange_timestamp = self.prev_mid_exchange_timestamp.get(symbol)
                distance_steps = distance // 100

                if len(ticks) == 0:

                    if prev_close is None:
                        continue

                    row = {
                        "timestamp": self.current_second,
                        "contract_symbol": symbol,
                        "strike": strike,
                        "option_type": opt_type,
                        "distance_steps": distance_steps,
                        "atm_snapshot": atm_snapshot,
                        "expiry": EXPIRY,
                        "last_exchange_timestamp": prev_exchange_timestamp,
                        "mid_open": prev_close,
                        "mid_high": prev_close,
                        "mid_low": prev_close,
                        "mid_close": prev_close,
                        "spread_avg": 0,
                        "best_bid": prev_close,
                        "best_ask": prev_close,
                        "best_bid_qty": 0,
                        "best_ask_qty": 0,
                        "ltp_close": prev_close,
                        "tick_count": 0
                    }

                else:

                    mids = [x["mid"] for x in ticks]
                    spreads = [x["spread"] for x in ticks]

                    row = {
                        "timestamp": self.current_second,
                        "contract_symbol": symbol,
                        "strike": strike,
                        "option_type": opt_type,
                        "distance_steps": distance_steps,
                        "atm_snapshot": atm_snapshot,
                        "expiry": EXPIRY,
                        "last_exchange_timestamp": ticks[-1]["exchange_timestamp"],
                        "mid_open": mids[0],
                        "mid_high": max(mids),
                        "mid_low": min(mids),
                        "mid_close": mids[-1],
                        "spread_avg": sum(spreads) / len(spreads),
                        "best_bid": ticks[-1]["best_bid"],
                        "best_ask": ticks[-1]["best_ask"],
                        "best_bid_qty": ticks[-1]["best_bid_qty"],
                        "best_ask_qty": ticks[-1]["best_ask_qty"],
                        "ltp_close": ticks[-1]["ltp"],
                        "tick_count": len(ticks)
                    }

                    self.prev_mid_close[symbol] = mids[-1]
                    self.prev_mid_exchange_timestamp[symbol] = ticks[-1]["exchange_timestamp"]

                    self.option_tick_buffers[symbol] = []

                self.options_buffer.append(row)

            if len(self.options_buffer) >= MAX_ROWS_IN_MEMORY:
                self.flush_options()

            if len(self.atm_switch_buffer) >= 100:
                self.flush_atm()

    # -------------------------------------------------------------------------

    def _write_parquet_chunk(self, folder, counter_key, rows):

        if not rows:
            return

        part_number = self.part_counters[counter_key]
        file_path = folder / f"part_{part_number:06d}.parquet"

        df = pd.DataFrame(rows)
        table = pa.Table.from_pandas(df, preserve_index=False, nthreads=1)

        pq.write_table(table, file_path)

        self.part_counters[counter_key] += 1

    # -------------------------------------------------------------------------

    def flush_index(self):

        self._write_parquet_chunk(self.index_folder, "index", self.index_buffer)
        self.index_buffer.clear()

    def flush_options(self):

        self._write_parquet_chunk(self.options_folder, "options", self.options_buffer)
        self.options_buffer.clear()

    def flush_atm(self):

        self._write_parquet_chunk(
            self.atm_folder,
            "atm_switches",
            self.atm_switch_buffer
        )
        self.atm_switch_buffer.clear()

    def flush_all(self):

        with self.lock:
            self.flush_index()
            self.flush_options()
            self.flush_atm()

    # -------------------------------------------------------------------------

    def shutdown(self):

        logger.warning("Shutting down...")

        self.stop_event.set()

        self.flush_all()

        try:
            self.client.unsubscribe_ltp(
                [
                    {
                        "exchange": INDEX_EXCHANGE,
                        "symbol": INDEX_SYMBOL
                    }
                ]
            )
        except Exception:
            pass

        try:
            if self.subscribed_symbols:

                self.client.unsubscribe_depth(
                    [
                        {
                            "exchange": OPTION_EXCHANGE,
                            "symbol": s
                        }
                        for s in self.subscribed_symbols
                    ]
                )
        except Exception:
            pass

        try:
            self.client.disconnect()
        except Exception:
            pass

        logger.info("Shutdown complete")


if __name__ == "__main__":

    collector = SensexCollector()

    try:

        collector.start()

    except KeyboardInterrupt:

        logger.warning("CTRL+C received")

    finally:

        collector.shutdown()
