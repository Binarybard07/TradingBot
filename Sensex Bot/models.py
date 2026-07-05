# =============================================================================
# SENSEX OPTIONS RESEARCH TERMINAL: MODELS
# =============================================================================

from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional

@dataclass
class Layer:
    id: str
    name: str
    type: str          # 'index', 'option', 'overlay', 'signal', 'trade', 'event'
    visible: bool
    color: str
    renderer: str      # 'line', 'candlestick', 'bar', 'marker'
    data: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

@dataclass
class WindowRequest:
    start_epoch: int
    end_epoch: int
    price_metric: str

@dataclass
class WindowResponse:
    layers: List[Dict[str, Any]]
    loaded_range: List[int]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

@dataclass
class SnapshotContract:
    contract_symbol: Optional[str]
    strike: Optional[int]
    option_type: Optional[str]
    distance_steps: Optional[int]
    expiry: Optional[str]
    mid_open: Optional[float]
    mid_high: Optional[float]
    mid_low: Optional[float]
    mid_close: Optional[float]
    ltp_close: Optional[float]
    spread_avg: Optional[float]
    best_bid: Optional[float]
    best_ask: Optional[float]
    best_bid_qty: Optional[int]
    best_ask_qty: Optional[int]
    tick_count: Optional[int]

@dataclass
class Snapshot:
    timestamp_str: str
    index_ltp: Optional[float]
    atm_snapshot: Optional[int]
    contracts: List[SnapshotContract]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
