"""Grok Trading - Telegram OTC signal bot (signals only, live Pocket Option OTC data via OTCharts)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from telegram import InputFile, Update
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes
from telegram.request import HTTPXRequest
import httpx

from feed import OTChartsFeed, normalize_pair, is_currency_pair as feed_is_currency
from formatting import (EXPIRIES, clean_pairs_header, expiry_keyboard, expiry_label, format_caption,
                        no_clean_pairs_keyboard, no_clean_pairs_text, no_setup_keyboard,
                        picker_keyboard,
                        no_setup_text, pairs_keyboard, parse_callback,
                         signal_keyboard)
from indicators import MIN_CANDLES, MIN_CANDLES_5S, evaluate, scan

BASE = Path(__file__).resolve().parent
UP_IMG = BASE / "assets" / "up.jpg"
DOWN_IMG = BASE / "assets" / "down.jpg"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    stream=sys.stdout)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
log = logging.getLogger("grok.bot")


async def safe_answer(q, text=None):
    """Answer a callback query; ignore stale/expired queries so the action still runs."""
    try:
        await q.answer(text)
    except TelegramError as e:
        log.info("callback answer skipped: %s", e)

feed = OTChartsFeed()


@dataclass
class UserState:
    pair: Optional[str] = None   # None => no pair chosen yet (never auto-scan)
    tf: int = 5                  # default 5 sec

    @property
    def chosen(self) -> bool:
        return self.pair is not None


states: Dict[int, UserState] = {}


def state_for(chat_id: int) -> UserState:
    return states.setdefault(chat_id, UserState())


def display_pair(sym: str) -> str:
    return sym.lstrip("#")


async def compute_signal(st: UserState):
    """Fetch live OTCharts candles on demand and evaluate.

    Returns (evaluation_or_None, scanned_count, status) where status is one of:
      "ok"       clean setup (match >= 4/5 and latest candle confirms)
      "weak"     evaluated but not clean (single pair only)
      "nodata"   no live candles / unknown pair
    """
    if not st.chosen:
        return None, 0, "nopair"
    symbols = await feed.get_symbols()
    if not symbols:
        return None, 0, "nodata"
    pair = st.pair
    if pair not in symbols:
        match = [s for s in symbols if display_pair(s) == display_pair(pair)]
        if not match:
            return None, 0, "ineligible"
        pair = match[0]
    c = await feed.candles(pair, st.tf)
    if st.tf == 10:
        min_needed = 1
    elif st.tf == 5:
        min_needed = MIN_CANDLES_5S
    else:
        min_needed = MIN_CANDLES
    if len(c) < min_needed:
        return None, 1, "nodata"
    ev = evaluate(display_pair(pair), c, st.tf)
    if ev is None:
        return None, 1, "nodata"
    return ev, 1, ("ok" if ev.clean else "weak")


# Clean-setup picker: same evaluate() rules as a live signal, scanned concurrently.
CLEAN_SCAN_CONCURRENCY = 6
_clean_sem = asyncio.Semaphore(CLEAN_SCAN_CONCURRENCY)
_clean_cache: Dict[int, tuple] = {}  # tf -> (stored_at, rows)
_clean_inflight: Dict[int, asyncio.Future] = {}


def clean_cache_ttl(tf: int) -> float:
    return 5.0 if tf in (5, 10) else 8.0


def sort_clean_rows(rows: List[dict]) -> List[dict]:
    """5/5 first, then 4/5; alphabetical within a match tier."""
    return sorted(rows, key=lambda r: (-int(r["match"]), str(r["pair"])))


async def _evaluate_clean_pair(symbol: str, tf: int) -> Optional[dict]:
    """Fetch one pair's candles off the event loop and apply the signal clean-setup check."""
    async with _clean_sem:
        candles = await feed.candles(symbol, tf)
    min_needed = 1 if tf == 10 else MIN_CANDLES
    if len(candles) < min_needed:
        return None
    ev = evaluate(display_pair(symbol), candles, tf)
    if ev is None or not ev.clean:
        return None
    # 10s reversal setups have no factor score; keep them alphabetical via match 0.
    match = 0 if tf == 10 else ev.match
    return {"pair": display_pair(symbol), "match": match, "symbol": symbol}


async def clean_setup_pairs(tf: int, force: bool = False) -> List[dict]:
    """92% currency OTC pairs that currently pass the same clean-setup check used for signals."""
    now = time.time()
    hit = _clean_cache.get(tf)
    if not force and hit and now - hit[0] < clean_cache_ttl(tf):
        return [dict(r) for r in hit[1]]
    inflight = _clean_inflight.get(tf)
    if inflight is not None and not force:
        return [dict(r) for r in await inflight]
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _clean_inflight[tf] = fut
    try:
        symbols = await feed.list_symbols()
        results = await asyncio.gather(*(_evaluate_clean_pair(s, tf) for s in symbols))
        rows = sort_clean_rows([r for r in results if r])
        _clean_cache[tf] = (time.time(), rows)
        if not fut.done():
            fut.set_result(rows)
        log.info("clean picker tf=%s scanned=%s clean=%s force=%s", tf, len(symbols), len(rows), force)
        return [dict(r) for r in rows]
    except Exception as e:
        if not fut.done():
            fut.set_exception(e)
        raise
    finally:
        if _clean_inflight.get(tf) is fut:
            _clean_inflight.pop(tf, None)


def is_clean_picker_text(text: str) -> bool:
    text = text or ""
    return text.startswith((
        "👋 Welcome",
        "Pick an OTC pair",
        "🔄 Choose",
        "⚠️",
        "Clean setup pairs",
        "92% currency OTC pairs",
        "⏸️ No 92% currency OTC pair",
        "No live 92% currency OTC pairs",
    )) or "Clean setup pairs (92% currency OTC" in text or "92% currency OTC pairs" in text


def no_data_text(tf: int, pair: Optional[str] = None) -> str:
    s = feed.status()
    lines = ["⏳ No live Pocket Option OTC candles available right now, so no signal was generated.",
             "(Grok Trading never uses simulated or generated prices.)", ""]
    lines.append(f"OTCharts API key configured: {'yes' if s['key_configured'] else 'no'}")
    lines.append(f"Live OTC pairs from OTCharts: {s['symbols']}")
    if pair:
        lines.append(f"Selected pair: {display_pair(pair)} · Expiry: {expiry_label(tf)}")
    if s["last_error"]:
        lines.append(f"Last OTCharts error: {s['last_error']}")
    lines.append("")
    lines.append("Tap 📊 New signal to try again.")
    return "\n".join(lines)


async def safe_send(chat_id: int, coro_factory, what: str) -> bool:
    """Run a Telegram send/edit; log transient errors instead of crashing the handler."""
    try:
        await coro_factory()
        return True
    except TelegramError as e:
        log.warning("telegram %s failed for chat=%s: %s: %s", what, chat_id, type(e).__name__, e)
        return False


async def send_signal(chat_id: int, context: ContextTypes.DEFAULT_TYPE, st: UserState) -> None:
    tf = st.tf
    try:
        ev, _, status = await compute_signal(st)
    except Exception as e:
        log.warning("signal computation failed: %s: %s", type(e).__name__, e)
        ev, status = None, "nodata"
    bot = context.bot
    if status == "nopair":
        await prompt_pair(chat_id, context, st, PICK_FIRST)
        return
    if status == "ineligible":
        info = feed.info(st.pair or "")
        payout = feed.payout(st.pair or "")
        name = display_pair(st.pair or "")
        if info is None:
            why = "it is no longer listed by OTCharts"
        elif not feed_is_currency(info):
            why = "it is not a currency pair"
        elif payout is None:
            why = "its live payout is not available right now"
        else:
            why = f"its live payout is now {payout}% (only 92% pairs are used)"
        text = f"⚠️ {name} can't be used: {why}. Please pick another 92% currency pair:"
        st.pair = None
        log.info("pair ineligible chat=%s pair=%s reason=%s", chat_id, name, why)
        await prompt_pair(chat_id, context, st, text)
        return
    if status == "nodata":
        text = no_data_text(tf, st.pair)
        await safe_send(chat_id, lambda: bot.send_message(chat_id, text, reply_markup=no_setup_keyboard(tf, st.pair)), "no-data message")
        return
    if status == "weak":
        text = no_setup_text(ev.pair, ev.match, ev.reason, tf)
        log.info("no clean setup chat=%s pair=%s tf=%s dir=%s match=%s/5 reason=%s",
                 chat_id, ev.pair, tf, ev.direction, ev.match, ev.reason)
        await safe_send(chat_id, lambda: bot.send_message(chat_id, text, reply_markup=no_setup_keyboard(tf, st.pair)), "no-setup message")
        return
    caption = format_caption(ev, tf)
    img = UP_IMG if ev.direction == "UP" else DOWN_IMG

    async def _photo():
        with open(img, "rb") as fh:
            await bot.send_photo(chat_id, photo=InputFile(fh, filename=img.name), caption=caption,
                                 reply_markup=signal_keyboard(tf, st.pair))
    await safe_send(chat_id, _photo, "signal photo")
    log.info("signal chat=%s pair=%s tf=%s dir=%s match=%s/5", chat_id, ev.pair, tf, ev.direction, ev.match)


async def reject_pair(chat_id: int, context: ContextTypes.DEFAULT_TYPE, st: UserState, picked: str) -> None:
    info = feed.info(picked)
    payout = feed.payout(picked)
    name = display_pair(picked)
    if info is None:
        why = "it is no longer listed by OTCharts"
    elif not feed_is_currency(info):
        why = "it is not a currency pair"
    elif payout is None:
        why = "its live payout is not available right now"
    else:
        why = f"its live payout is now {payout}% (only 92% pairs are used)"
    log.info("pair rejected chat=%s pair=%s reason=%s", chat_id, name, why)
    await prompt_pair(chat_id, context, st, f"⚠️ {name} can't be used: {why}. Please pick a 92% currency pair:")


PICK_FIRST = "Pick an OTC pair first to get a signal:"


def pair_selected_text(st: UserState) -> str:
    return (f"✅ Pair selected: {display_pair(st.pair)}\n"
            f"⏱️ Expiry: {expiry_label(st.tf)}\n\n"
            "Tap 📊 New signal when ready, or 🔄 Change pair to switch.")


async def picker_view(st: UserState, prefix: str, page: int = 0, force: bool = False):
    """Build the pair picker for the active expiry.

    5s lists every live 92% currency OTC pair immediately. Other expiries keep the
    clean-setup filter (10s reversal, or the 5-factor gate on 30s/1m/5m).
    """
    cur = display_pair(st.pair) if st.pair else None
    if st.tf == 5:
        pairs = sorted(display_pair(s) for s in await feed.list_symbols())
        if not pairs:
            empty = "No live 92% currency OTC pairs available right now."
            body = f"{prefix}\n\n{empty}" if prefix else empty
            return body, no_clean_pairs_keyboard(st.tf), pairs
        header = f"92% currency OTC pairs · {expiry_label(st.tf)}: {len(pairs)}"
        body = f"{prefix}\n{header}" if prefix else header
        return body, picker_keyboard(pairs, page, st.tf, cur, True), pairs
    rows = await clean_setup_pairs(st.tf, force=force)
    pairs = [r["pair"] for r in rows]
    if not pairs:
        body = f"{prefix}\n\n{no_clean_pairs_text(st.tf)}" if prefix else no_clean_pairs_text(st.tf)
        return body, no_clean_pairs_keyboard(st.tf), pairs
    header = clean_pairs_header(st.tf, len(pairs))
    body = f"{prefix}\n{header}" if prefix else header
    return body, picker_keyboard(pairs, page, st.tf, cur, True), pairs


async def prompt_pair(chat_id: int, context: ContextTypes.DEFAULT_TYPE, st: UserState, text: str,
                      page: int = 0, with_expiry: bool = True, force: bool = False) -> None:
    body, kb, _pairs = await picker_view(st, text, page, force=force)
    await safe_send(chat_id, lambda: context.bot.send_message(chat_id, body, reply_markup=kb), "pair picker")


WELCOME = (
    "👋 Welcome to Grok Trading!\n\n"
    "I analyze live Pocket Option OTC pairs with a 5-factor engine:\n"
    "Momentum (bp) · Micro-trend (bp + R²) · RSI(5) · Stochastic(5,3) · MACD(3,6,3) → Factor match X/5\n\n"
    "1️⃣ Pick an OTC pair below\n"
    "2️⃣ Choose an expiry: 5s · 10s · 30s · 1m · 5m\n"
    "3️⃣ Tap 📊 New signal\n\n"
    "Commands: /pairs · /expiry · /status"
)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    st = UserState()  # fresh start: no pair chosen, no auto-scan, default expiry 5 sec
    states[chat_id] = st
    body, kb, _pairs = await picker_view(st, WELCOME + "\n\n👇 Select a clean-setup pair:")
    await safe_send(chat_id, lambda: update.effective_message.reply_text(body, reply_markup=kb), "start")


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Scanning all pairs was removed: /scan just opens the pair picker.
    st = state_for(update.effective_chat.id)
    await prompt_pair(update.effective_chat.id, context, st, PICK_FIRST)


async def cmd_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = state_for(update.effective_chat.id)
    await prompt_pair(update.effective_chat.id, context, st, "🔄 Choose a clean-setup pair (currency OTC, 92% payout):")


async def cmd_expiry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = state_for(update.effective_chat.id)
    await update.effective_message.reply_text(f"⏱️ Current expiry: {expiry_label(st.tf)}\nChoose a new expiry:",
                                              reply_markup=expiry_keyboard(st.tf, st.pair))


def quota_lines(u: Optional[dict]):
    if not u:
        return ["OTCharts plan/quota: unavailable"]
    out = [f"OTCharts plan: {u.get('planName') or u.get('plan') or 'unknown'}"]
    req = u.get("requests") or {}
    if req:
        per = req.get("per")
        out.append(f"OTCharts requests: {req.get('used', '?')} used · {req.get('remaining', '?')} remaining"
                   f" of {req.get('quota', '?')}" + (f" per {per}" if per else ""))
    return out


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = state_for(update.effective_chat.id)
    symbols = await feed.get_symbols()
    u = await feed.usage()
    s = feed.status()
    ok = bool(symbols) and not s["last_error"]
    lines = [
        "📡 Grok Trading status",
        f"Live feed: OTCharts (Pocket Option OTC) {'✅' if ok else '❌'}",
        f"OTCharts API key configured: {'yes' if s['key_configured'] else 'no'}",
        f"OTC pairs listed by OTCharts: {len(feed.all_symbols)}",
        f"Currency OTC pairs with 92% payout: {len(symbols)}",
    ]
    lines += quota_lines(u)
    lines += [
        f"OTCharts requests made by bot: {s['requests_made']} (cache hits {s['cache_hits']})",
        f"Selected pair: {display_pair(st.pair) if st.pair else 'none chosen yet'}",
        f"Selected expiry: {expiry_label(st.tf)}",
    ]
    if s["last_error"]:
        lines.append(f"Last OTCharts error: {s['last_error']}")
    await update.effective_message.reply_text("\n".join(lines))


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    chat_id = update.effective_chat.id
    st = state_for(chat_id)
    data = q.data or ""
    log.info("callback chat=%s data=%s", chat_id, data)
    parsed = parse_callback(data)
    action = parsed["action"]
    # Restore pair/expiry carried by the button (survives a fresh process after idle spin-down).
    if parsed["pair"] and action in ("new", "exp", "pairs"):
        st.pair = normalize_pair(parsed["pair"])
    if action != "exp" and parsed["tf"] in EXPIRIES:
        st.tf = parsed["tf"]
    # Acknowledge the tap immediately, before any OTCharts fetch, so the button never spins.
    if action == "noop":
        ack = None
    elif action == "pair":
        ack = "Pair selected"
    elif action == "exp":
        ack = "Expiry updated"
    else:
        ack = "Scanning live OTC pairs..."
    await safe_answer(q, ack)
    if action == "noop":
        return
    if action == "new":
        if not st.chosen:
            await prompt_pair(chat_id, context, st, PICK_FIRST)
            return
        await send_signal(chat_id, context, st)
        return
    if action == "refresh":
        if parsed["tf"] in EXPIRIES:
            st.tf = parsed["tf"]
        body, kb, _pairs = await picker_view(st, "🔄 Choose a clean-setup pair (currency OTC, 92% payout):", 0, force=True)
        msg = q.message
        if msg and not msg.photo:
            await safe_send(chat_id, lambda: q.edit_message_text(body, reply_markup=kb), "clean pairs refresh")
        else:
            await safe_send(chat_id, lambda: context.bot.send_message(chat_id, body, reply_markup=kb), "clean pairs refresh")
        return
    if action == "pairs":
        page = parsed["page"] if isinstance(parsed["page"], int) else 0
        msg_text = (q.message.text or "") if q.message else ""
        body, kb, _pairs = await picker_view(st, "🔄 Choose a clean-setup pair (currency OTC, 92% payout):", page)
        if is_clean_picker_text(msg_text) and q.message and not q.message.photo:
            # Keep the existing intro line when paging a picker that is already open.
            if msg_text.startswith("👋 Welcome"):
                body, kb, _pairs = await picker_view(st, WELCOME + "\n\n👇 Select a clean-setup pair:", page)
            await safe_send(chat_id, lambda: q.edit_message_text(body, reply_markup=kb), "pairs page edit")
        else:
            await safe_send(chat_id, lambda: context.bot.send_message(chat_id, body, reply_markup=kb), "pair picker")
        return
    if action == "best":
        # Old Scan ALL buttons: open the pair picker instead of scanning all pairs.
        await prompt_pair(chat_id, context, st, PICK_FIRST)
        return
    if action == "pair":
        # Selecting/changing a pair only saves it. No candle fetch, no signal.
        picked = normalize_pair(parsed["pair"] or "")
        if parsed["tf"] in EXPIRIES:
            st.tf = parsed["tf"]
        eligible = await feed.get_symbols()
        if eligible and not any(display_pair(x) == display_pair(picked) for x in eligible):
            # Old picker button for a pair that is not a 92% currency pair (anymore).
            await reject_pair(chat_id, context, st, picked)
            return
        st.pair = picked
        text = pair_selected_text(st)
        msg = q.message
        if msg and not msg.photo and (msg.text or "").startswith("✅ Pair selected:"):
            await safe_send(chat_id, lambda: q.edit_message_text(text, reply_markup=signal_keyboard(st.tf, st.pair)),
                            "pair selection edit")
        else:
            await safe_send(chat_id, lambda: context.bot.send_message(chat_id, text, reply_markup=signal_keyboard(st.tf, st.pair)),
                            "pair selection")
        log.info("pair selected chat=%s pair=%s tf=%s (no signal sent)", chat_id, st.pair, st.tf)
        return
    if action == "exp":
        # Expiry taps only change the expiry and move the ✅. They never fire a signal.
        tf = parsed["sec"] if isinstance(parsed["sec"], int) else 5
        if tf in EXPIRIES:
            st.tf = tf
        msg = q.message
        text = (msg.text or "") if msg else ""
        if msg and msg.photo:
            await safe_send(chat_id, lambda: q.edit_message_reply_markup(reply_markup=signal_keyboard(st.tf, st.pair)),
                            "expiry markup edit")
        elif text.startswith("✅ Pair selected:"):
            confirm = pair_selected_text(st)
            await safe_send(chat_id, lambda: q.edit_message_text(confirm, reply_markup=signal_keyboard(st.tf, st.pair)),
                            "expiry pair-selected edit")
        elif is_clean_picker_text(text) or text.startswith("⏸️ No 92% currency OTC pair"):
            # Expiry change on the picker re-filters clean setups for the new tf. No signal.
            prefix = WELCOME + "\n\n👇 Select a clean-setup pair:" if text.startswith("👋 Welcome") else "🔄 Choose a clean-setup pair (currency OTC, 92% payout):"
            if text.startswith("⚠️"):
                prefix = text.split("\n", 1)[0]
            body, kb, _pairs = await picker_view(st, prefix, 0)
            await safe_send(chat_id, lambda: q.edit_message_text(body, reply_markup=kb), "expiry picker edit")
        elif text.startswith("⏸️") or "No live Pocket Option" in text:
            await safe_send(chat_id, lambda: q.edit_message_reply_markup(reply_markup=no_setup_keyboard(st.tf, st.pair)),
                            "expiry markup edit")
        else:
            confirm = f"⏱️ Expiry set to {expiry_label(st.tf)}. Tap 📊 New signal when ready."
            await safe_send(chat_id, lambda: q.edit_message_text(confirm, reply_markup=expiry_keyboard(st.tf, st.pair)),
                            "expiry edit")
        return


# --- Polling health -----------------------------------------------------------
# The egress proxy can silently drop an in-flight getUpdates connection. httpx then
# waits for its read timeout, and PTB retries quietly at DEBUG level, so a stall
# leaves no log line. Short timeouts bound each stall; the watchdog below restarts
# the process if polling still makes no progress, and run_forever.sh relaunches it.
POLL_TIMEOUT = 5                 # getUpdates long-poll seconds
POLL_READ_TIMEOUT = 10           # extra read timeout; effective read timeout = 10 + 5 = 15 s
WATCHDOG_STALL_SECONDS = 25
_poll_beat = [time.monotonic()]


def mark_poll_alive() -> None:
    _poll_beat[0] = time.monotonic()


def poll_stalled(now: float, limit: float = WATCHDOG_STALL_SECONDS) -> bool:
    return now - _poll_beat[0] > limit


class HeartbeatRequest(HTTPXRequest):
    """getUpdates request that records every completed polling cycle (success or error)."""

    async def do_request(self, *args, **kwargs):
        try:
            return await super().do_request(*args, **kwargs)
        finally:
            mark_poll_alive()


def _watchdog_loop() -> None:
    while True:
        time.sleep(2)
        if poll_stalled(time.monotonic()):
            age = time.monotonic() - _poll_beat[0]
            log.error("watchdog: no completed Telegram polling cycle for %.0f s; exiting so the supervisor restarts the bot", age)
            for h in logging.getLogger().handlers:
                h.flush()
            os._exit(1)


def start_watchdog() -> threading.Thread:
    mark_poll_alive()
    t = threading.Thread(target=_watchdog_loop, name="polling-watchdog", daemon=True)
    t.start()
    return t


def build_requests():
    common = dict(http_version="1.1", connect_timeout=8, write_timeout=8, pool_timeout=5)
    # No idle keep-alive: every request opens a fresh connection, so a socket the
    # proxy dropped while idle is never reused.
    no_keepalive = {"limits": httpx.Limits(max_connections=32, max_keepalive_connections=0)}
    api = HTTPXRequest(read_timeout=15, httpx_kwargs=no_keepalive, **common)
    polling = HeartbeatRequest(read_timeout=POLL_READ_TIMEOUT, connection_pool_size=2,
                               httpx_kwargs=no_keepalive, **common)
    return api, polling


async def on_error(update, context):
    log.warning("handler error: %s", context.error)


async def post_init(app: Application):
    me = await app.bot.get_me()
    symbols = await feed.get_symbols()
    u = await feed.usage()
    plan = (u or {}).get("planName") or (u or {}).get("plan")
    mark_poll_alive()
    log.info("Telegram connected as @%s; OTCharts feed: %d OTC pairs, plan=%s, error=%s",
             me.username, len(symbols), plan, feed.last_error)


# --- Render webhook mode ------------------------------------------------------
# When WEBHOOK_URL or RENDER_EXTERNAL_URL is set, Telegram pushes updates to
# POST /webhook and GET /health answers Render's health checks. Otherwise the
# bot keeps long-polling exactly as before.

def webhook_base_url() -> str:
    base = (os.environ.get("WEBHOOK_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip()
    return base.rstrip("/")


def webhook_secret(token: str) -> str:
    """Secret Telegram sends back in X-Telegram-Bot-Api-Secret-Token.

    WEBHOOK_SECRET wins when set; otherwise a stable hash of the bot token is used,
    so no third environment variable is required.
    """
    explicit = re.sub(r"\s+", "", os.environ.get("WEBHOOK_SECRET", ""))
    if explicit:
        return explicit
    return hashlib.sha256(f"grok-webhook:{token}".encode()).hexdigest()


def build_webhook_app(application: Application, secret: str):
    from aiohttp import web

    async def health(_request):
        return web.Response(text="ok", status=200)

    async def handle_webhook(request):
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not got or len(got) != len(secret) or not hmac.compare_digest(got.encode(), secret.encode()):
            return web.Response(text="forbidden", status=403)
        try:
            payload = await request.json()
        except Exception:
            return web.Response(text="bad request", status=400)
        update = Update.de_json(payload, application.bot)
        if update is not None:
            await application.process_update(update)
        return web.Response(text="ok", status=200)

    web_app = web.Application()
    web_app.router.add_get("/health", health)
    web_app.router.add_get("/", health)
    web_app.router.add_post("/webhook", handle_webhook)
    return web_app


async def run_webhook(application: Application, token: str, base_url: str) -> None:
    from aiohttp import web

    secret = webhook_secret(token)
    port = int(os.environ.get("PORT", "10000"))
    await application.initialize()
    if application.post_init:
        await application.post_init(application)
    await application.start()
    runner = web.AppRunner(build_webhook_app(application, secret))
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    log.info("Webhook HTTP server listening on 0.0.0.0:%s", port)
    try:
        await application.bot.set_webhook(
            url=f"{base_url}/webhook",
            secret_token=secret,
            drop_pending_updates=False,
            allowed_updates=Update.ALL_TYPES,
        )
        log.info("Telegram webhook set to %s/webhook", base_url)
    except TelegramError as e:
        log.error("set_webhook failed: %s: %s", type(e).__name__, e)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await application.stop()
        await application.shutdown()


def main():
    token = re.sub(r"\s+", "", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    if "OTCHARTS_API_KEY" in os.environ:
        os.environ["OTCHARTS_API_KEY"] = re.sub(r"\s+", "", os.environ["OTCHARTS_API_KEY"])
    if not token:
        log.error("TELEGRAM_BOT_TOKEN is not set; refusing to start.")
        sys.exit(2)
    api_request, polling_request = build_requests()
    app = (Application.builder().token(token).post_init(post_init)
           .concurrent_updates(True)
           .request(api_request)
           .get_updates_request(polling_request)
           .build())
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("scan", cmd_scan))
    app.add_handler(CommandHandler("pairs", cmd_pairs))
    app.add_handler(CommandHandler("expiry", cmd_expiry))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_error_handler(on_error)
    base_url = webhook_base_url()
    if base_url:
        log.info("Starting Grok Trading bot (webhook)")
        asyncio.run(run_webhook(app, token, base_url))
        return
    log.info("Starting Grok Trading bot (polling)")
    start_watchdog()
    # Keep queued taps across restarts so clicks made during a stall are still handled.
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False,
                    timeout=POLL_TIMEOUT, poll_interval=0.0)


if __name__ == "__main__":
    main()
