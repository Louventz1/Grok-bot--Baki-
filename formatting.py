"""Caption + keyboard layout for Grok Trading signals."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from indicators import Evaluation, candle_move_bp

TZ = ZoneInfo("America/Port-au-Prince")
EXPIRIES = {5: "5 sec", 10: "10 sec", 15: "15 sec", 30: "30 sec", 60: "1 min", 300: "5 min"}
EXPIRY_BUTTONS = [(5, "5s"), (10, "10s"), (15, "15s"), (30, "30s"), (60, "1m"), (300, "5m")]
DISCLAIMER = "⚠️ Trading involves risk. Signals do not guarantee profit and are not investment advice."
PAGE_SIZE = 8


# --- Stateless callback_data -------------------------------------------------
# Render's free tier spins down when idle and restarts with empty memory, so the
# selected pair and expiry are carried inside each inline button's callback_data
# (Telegram allows at most 64 bytes). Older buttons without that state keep working.
CALLBACK_LIMIT = 64


def _pair_token(pair: Optional[str]) -> Optional[str]:
    if not pair:
        return None
    p = str(pair).strip().lstrip("#")
    if not p or ":" in p:
        return None
    return p


def _fit(data: str, fallback: str) -> str:
    return data if len(data.encode("utf-8")) <= CALLBACK_LIMIT else fallback


def cb_new(tf: Optional[int] = None, pair: Optional[str] = None) -> str:
    p = _pair_token(pair)
    if p and tf is not None:
        return _fit(f"new:{p}:{int(tf)}", "new")
    return "new"


def cb_exp(sec: int, pair: Optional[str] = None) -> str:
    p = _pair_token(pair)
    if p:
        return _fit(f"exp:{int(sec)}:{p}", f"exp:{int(sec)}")
    return f"exp:{int(sec)}"


def cb_pair(pair: str, tf: Optional[int] = None) -> str:
    p = str(pair).strip().lstrip("#")
    legacy = f"pair:{p}"
    if tf is not None:
        return _fit(f"pair:{p}:{int(tf)}", legacy)
    return legacy


def cb_refresh(tf: Optional[int] = None) -> str:
    if tf is None:
        return "refresh"
    return _fit(f"refresh:{int(tf)}", "refresh")


def cb_pairs(page: int, tf: Optional[int] = None, pair: Optional[str] = None) -> str:
    if tf is None:
        return f"pairs:{int(page)}"
    p = _pair_token(pair)
    if p:
        fitted = _fit(f"pairs:{int(page)}:{int(tf)}:{p}", f"pairs:{int(page)}:{int(tf)}")
        return fitted
    return _fit(f"pairs:{int(page)}:{int(tf)}", f"pairs:{int(page)}")


def parse_callback(data: str) -> dict:
    """Decode callback_data, old or stateless.

    Returns {"action", "pair", "tf", "page", "sec"}. Missing pieces are None.
    "tf" is the expiry carried by the button; for exp buttons "sec" is the tapped expiry.
    """
    data = data or ""
    out = {"action": data, "pair": None, "tf": None, "page": None, "sec": None}
    parts = data.split(":")
    head = parts[0]
    rest = parts[1:]

    def as_int(x):
        try:
            return int(x)
        except (TypeError, ValueError):
            return None

    if data == "new":
        out["action"] = "new"
    elif head == "new":
        out["action"] = "new"
        if len(rest) >= 1 and rest[0]:
            out["pair"] = rest[0]
        if len(rest) >= 2:
            out["tf"] = as_int(rest[1])
    elif head == "exp":
        out["action"] = "exp"
        if rest:
            out["sec"] = as_int(rest[0])
        if len(rest) >= 2 and rest[1]:
            out["pair"] = rest[1]
    elif head == "pair":
        out["action"] = "pair"
        if rest:
            out["pair"] = rest[0] or None
        if len(rest) >= 2:
            out["tf"] = as_int(rest[1])
    elif head == "pairs":
        out["action"] = "pairs"
        if rest:
            out["page"] = as_int(rest[0])
        if len(rest) >= 2:
            out["tf"] = as_int(rest[1])
        if len(rest) >= 3 and rest[2]:
            out["pair"] = rest[2]
    elif head == "refresh" or data == "refresh":
        out["action"] = "refresh"
        if rest:
            out["tf"] = as_int(rest[0])
    elif data in ("noop", "best"):
        out["action"] = data
    return out


def expiry_label(tf: int) -> str:
    return EXPIRIES.get(tf, f"{tf} sec")


def signed_bp(x: float) -> str:
    s = f"{x:+.2f}"
    if s in ("-0.00",):
        s = "+0.00"
    return f"{s} bp"


def local_time_str(when: Optional[datetime] = None) -> str:
    when = when or datetime.now(TZ)
    if when.tzinfo is None:
        when = when.replace(tzinfo=TZ)
    return when.astimezone(TZ).strftime("%H:%M:%S")


def format_caption(ev: Evaluation, tf: int, when: Optional[datetime] = None) -> str:
    direction = "📈 Direction: UP (CALL)" if ev.direction == "UP" else "📉 Direction: DOWN (PUT)"
    head = [
        f"📊 Signal for {ev.pair}",
        f"⏱️ Expiry: {expiry_label(tf)}",
        direction,
        f"🕒 Time: {local_time_str(when)}",
        "",
    ]
    if tf in (5, 10, 15, 60) or ev.setup == "next_candle":
        r = ev.readout or {}
        trend = r.get("trend")
        if trend not in ("Uptrend", "Downtrend"):
            ema_fast = float(r.get("ema_fast") or 0)
            ema_slow = float(r.get("ema_slow") or 0)
            price = float(r.get("price") or 0)
            if ema_fast > ema_slow or (ema_fast == ema_slow and price >= ema_fast):
                trend = "Uptrend"
            else:
                trend = "Downtrend"
        trend_mark = "📈" if trend == "Uptrend" else "📉"
        return "\n".join(head + [
            "8-indicator setup",
            f"Trend (EMA 50/200): {trend} {trend_mark}",
            f"ROC({int(r.get('roc_period') or 10)}): {r.get('roc', 0):+.3f}%",
            f"RSI(14): {r.get('rsi', 0):.1f}",
            f"ATR%(14): {r.get('atr_pct', 0):.3f}%",
            f"ADX(14): {r.get('adx', 0):.1f} · +DI {r.get('plus_di', 0):.1f} · -DI {r.get('minus_di', 0):.1f}",
            f"MACD(12,20,9): hist {r.get('macd_hist', 0):+.6f}",
            f"Bollinger(20,2): pos {r.get('bb_pos', 0):.2f}",
            f"Confidence: {ev.confidence:.0f}%",
            "",
            DISCLAIMER,
        ])
    if tf == 10 or ev.setup == "reversal":
        closed = "Higher" if ev.last_close > ev.last_open else "Lower"
        action = "SELL" if ev.direction == "DOWN" else "BUY"
        move = candle_move_bp(ev.last_open, ev.last_close)
        return "\n".join(head + [
            "10s candle reversal",
            f"Previous 10s candle closed {closed} → {action}",
            f"Open: {ev.last_open}",
            f"Close: {ev.last_close}",
            f"Candle move: {signed_bp(move)}",
            "",
            DISCLAIMER,
        ])
    f = ev.factors
    return "\n".join(head + [
        f"Momentum: {signed_bp(f.momentum)}",
        f"Micro-trend: {signed_bp(f.trend)} (R² {f.r2:.2f})",
        f"RSI(5): {f.rsi:.1f}",
        f"Stochastic(5,3): K {f.stoch_k:.1f}, D {f.stoch_d:.1f}",
        f"MACD(3,6,3): {signed_bp(f.macd_bp)}",
        f"Factor match: {ev.match}/5",
        "",
        DISCLAIMER,
    ])


def signal_keyboard(tf: int, pair: Optional[str] = None) -> InlineKeyboardMarkup:
    def exp_btn(sec: int, label: str):
        text = f"✅ ⏱️ {label}" if tf == sec else f"⏱️ {label}"
        return InlineKeyboardButton(text, callback_data=cb_exp(sec, pair))
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 New signal", callback_data=cb_new(tf, pair))],
        [InlineKeyboardButton("🔄 Change pair", callback_data=cb_pairs(0, tf if pair else None, pair))],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[:3]],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[3:]],
    ])


def pairs_keyboard(pairs: List[str], page: int = 0, current: Optional[str] = None,
                   auto: bool = False, tf: Optional[int] = None) -> InlineKeyboardMarkup:
    pages = max(1, (len(pairs) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    rows = []
    chunk = pairs[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    row: List[InlineKeyboardButton] = []
    for p in chunk:
        label = ("✅ " if p == current else "") + p
        row.append(InlineKeyboardButton(label, callback_data=cb_pair(p, tf)))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=cb_pairs(page - 1, tf, current)))
    nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=cb_pairs(page + 1, tf, current)))
    rows.append(nav)
    return InlineKeyboardMarkup(rows)


def expiry_keyboard(tf: int, pair: Optional[str] = None) -> InlineKeyboardMarkup:
    def b(sec: int, label: str):
        return InlineKeyboardButton((f"✅ ⏱️ {label}" if tf == sec else f"⏱️ {label}"), callback_data=cb_exp(sec, pair))
    return InlineKeyboardMarkup([
        [b(sec, label) for sec, label in EXPIRY_BUTTONS[:3]],
        [b(sec, label) for sec, label in EXPIRY_BUTTONS[3:]],
    ])


def no_setup_keyboard(tf: int, pair: Optional[str] = None) -> InlineKeyboardMarkup:
    def exp_btn(sec: int, label: str):
        text = f"✅ ⏱️ {label}" if tf == sec else f"⏱️ {label}"
        return InlineKeyboardButton(text, callback_data=cb_exp(sec, pair))
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Try again", callback_data=cb_new(tf, pair))],
        [InlineKeyboardButton("🔄 Change pair", callback_data=cb_pairs(0, tf if pair else None, pair))],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[:3]],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[3:]],
    ])


def no_setup_text(pair: str, match: int, reason: str, tf: int) -> str:
    if reason in ("reversal", "doji"):
        what = "latest candle closed against it" if reason == "reversal" else "latest candle is a flat doji"
        detail = f"{match}/5 factors aligned, but the {what}"
    else:
        detail = f"{match}/5 factors aligned — choppy/weak"
    return (f"⏸️ No clean setup on {pair} ({detail}). "
            "Wait for the next candle or tap 📊 Try again / 🔄 Change pair.")


def expiry_row_buttons(tf: int, pair: Optional[str] = None):
    return [InlineKeyboardButton((f"✅ ⏱️ {label}" if tf == sec else f"⏱️ {label}"), callback_data=cb_exp(sec, pair))
            for sec, label in EXPIRY_BUTTONS]


def picker_keyboard(pairs: List[str], page: int, tf: int, current: Optional[str] = None,
                    with_expiry: bool = True) -> InlineKeyboardMarkup:
    """Pair picker: optional expiry bar on top, pairs 2 per row, pagination."""
    base = pairs_keyboard(pairs, page, current, tf=tf).inline_keyboard
    rows = [list(r) for r in base]
    if with_expiry:
        btns = expiry_row_buttons(tf, current)
        rows = [btns[:3], btns[3:]] + rows
    return InlineKeyboardMarkup(rows)


def clean_pairs_header(tf: int, count: int) -> str:
    return f"Clean setup pairs (92% currency OTC · {expiry_label(tf)}): {count} ready"


def no_clean_pairs_text(tf: int) -> str:
    return f"⏸️ No 92% currency OTC pair has a clean setup for {expiry_label(tf)} right now."


def no_clean_pairs_keyboard(tf: int) -> InlineKeyboardMarkup:
    """Empty clean-setup picker: refresh (bypasses the short cache) plus the 5 expiry buttons."""
    def exp_btn(sec: int, label: str):
        text = f"✅ ⏱️ {label}" if tf == sec else f"⏱️ {label}"
        return InlineKeyboardButton(text, callback_data=cb_exp(sec))
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Refresh clean pairs", callback_data=cb_refresh(tf))],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[:3]],
        [exp_btn(sec, label) for sec, label in EXPIRY_BUTTONS[3:]],
    ])
