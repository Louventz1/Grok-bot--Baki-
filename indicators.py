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
MIN_CANDLES_5S = 30        # 8-indicator read needs MACD(12,20,9) history; EMA 200 falls back if shorter
MIN_CANDLES_8 = MIN_CANDLES_5S
EIGHT_INDICATOR_TFS = (5, 10, 15, 60)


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
    setup: str = "factors"          # "factors", "reversal" (10s), or "next_candle" (5s)
    confidence: float = 0.0         # 5s next-candle confidence, 55–95
    readout: dict = field(default_factory=dict)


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


def _return_bp(closes: Sequence[float], lookback: int) -> float:
    if len(closes) < lookback + 1 or closes[-1 - lookback] == 0:
        return 0.0
    return (closes[-1] - closes[-1 - lookback]) / closes[-1 - lookback] * 10000.0


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def ema_last(closes: Sequence[float], period: int) -> float:
    """Latest EMA. Uses the longest available period when fewer bars exist than requested."""
    use = min(int(period), len(closes))
    if use < 1:
        raise ValueError("not enough closes for EMA")
    if use == 1:
        return float(closes[-1])
    return float(ema(closes, use)[-1])


def roc(closes: Sequence[float], period: int = 10) -> float:
    """Rate of change in percent: (close - close[n bars ago]) / close[n bars ago] * 100."""
    if len(closes) < period + 1 or closes[-1 - period] == 0:
        raise ValueError("not enough closes for ROC")
    past = closes[-1 - period]
    return (closes[-1] - past) / past * 100.0


def atr(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14) -> float:
    """Wilder ATR."""
    n = len(closes)
    if n < period + 1 or len(highs) != n or len(lows) != n:
        raise ValueError("not enough candles for ATR")
    trs = []
    for i in range(1, n):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def atr_percent(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14) -> float:
    value = atr(highs, lows, closes, period)
    price = closes[-1]
    return (value / price * 100.0) if price else 0.0


def adx_di(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14):
    """Return (ADX, +DI, -DI) with Wilder smoothing."""
    n = len(closes)
    if n < period * 2 or len(highs) != n or len(lows) != n:
        raise ValueError("not enough candles for ADX")
    plus_dm, minus_dm, trs = [], [], []
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))

    def wilder(values):
        smoothed = sum(values[:period])
        out = [smoothed]
        for v in values[period:]:
            smoothed = smoothed - (smoothed / period) + v
            out.append(smoothed)
        return out

    sm_tr = wilder(trs)
    sm_plus = wilder(plus_dm)
    sm_minus = wilder(minus_dm)
    dxs = []
    plus_di = minus_di = 0.0
    for tr, p, m in zip(sm_tr, sm_plus, sm_minus):
        plus_di = 0.0 if tr == 0 else 100.0 * p / tr
        minus_di = 0.0 if tr == 0 else 100.0 * m / tr
        denom = plus_di + minus_di
        dxs.append(0.0 if denom == 0 else 100.0 * abs(plus_di - minus_di) / denom)
    if len(dxs) < period:
        raise ValueError("not enough DX values for ADX")
    adx = sum(dxs[:period]) / period
    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period
    return adx, plus_di, minus_di


def bollinger(closes: Sequence[float], period: int = 20, mult: float = 2.0):
    """Return (middle SMA, upper, lower, percent position 0..1)."""
    if len(closes) < period:
        raise ValueError("not enough closes for Bollinger Bands")
    window = list(closes[-period:])
    mid = sum(window) / period
    var = sum((x - mid) ** 2 for x in window) / period
    std = var ** 0.5
    upper = mid + mult * std
    lower = mid - mult * std
    width = upper - lower
    pos = 0.5 if width == 0 else (closes[-1] - lower) / width
    return mid, upper, lower, pos


def five_second_readout(candles: Sequence[dict]) -> dict:
    """Compute the 8-indicator 5s background setup from live closed candles."""
    closes = [float(c["c"]) for c in candles]
    highs = [float(c["h"]) for c in candles]
    lows = [float(c["l"]) for c in candles]
    price = closes[-1]
    ema_fast_period = 50 if len(closes) >= 50 else len(closes)
    ema_slow_period = 200 if len(closes) >= 200 else len(closes)
    ema_fast = ema_last(closes, 50)
    ema_slow = ema_last(closes, 200)
    roc_period = 10 if len(closes) > 10 else max(1, len(closes) - 1)
    roc_value = roc(closes, roc_period)
    rsi_period = 14 if len(closes) > 14 else max(2, len(closes) - 1)
    rsi_value = rsi(closes, rsi_period)
    atr_period = 14 if len(closes) > 14 else max(2, len(closes) - 1)
    atr_pct = atr_percent(highs, lows, closes, atr_period)
    if len(closes) >= 28:
        adx, plus_di, minus_di = adx_di(highs, lows, closes, 14)
    else:
        adx, plus_di, minus_di = 0.0, 0.0, 0.0
    macd_line, macd_signal, macd_hist = macd(closes, 12, 20, 9)
    bb_mid, bb_upper, bb_lower, bb_pos = bollinger(closes, 20, 2.0)
    return {
        "price": price,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "ema_fast_period": ema_fast_period,
        "ema_slow_period": ema_slow_period,
        "ema_fallback": len(closes) < 200,
        "roc": roc_value,
        "roc_period": roc_period,
        "rsi": rsi_value,
        "atr_pct": atr_pct,
        "adx": adx,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "macd_line": macd_line,
        "macd_signal": macd_signal,
        "macd_hist": macd_hist,
        "bb_mid": bb_mid,
        "bb_upper": bb_upper,
        "bb_lower": bb_lower,
        "bb_pos": bb_pos,
        "trend": trend_label(ema_fast, ema_slow, price),
    }


def trend_label(ema_fast: float, ema_slow: float, price: float) -> str:
    """Plain trend word from EMA 50 vs the long EMA, with price vs EMA 50 on a tie."""
    if ema_fast > ema_slow:
        return "Uptrend"
    if ema_fast < ema_slow:
        return "Downtrend"
    return "Uptrend" if price >= ema_fast else "Downtrend"


def evaluate_5s_next_candle(pair: str, candles: Sequence[dict]) -> Optional[Evaluation]:
    """5s mode: always predict the next 5-second candle from the 8-indicator background setup.

    No clean-setup rejection. Returns None only when there are not enough live candles.
    """
    if len(candles) < MIN_CANDLES_5S:
        return None
    read = five_second_readout(candles)
    score = 0.0

    # 1. Trend — EMA 50 / EMA 200 (or longest available fallback).
    if read["price"] > read["ema_slow"] and read["ema_fast"] > read["ema_slow"]:
        score += 1.4
    elif read["price"] < read["ema_slow"] and read["ema_fast"] < read["ema_slow"]:
        score -= 1.4
    elif read["ema_fast"] > read["ema_slow"]:
        score += 0.6
    elif read["ema_fast"] < read["ema_slow"]:
        score -= 0.6

    # 2. Momentum — ROC.
    score += 1.1 if read["roc"] > 0 else (-1.1 if read["roc"] < 0 else 0.0)

    # 3. RSI 14: extremes override the midline.
    if read["rsi"] < 30:
        score += 1.0
    elif read["rsi"] > 70:
        score -= 1.0
    elif read["rsi"] > 50:
        score += 0.8
    elif read["rsi"] < 50:
        score -= 0.8

    # 5. ADX / DI. Stronger weight when ADX >= 20.
    di_weight = 1.3 if read["adx"] >= 20 else 0.7
    if read["plus_di"] > read["minus_di"]:
        score += di_weight
    elif read["minus_di"] > read["plus_di"]:
        score -= di_weight

    # 6. MACD 12/20/9.
    score += 1.0 if read["macd_hist"] > 0 else (-1.0 if read["macd_hist"] < 0 else 0.0)
    score += 0.4 if read["macd_line"] > 0 else (-0.4 if read["macd_line"] < 0 else 0.0)

    # 7. Bollinger Bands: bounce at the bands, otherwise position versus the middle.
    if read["price"] <= read["bb_lower"]:
        score += 1.0
    elif read["price"] >= read["bb_upper"]:
        score -= 1.0
    elif read["price"] > read["bb_mid"]:
        score += 0.5
    elif read["price"] < read["bb_mid"]:
        score -= 0.5

    # Latest candle body as a small tie-break input, never a rejection gate.
    last = candles[-1]
    body = float(last["c"]) - float(last["o"])
    if body > 0:
        score += 0.25
    elif body < 0:
        score -= 0.25

    if score > 0:
        direction = "UP"
    elif score < 0:
        direction = "DOWN"
    else:
        prev = candles[-2]
        if float(last["c"]) > float(last["o"]):
            direction = "UP"
        elif float(last["c"]) < float(last["o"]):
            direction = "DOWN"
        elif float(last["c"]) >= float(prev["c"]):
            direction = "UP"
        else:
            direction = "DOWN"

    # 4. ATR% scales conviction only. Flat markets dampen confidence; they never block the signal.
    agreement = _clamp(abs(score) / 7.0, 0.0, 1.0)
    confidence = 55.0 + agreement * 40.0
    if read["atr_pct"] < 0.01:
        confidence = 55.0 + (confidence - 55.0) * 0.55
    elif read["atr_pct"] >= 0.04:
        confidence = min(95.0, confidence + 4.0)
    confidence = _clamp(confidence, 55.0, 95.0)

    # Keep the legacy factor snapshot populated for callers that still read it.
    factors = compute_factors(candles) if len(candles) >= MIN_CANDLES else _blank_factors()
    return Evaluation(
        pair=pair, direction=direction, match=0, factors=factors, aligned=[],
        candles=len(candles), last_close=float(last["c"]), last_open=float(last["o"]),
        last_candle_ts=last["t"], candle_confirmed=True, clean=True, reason="",
        setup="next_candle", confidence=round(confidence, 1), readout=read,
    )


def evaluate(pair: str, candles: Sequence[dict], tf: Optional[int] = None) -> Optional[Evaluation]:
    """Evaluate one pair.

    tf in (5, 10, 15, 60) uses the 8-indicator next-candle setup with no clean-setup gate.
    30s and 5m use the 5-factor engine.
    """
    if tf in EIGHT_INDICATOR_TFS:
        return evaluate_5s_next_candle(pair, candles)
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
