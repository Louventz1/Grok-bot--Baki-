"""Exact 5-factor strategy engine for Grok Trading.

Factors (computed on closed candles of the selected timeframe):
  1. Momentum (bp)          (close_now - close_lookback) / close_lookback * 10000
  2. Micro-trend (bp + R^2) OLS regression on recent closes; fitted change over the window in bp + R^2
  3. RSI(5)                 Wilder RSI, period 5
  4. Stochastic(5,3)        %K over 5 candles, %D = SMA(3) of %K
  5. MACD(3,6,3)            EMA(3) - EMA(6), signal EMA(3); MACD line reported in bp
  6. Factor match X/5       number of factors aligned with the candidate direction
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

MOMENTUM_LOOKBACK = 5      # candles back for momentum
TREND_WINDOW = 10          # closes used for the regression
STRONG_R2 = 0.60           # minimum R^2 for the micro-trend factor to count as aligned
MIN_FACTOR_MATCH = 4       # minimum aligned factors (4/5 or 5/5) required to send a signal
MIN_CANDLES = 15           # minimum closed candles required to evaluate a pair


def momentum_bp(closes: Sequence[float], lookback: int = MOMENTUM_LOOKBACK) -> float:
    if len(closes) < lookback + 1:
        raise ValueError("not enough closes for momentum")
    now = closes[-1]
    past = closes[-1 - lookback]
    if past == 0:
        return 0.0
    return (now - past) / past * 10000.0


def linreg(values: Sequence[float]):
    """Return (slope, intercept, r2) of OLS fit of values against 0..n-1."""
    n = len(values)
    if n < 2:
        raise ValueError("need at least 2 values for regression")
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(values) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in values)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, values))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    if syy == 0:
        r2 = 0.0  # flat series: no trend to explain
    else:
        r2 = (sxy * sxy) / (sxx * syy) if sxx else 0.0
    r2 = max(0.0, min(1.0, r2))
    return slope, intercept, r2


def micro_trend(closes: Sequence[float], window: int = TREND_WINDOW):
    """Return (trend_bp, r2). trend_bp = fitted change from first to last point of the window, in bp."""
    vals = list(closes[-window:])
    if len(vals) < 3:
        raise ValueError("not enough closes for micro-trend")
    slope, intercept, r2 = linreg(vals)
    n = len(vals)
    start = intercept
    end = intercept + slope * (n - 1)
    base = sum(vals) / n
    trend_bp = (end - start) / base * 10000.0 if base else 0.0
    return trend_bp, r2


def rsi(closes: Sequence[float], period: int = 5) -> float:
    if len(closes) < period + 1:
        raise ValueError("not enough closes for RSI")
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0 and avg_gain == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def stochastic(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float],
               k_period: int = 5, d_period: int = 3):
    """Return (%K, %D) for Stochastic(5,3)."""
    n = len(closes)
    if n < k_period + d_period - 1 or len(highs) != n or len(lows) != n:
        raise ValueError("not enough candles for Stochastic")
    ks = []
    for end in range(n - d_period + 1, n + 1):
        hh = max(highs[end - k_period:end])
        ll = min(lows[end - k_period:end])
        c = closes[end - 1]
        ks.append(50.0 if hh == ll else (c - ll) / (hh - ll) * 100.0)
    k = ks[-1]
    d = sum(ks) / len(ks)
    return k, d


def ema(values: Sequence[float], period: int) -> List[float]:
    if len(values) < period:
        raise ValueError("not enough values for EMA")
    alpha = 2.0 / (period + 1)
    out = [sum(values[:period]) / period]
    for v in values[period:]:
        out.append(alpha * v + (1 - alpha) * out[-1])
    return out


def macd(closes: Sequence[float], fast: int = 3, slow: int = 6, signal: int = 3):
    """Return (macd_line, signal_line, histogram) in price units."""
    if len(closes) < slow + signal:
        raise ValueError("not enough closes for MACD")
    ef = ema(closes, fast)
    es = ema(closes, slow)
    # align: ef starts at index fast-1, es at slow-1
    offset = (slow - 1) - (fast - 1)
    line = [f - s for f, s in zip(ef[offset:], es)]
    sig = ema(line, signal)
    hist = line[-1] - sig[-1]
    return line[-1], sig[-1], hist


@dataclass
class Factors:
    momentum: float
    trend: float
    r2: float
    rsi: float
    stoch_k: float
    stoch_d: float
    macd_bp: float
    macd_line_bp: float
    macd_hist_bp: float = 0.0


@dataclass
class Evaluation:
    pair: str
    direction: str            # "UP" or "DOWN"
    match: int                # 0..5
    factors: Factors
    aligned: List[bool] = field(default_factory=list)
    candles: int = 0
    last_close: float = 0.0
    last_open: float = 0.0
    last_candle_ts: float = 0.0
    candle_confirmed: bool = True   # latest closed candle moves in the signal direction
    clean: bool = True              # match >= MIN_FACTOR_MATCH and candle confirmed
    reason: str = ""                # why it is not clean
    setup: str = "factors"          # "factors" or "reversal" (10s candle reversal)


def compute_factors(candles: Sequence[dict]) -> Factors:
    closes = [c["c"] for c in candles]
    highs = [c["h"] for c in candles]
    lows = [c["l"] for c in candles]
    mom = momentum_bp(closes)
    trend, r2 = micro_trend(closes)
    r = rsi(closes, 5)
    k, d = stochastic(highs, lows, closes, 5, 3)
    line, sig, hist = macd(closes, 3, 6, 3)
    price = closes[-1]
    def bp(v):
        x = v / price * 10000.0 if price else 0.0
        return 0.0 if abs(x) < 1e-9 else x  # kill floating-point dust on flat MACD
    return Factors(
        momentum=mom, trend=trend, r2=r2, rsi=r, stoch_k=k, stoch_d=d,
        macd_bp=bp(line),          # MACD(3,6,3) line reported in bp
        macd_line_bp=bp(line),
        macd_hist_bp=bp(hist),
    )


def alignment(f: Factors, direction: str, strong_r2: float = STRONG_R2) -> List[bool]:
    if direction == "UP":
        return [
            f.momentum > 0,
            f.trend > 0 and f.r2 >= strong_r2,
            f.rsi > 50,
            (f.stoch_k >= f.stoch_d and f.stoch_k > 50) or f.stoch_k >= 80,
            f.macd_bp > 0 and f.macd_hist_bp >= 0,
        ]
    return [
        f.momentum < 0,
        f.trend < 0 and f.r2 >= strong_r2,
        f.rsi < 50,
        (f.stoch_k <= f.stoch_d and f.stoch_k < 50) or f.stoch_k <= 20,
        f.macd_bp < 0 and f.macd_hist_bp <= 0,
    ]


def _blank_factors() -> Factors:
    return Factors(
        momentum=0.0, trend=0.0, r2=0.0, rsi=50.0, stoch_k=50.0, stoch_d=50.0,
        macd_bp=0.0, macd_line_bp=0.0, macd_hist_bp=0.0,
    )


def candle_move_bp(open_: float, close: float) -> float:
    if not open_:
        return 0.0
    return (close - open_) / open_ * 10000.0


def evaluate_10s_reversal(pair: str, candles: Sequence[dict]) -> Optional[Evaluation]:
    """10s mode: fade the latest closed 10-second candle. A flat doji is not a setup."""
    if not candles:
        return None
    last = candles[-1]
    o, c = float(last["o"]), float(last["c"])
    if c > o:
        direction, clean, reason = "DOWN", True, ""
    elif c < o:
        direction, clean, reason = "UP", True, ""
    else:
        direction, clean, reason = "UP", False, "doji"
    return Evaluation(
        pair=pair, direction=direction, match=0, factors=_blank_factors(), aligned=[],
        candles=len(candles), last_close=c, last_open=o, last_candle_ts=last["t"],
        candle_confirmed=clean, clean=clean, reason=reason, setup="reversal",
    )


def evaluate(pair: str, candles: Sequence[dict], tf: Optional[int] = None) -> Optional[Evaluation]:
    """Evaluate one pair. tf == 10 uses the 10s candle-reversal rule; every other expiry uses the 5-factor engine."""
    if tf == 10:
        return evaluate_10s_reversal(pair, candles)
    if len(candles) < MIN_CANDLES:
        return None
    f = compute_factors(candles)
    up = alignment(f, "UP")
    down = alignment(f, "DOWN")
    su, sd = sum(up), sum(down)
    if su > sd:
        direction, aligned = "UP", up
    elif sd > su:
        direction, aligned = "DOWN", down
    else:
        # tie-break on momentum, then micro-trend, then MACD
        score = f.momentum if f.momentum != 0 else (f.trend if f.trend != 0 else f.macd_bp)
        direction, aligned = ("UP", up) if score >= 0 else ("DOWN", down)
    last = candles[-1]
    o, c = last["o"], last["c"]
    confirmed = (c > o) if direction == "UP" else (c < o)
    match = sum(aligned)
    reason = ""
    if match < MIN_FACTOR_MATCH:
        reason = "weak"
    elif not confirmed:
        reason = "doji" if c == o else "reversal"
    return Evaluation(pair=pair, direction=direction, match=match, factors=f, aligned=aligned,
                      candles=len(candles), last_close=c, last_open=o, last_candle_ts=last["t"],
                      candle_confirmed=confirmed, clean=(match >= MIN_FACTOR_MATCH and confirmed), reason=reason,
                      setup="factors")


def rank_key(e: Evaluation):
    """Highest factor match, then highest R^2, then strongest |momentum|."""
    return (e.match, e.factors.r2, abs(e.factors.momentum))


def scan(pairs_candles: dict) -> List[Evaluation]:
    """Evaluate every pair with enough live candles and return them best-first."""
    out = []
    for pair, candles in pairs_candles.items():
        e = evaluate(pair, candles)
        if e is not None and e.clean:
            out.append(e)
    out.sort(key=rank_key, reverse=True)
    return out
