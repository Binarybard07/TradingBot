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
EXPIRY = "20AUG26"

BASE_DIR = Path(r"C:\Users\Jenish\Desktop\Trading Bot\Sensex Bot\data")

MAX_ROWS_IN_MEMORY = 5000

WS_STALE_THRESHOLD = 5
WS_RECOVERY_COOLDOWN = 60
MAX_FEED_SILENCE = 5
HEALTH_SUMMARY_INTERVAL = 60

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

        self.index_ticks = []

        self.index_buffer = []
        self.options_buffer = []
        self.atm_switch_buffer = []

        self.current_date = datetime.now().date()
        self.part_counters = {}

        # Websocket health tracking
        self.last_ws_callback_time = time.time()
        self.last_ws_recovery_time = 0
        self.last_index_tick_time = time.time()
        self.last_option_tick_times = {}

        self.recovery_lock = threading.Lock()
        self.recovery_count = 0
        self.last_health_summary_time = time.time()

        self._health_thread = None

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

    def parse_tick_timestamp(self, raw_ts):

        return (
            pd.to_datetime(int(raw_ts), unit=TIMESTAMP_UNIT, utc=True)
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
            name="collector-aggregation",
            daemon=True
        ).start()

        self._health_thread = threading.Thread(
            target=self.health_loop,
            name="collector-health",
            daemon=True
        )
        self._health_thread.start()

        logger.info("Collector started")

        while not self.stop_event.is_set():
            time.sleep(1)

    # -------------------------------------------------------------------------

    def on_tick(self, message):

        self.last_ws_callback_time = time.time()

        try:

            symbol = message.get("symbol")
            payload = message.get("data", {})

            raw_ts = payload.get("timestamp")

            if raw_ts is None:
                return

            ts = self.parse_tick_timestamp(raw_ts)

            with self.lock:

                if ts.date() != self.current_date:
                    self.flush_all()
                    self.current_date = ts.date()
                    self._ensure_day_folder()
                    self.reset_intraday_state()

                if symbol == INDEX_SYMBOL:

                    ltp = float(payload.get("ltp", 0))

                    self.latest_index_price = ltp
                    self.last_index_tick_time = time.time()

                    self.index_ticks.append(
                        {
                            "timestamp": ts,
                            "ltp": ltp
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
                    "mid": (best_bid + best_ask) / 2,
                    "spread": best_ask - best_bid,
                    "best_bid": best_bid,
                    "best_ask": best_ask,
                    "best_bid_qty": int(bids[0]["quantity"]),
                    "best_ask_qty": int(asks[0]["quantity"]),
                    "ltp": float(payload.get("ltp", 0))
                }

                self.option_tick_buffers.setdefault(symbol, []).append(tick)
                self.last_option_tick_times[symbol] = time.time()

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

        while not self.stop_event.wait(WS_STALE_THRESHOLD):

            now = time.time()

            callback_age = now - self.last_ws_callback_time
            index_age = now - self.last_index_tick_time

            with self.lock:
                option_ages = {
                    sym: now - self.last_option_tick_times.get(sym, now)
                    for sym in self.subscribed_symbols
                }

            worst_option_sym = None
            worst_option_age = 0.0

            for sym, age in option_ages.items():
                if age > worst_option_age:
                    worst_option_age = age
                    worst_option_sym = sym

            # ---- Websocket callback stale → recovery ----

            if callback_age > WS_STALE_THRESHOLD:

                if now - self.last_ws_recovery_time > WS_RECOVERY_COOLDOWN:

                    logger.warning(
                        "[WS RECOVERY] No callbacks for %.0fs "
                        "(index %.0fs, worst option %.0fs %s)",
                        callback_age, index_age,
                        worst_option_age,
                        worst_option_sym or "—"
                    )

                    self.recover_websocket()

            # ---- Individual feed warnings (no spam) ----

            elif (
                index_age > MAX_FEED_SILENCE
                or worst_option_age > MAX_FEED_SILENCE
            ):

                stale_feeds = []

                if index_age > MAX_FEED_SILENCE:
                    stale_feeds.append(f"index={index_age:.0f}s")

                for sym, age in option_ages.items():
                    if age > MAX_FEED_SILENCE:
                        stale_feeds.append(f"{sym}={age:.0f}s")

                logger.warning(
                    "[HEALTH] Stale feeds — %s",
                    ", ".join(stale_feeds)
                )

            # ---- Periodic health summary ----

            if now - self.last_health_summary_time >= HEALTH_SUMMARY_INTERVAL:

                self.last_health_summary_time = now

                with self.lock:
                    subscribed_list = sorted(self.subscribed_symbols)
                    atm = self.current_atm
                    option_tick_count = sum(
                        len(ticks)
                        for ticks in self.option_tick_buffers.values()
                    )
                    buf_index = len(self.index_buffer)
                    buf_options = len(self.options_buffer)
                    buf_atm = len(self.atm_switch_buffer)

                logger.info(
                    "HEALTH | atm=%s | subscribed=%s | "
                    "callback_age=%.1fs | index_age=%.1fs | "
                    "worst_option_age=%.1fs (%s) | "
                    "buffers=(idx=%d, opt=%d, atm=%d) | "
                    "recoveries=%d",
                    atm,
                    subscribed_list,
                    callback_age,
                    index_age,
                    worst_option_age,
                    worst_option_sym or "—",
                    buf_index,
                    buf_options,
                    buf_atm,
                    self.recovery_count
                )

    # -------------------------------------------------------------------------

    def recover_websocket(self):

        if self.stop_event.is_set():
            return

        now = time.time()

        if now - self.last_ws_recovery_time < WS_RECOVERY_COOLDOWN:
            return

        if not self.recovery_lock.acquire(blocking=False):
            return

        try:

            self.last_ws_recovery_time = time.time()
            self.recovery_count += 1
            attempt = self.recovery_count

            logger.warning(
                "[WS RECOVERY #%d] Starting...", attempt
            )

            # 1. Disconnect

            try:
                self.client.disconnect()
            except Exception:
                logger.exception("[WS RECOVERY] Disconnect failed")

            # 2. Reconnect

            try:
                if not self.client.connect():
                    logger.error("[WS RECOVERY #%d] Reconnect failed", attempt)
                    return
            except Exception:
                logger.exception("[WS RECOVERY #%d] Reconnect exception", attempt)
                return

            # 3. Resubscribe index LTP

            try:
                if not self.client.subscribe_ltp(
                    [{"exchange": INDEX_EXCHANGE, "symbol": INDEX_SYMBOL}],
                    on_data_received=self.on_tick
                ):
                    logger.error(
                        "[WS RECOVERY #%d] Index resubscribe failed", attempt
                    )
                    return
            except Exception:
                logger.exception(
                    "[WS RECOVERY #%d] Index resubscribe exception", attempt
                )
                return

            # 4. Snapshot subscribed state and resubscribe options

            with self.lock:
                symbols_snapshot = tuple(self.subscribed_symbols)
                current_atm = self.current_atm

            if symbols_snapshot:

                try:
                    if not self.client.subscribe_depth(
                        [
                            {"exchange": OPTION_EXCHANGE, "symbol": s}
                            for s in symbols_snapshot
                        ],
                        on_data_received=self.on_tick
                    ):
                        logger.error(
                            "[WS RECOVERY #%d] Option resubscribe failed "
                            "(atm=%s, symbols=%d)",
                            attempt, current_atm, len(symbols_snapshot)
                        )
                        return
                except Exception:
                    logger.exception(
                        "[WS RECOVERY #%d] Option resubscribe exception",
                        attempt
                    )
                    return

            # 5. Reset only callback timestamp — feed timestamps
            #    are updated exclusively by real market ticks

            self.last_ws_callback_time = time.time()

            logger.info(
                "[WS RECOVERY #%d] Complete — "
                "atm=%s, restored %d option subs",
                attempt, current_atm, len(symbols_snapshot)
            )

        except Exception:
            logger.exception("[WS RECOVERY] Unexpected failure")

        finally:
            self.recovery_lock.release()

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
                    "expiry": EXPIRY
                }
            )

            self.current_atm = atm
            self.subscribed_symbols = new_symbols

        logger.info(f"ATM SWITCH {old_atm} -> {atm}")

    # -------------------------------------------------------------------------

    def reset_intraday_state(self):

        self.option_tick_buffers = {}
        self.index_ticks = []

    # -------------------------------------------------------------------------

    def aggregate_index(self, atm_snapshot):

        with self.lock:

            if len(self.index_ticks) == 0:
                return

            close = self.index_ticks[-1]["ltp"]

            self.index_ticks.clear()

            self.index_buffer.append(
                {
                    "timestamp": self.current_second,
                    "index_ltp": close,
                    "atm_snapshot": atm_snapshot,
                    "expiry": EXPIRY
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
                distance_steps = distance // 100

                if len(ticks) == 0:
                    continue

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

        # Wait for health thread to exit
        if self._health_thread and self._health_thread.is_alive():
            self._health_thread.join(timeout=10)

        # Flush all buffered data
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

        logger.info(
            "Shutdown complete | recoveries=%d",
            self.recovery_count
        )


if __name__ == "__main__":

    collector = SensexCollector()

    try:

        collector.start()

    except KeyboardInterrupt:

        logger.warning("CTRL+C received")

    finally:

        collector.shutdown()
