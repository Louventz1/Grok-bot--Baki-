"""Live Pocket Option OTC candles from OTCharts (https://otcharts.com), venue=otc.

100% real Pocket Option OTC data from OTCharts. Nothing is simulated.
Quota-smart: nothing is polled in the background. Symbols, candles and usage are
fetched on demand (when a user asks for a signal or /status), with short in-memory
caches so rapid taps do not waste requests.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

log = logging.getLogger("grok.feed")

BASE_URL = "https://otcharts.com"
VENUE = "otc"

TF_REQUEST = {5: 5, 10: 5, 15: 5, 30: 30, 60: 60, 300: 300}   # expiry seconds -> OTCharts tf
CACHE_TTL = {5: 1, 10: 2, 15: 3, 30: 5, 60: 10, 300: 20}    # cache lifetime per expiry (seconds)
SYMBOLS_TTL = 60           # refresh symbol list + live payouts every 60s (on demand)
REQUIRED_PAYOUT = 92       # only pairs whose live OTCharts payout is exactly 92%
CURRENCY_NAME = re.compile(r"^[A-Z]{3}/[A-Z]{3} OTC$")  # OTCharts names currency pairs like "EUR/USD OTC"
CANDLE_LIMIT = 60
SMALL_TIER_MAX = 15
SCAN_BATCH = 25
CONCURRENCY = 6

LIQUID_FX = [
    "EURUSD_otc", "GBPUSD_otc", "USDJPY_otc", "AUDUSD_otc", "USDCAD_otc", "USDCHF_otc", "NZDUSD_otc",
    "EURJPY_otc", "GBPJPY_otc", "EURGBP_otc", "AUDJPY_otc", "AUDNZD_otc", "AUDCAD_otc", "EURAUD_otc",
    "EURCHF_otc", "GBPAUD_otc", "GBPCAD_otc", "CADJPY_otc", "CHFJPY_otc", "NZDJPY_otc", "AUDCHF_otc",
    "EURNZD_otc", "EURCAD_otc", "GBPNZD_otc", "CADCHF_otc",
]


def is_currency_pair(info: dict) -> bool:
    """Currency OTC pair, identified by OTCharts' own name format 'EUR/USD OTC'."""
    return bool(CURRENCY_NAME.match(str(info.get("name", "")).strip()))


class FeedError(Exception):
    pass


def normalize_pair(sym: str) -> str:
    return str(sym).strip()


def api_key() -> str:
    return re.sub(r"\s+", "", os.environ.get("OTCHARTS_API_KEY", ""))


def aggregate(bars: List[dict], bucket: int) -> List[dict]:
    """Aggregate smaller OHLC bars into bucket-second OHLC candles: key = (t // bucket) * bucket."""
    out: List[dict] = []
    cur = None
    for b in sorted(bars, key=lambda x: x["t"]):
        k = (int(b["t"]) // bucket) * bucket
        if cur is None or cur["t"] != k:
            cur = {"t": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "n": 1}
            out.append(cur)
        else:
            cur["h"] = max(cur["h"], b["h"])
            cur["l"] = min(cur["l"], b["l"])
            cur["c"] = b["c"]
            cur["n"] += 1
    return out


class OTChartsFeed:
    def __init__(self):
        self.symbols: List[str] = []          # eligible: currency OTC pairs with live payout == 92%
        self.all_symbols: List[str] = []      # every OTC symbol OTCharts lists
        self.symbol_info: Dict[str, dict] = {}
        self._symbols_at = 0.0
        self._candles: Dict[Tuple[str, int], Tuple[float, List[dict]]] = {}
        self._usage: Optional[dict] = None
        self._usage_at = 0.0
        self.last_error: Optional[str] = None
        self.requests_made = 0
        self.cache_hits = 0
        self._lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(CONCURRENCY)

    def _get_sync(self, path: str, params: Optional[dict] = None):
        key = api_key()
        if not key:
            raise FeedError("OTCHARTS_API_KEY is not set")
        url = BASE_URL + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
            "User-Agent": "grok-trading-bot/1.0",
        })
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read().decode()).get("error", "")
            except Exception:
                msg = ""
            if e.code == 401:
                msg = "OTCharts rejected the API key (401: unknown, revoked, or account not confirmed)"
            raise FeedError(f"HTTP {e.code}: {msg}") from None
        except Exception as e:
            raise FeedError(f"{type(e).__name__}: {e}") from None

    async def list_symbols(self, force: bool = False) -> List[str]:
        """Live 92% currency OTC pairs. Alias used by the clean-setup picker."""
        return await self.get_symbols(force=force)

    async def get_symbols(self, force: bool = False) -> List[str]:
        fresh = self.symbols and time.time() - self._symbols_at < SYMBOLS_TTL
        if fresh and not force:
            return self.symbols
        async with self._lock:
            fresh = self.symbols and time.time() - self._symbols_at < SYMBOLS_TTL
            if fresh and not force:
                return self.symbols
            try:
                self.requests_made += 1
                data = await asyncio.to_thread(self._get_sync, "/v1/symbols", {"venue": VENUE})
                syms, info, allsyms = [], {}, []
                for s in data.get("symbols", []):
                    sym = str(s.get("symbol", "")).strip()
                    if not sym:
                        continue
                    allsyms.append(sym)
                    info[sym] = s
                    if s.get("open") is False:
                        continue
                    if not is_currency_pair(s):
                        continue
                    if s.get("payout") != REQUIRED_PAYOUT:  # live payout from OTCharts; missing payout => excluded
                        continue
                    syms.append(sym)
                self.symbols, self.symbol_info, self.all_symbols = syms, info, allsyms
                self._symbols_at = time.time()
                self.last_error = None
                log.info("OTCharts symbols: %d OTC total, %d currency pairs at %d%% payout",
                         len(allsyms), len(syms), REQUIRED_PAYOUT)
            except FeedError as e:
                self.last_error = str(e)
                log.warning("OTCharts symbols failed: %s", e)
        return self.symbols

    async def usage(self, max_age: float = 30.0) -> Optional[dict]:
        if self._usage is not None and time.time() - self._usage_at < max_age:
            return self._usage
        try:
            self._usage = await asyncio.to_thread(self._get_sync, "/v1/usage", None)
            self._usage_at = time.time()
        except FeedError as e:
            self.last_error = str(e)
            self._usage = None
        return self._usage

    async def candles(self, symbol: str, expiry: int) -> List[dict]:
        """Closed candles for the expiry timeframe, from OTCharts, cached briefly."""
        ck = (symbol, expiry)
        ttl = CACHE_TTL.get(expiry, 15)
        hit = self._candles.get(ck)
        if hit and time.time() - hit[0] < ttl:
            self.cache_hits += 1
            return hit[1]
        tf = TF_REQUEST.get(expiry, 5)
        if expiry in (5, 60):
            limit = 250  # enough native bars for EMA 200 when OTCharts serves them
        elif expiry in (10, 15):
            limit = 500  # 5s bars to aggregate; OTCharts may still return fewer
        else:
            limit = CANDLE_LIMIT
        async with self._sem:
            hit = self._candles.get(ck)
            if hit and time.time() - hit[0] < ttl:
                self.cache_hits += 1
                return hit[1]
            data = None
            for attempt in (1, 2):  # one retry on transient timeouts / network errors
                try:
                    self.requests_made += 1
                    data = await asyncio.to_thread(
                        self._get_sync, "/v1/candles", {"venue": VENUE, "symbol": symbol, "tf": tf, "limit": limit})
                    break
                except FeedError as e:
                    self.last_error = str(e)
                    log.warning("OTCharts candles %s tf=%s attempt %d failed: %s", symbol, tf, attempt, e)
                    if attempt == 1 and ("Timeout" in str(e) or "URLError" in str(e) or "HTTP 5" in str(e)):
                        await asyncio.sleep(0.5)
                        continue
                    return []
            if data is None:
                return []
        bars = []
        for c in data.get("candles", []):
            try:
                bars.append({"t": int(c["time"]), "o": float(c["open"]), "h": float(c["high"]),
                             "l": float(c["low"]), "c": float(c["close"]), "n": 1})
            except Exception:
                continue
        bars.sort(key=lambda b: b["t"])
        if bars:
            bars = bars[:-1]  # newest bar may still be forming -> closed candles only
        if expiry in (10, 15):
            # OTCharts serves 5s bars for these expiries; fold them into closed OHLC buckets.
            need = expiry // 5
            agg = aggregate(bars, expiry)
            if agg and agg[-1]["n"] < need:
                agg = agg[:-1]  # incomplete trailing bucket
            bars = agg
        self._candles[ck] = (time.time(), bars)
        self.last_error = None
        return bars

    def scan_universe(self, symbols: List[str]) -> List[str]:
        if len(symbols) <= SMALL_TIER_MAX:
            return list(symbols)
        by_upper = {s.upper().lstrip("#"): s for s in symbols}
        picked = [by_upper[p] for p in LIQUID_FX if p in by_upper]
        if len(picked) < SCAN_BATCH:
            fx = re.compile(r"^[A-Z]{6}_OTC$")
            for s in symbols:
                if len(picked) >= SCAN_BATCH:
                    break
                if s not in picked and fx.match(s.upper().lstrip("#")):
                    picked.append(s)
        if not picked:
            picked = list(symbols)
        return picked[:SCAN_BATCH]

    async def candles_many(self, symbols: List[str], expiry: int) -> Dict[str, List[dict]]:
        results = await asyncio.gather(*(self.candles(s, expiry) for s in symbols))
        return dict(zip(symbols, results))

    def payout(self, symbol: str) -> Optional[int]:
        for k in (symbol, "#" + symbol.lstrip("#")):
            if k in self.symbol_info:
                return self.symbol_info[k].get("payout")
        for k, v in self.symbol_info.items():
            if k.lstrip("#") == symbol.lstrip("#"):
                return v.get("payout")
        return None

    def info(self, symbol: str) -> Optional[dict]:
        for k, v in self.symbol_info.items():
            if k.lstrip("#") == symbol.lstrip("#"):
                return v
        return None

    def status(self) -> dict:
        return {
            "key_configured": bool(api_key()),
            "symbols": len(self.symbols),
            "all_symbols": len(self.all_symbols),
            "last_error": self.last_error,
            "requests_made": self.requests_made,
            "cache_hits": self.cache_hits,
        }


PocketOptionFeed = OTChartsFeed
