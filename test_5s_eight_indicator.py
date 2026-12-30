"""5-second expiry uses the 8-indicator Pocket Option background setup."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
import feed
from formatting import EXPIRIES, cb_exp, cb_pair, expiry_label, format_caption, parse_callback, signal_keyboard
from indicators import (
    MIN_CANDLES_5S,
    adx_di,
    atr,
    atr_percent,
    bollinger,
    ema_last,
    evaluate,
    five_second_readout,
    macd,
    roc,
    rsi,
)


def candle(o, c, t=5, wick=0.0002):
    return {"t": t, "o": o, "h": max(o, c) + wick, "l": min(o, c) - wick, "c": c}


def trend_candles(up=True, n=220, step=0.0004, start=1.0):
    candles = []
    price = start
    for i in range(n):
        open_ = price
        close = price + (step if up else -step)
        candles.append(candle(open_, close, t=i * 5, wick=step * 0.4))
        price = close
    return candles


def flat_candles(n=80, price=1.25):
    return [candle(price, price, t=i * 5, wick=0.00001) for i in range(n)]


class EightIndicatorMathTests(unittest.TestCase):
    def test_ema_50_and_200_prefer_200_when_enough_candles(self):
        closes = [1.0 + i * 0.001 for i in range(220)]
        self.assertAlmostEqual(ema_last(closes, 50), _ema_last(closes, 50), places=10)
        self.assertAlmostEqual(ema_last(closes, 200), _ema_last(closes, 200), places=10)
        read = five_second_readout(trend_candles(up=True, n=220))
        self.assertFalse(read["ema_fallback"])
        self.assertEqual(read["ema_fast_period"], 50)
        self.assertEqual(read["ema_slow_period"], 200)
        self.assertGreater(read["price"], read["ema_slow"])
        self.assertGreater(read["ema_fast"], read["ema_slow"])

    def test_ema_fallback_when_fewer_than_200_candles(self):
        bars = trend_candles(up=True, n=80)
        read = five_second_readout(bars)
        self.assertTrue(read["ema_fallback"])
        self.assertEqual(read["ema_fast_period"], 50)
        self.assertEqual(read["ema_slow_period"], 80)
        closes = [c["c"] for c in bars]
        self.assertAlmostEqual(read["ema_fast"], ema_last(closes, 50), places=10)
        self.assertAlmostEqual(read["ema_slow"], ema_last(closes, 200), places=10)
        ev = evaluate("EURUSD_otc", bars, tf=5)
        self.assertIsNotNone(ev)
        self.assertTrue(ev.clean)
        self.assertIn(ev.direction, ("UP", "DOWN"))

    def test_roc_10_formula_and_sign(self):
        closes = [1.0] * 10 + [1.10]
        self.assertAlmostEqual(roc(closes, 10), 10.0, places=10)
        down = [1.10] * 10 + [1.00]
        self.assertAlmostEqual(roc(down, 10), (1.00 - 1.10) / 1.10 * 100.0, places=10)
        self.assertGreater(five_second_readout(trend_candles(up=True, n=40))["roc"], 0)
        self.assertLess(five_second_readout(trend_candles(up=False, n=40))["roc"], 0)

    def test_rsi_14_wilder(self):
        up = [c["c"] for c in trend_candles(up=True, n=40)]
        down = [c["c"] for c in trend_candles(up=False, n=40)]
        self.assertGreater(rsi(up, 14), 70)
        self.assertLess(rsi(down, 14), 30)
        self.assertAlmostEqual(five_second_readout(trend_candles(up=True, n=40))["rsi"], rsi(up, 14), places=8)

    def test_atr_percent_14(self):
        bars = trend_candles(up=True, n=40, step=0.001)
        highs = [c["h"] for c in bars]
        lows = [c["l"] for c in bars]
        closes = [c["c"] for c in bars]
        value = atr(highs, lows, closes, 14)
        self.assertGreater(value, 0)
        self.assertAlmostEqual(atr_percent(highs, lows, closes, 14), value / closes[-1] * 100.0, places=10)
        self.assertAlmostEqual(five_second_readout(bars)["atr_pct"], atr_percent(highs, lows, closes, 14), places=10)

    def test_adx_plus_minus_di(self):
        up = trend_candles(up=True, n=60)
        down = trend_candles(up=False, n=60)
        adx_up, plus_up, minus_up = adx_di([c["h"] for c in up], [c["l"] for c in up], [c["c"] for c in up], 14)
        adx_dn, plus_dn, minus_dn = adx_di([c["h"] for c in down], [c["l"] for c in down], [c["c"] for c in down], 14)
        self.assertGreater(plus_up, minus_up)
        self.assertGreater(minus_dn, plus_dn)
        self.assertGreaterEqual(adx_up, 0)
        self.assertGreaterEqual(adx_dn, 0)
        read = five_second_readout(up)
        self.assertAlmostEqual(read["adx"], adx_up, places=8)
        self.assertAlmostEqual(read["plus_di"], plus_up, places=8)
        self.assertAlmostEqual(read["minus_di"], minus_up, places=8)

    def test_macd_uses_12_20_9_not_12_26_9(self):
        bars = []
        price = 1.0
        for i in range(80):
            open_ = price
            # Curved path so the 20-period and 26-period slow EMAs diverge.
            close = price + 0.0003 + 0.0002 * ((i % 7) - 3)
            bars.append(candle(open_, close, t=i * 5))
            price = close
        closes = [c["c"] for c in bars]
        line, signal, hist = macd(closes, 12, 20, 9)
        other_line, _other_signal, other_hist = macd(closes, 12, 26, 9)
        self.assertNotAlmostEqual(line, other_line, places=8)
        read = five_second_readout(bars)
        self.assertAlmostEqual(read["macd_line"], line, places=10)
        self.assertAlmostEqual(read["macd_signal"], signal, places=10)
        self.assertAlmostEqual(read["macd_hist"], hist, places=10)
        self.assertNotAlmostEqual(read["macd_line"], other_line, places=8)
        self.assertNotAlmostEqual(read["macd_hist"], other_hist, places=8)

    def test_bollinger_20_2(self):
        closes = [1.0 + (0.01 if i % 2 == 0 else -0.004) for i in range(40)]
        mid, upper, lower, pos = bollinger(closes, 20, 2.0)
        window = closes[-20:]
        expect_mid = sum(window) / 20
        std = (sum((x - expect_mid) ** 2 for x in window) / 20) ** 0.5
        self.assertAlmostEqual(mid, expect_mid, places=10)
        self.assertAlmostEqual(upper, expect_mid + 2 * std, places=10)
        self.assertAlmostEqual(lower, expect_mid - 2 * std, places=10)
        self.assertGreaterEqual(pos, 0)
        read = five_second_readout([candle(c, c) for c in closes])
        self.assertAlmostEqual(read["bb_mid"], mid, places=10)
        self.assertAlmostEqual(read["bb_upper"], upper, places=10)
        self.assertAlmostEqual(read["bb_lower"], lower, places=10)


class FifteenSecondExpiryTests(unittest.TestCase):
    def test_fifteen_second_label_button_and_callback(self):
        self.assertEqual(EXPIRIES[15], "15 sec")
        self.assertEqual(expiry_label(15), "15 sec")
        parsed = parse_callback(cb_exp(15, "EURUSD_otc"))
        self.assertEqual(parsed["action"], "exp")
        self.assertEqual(parsed["sec"], 15)
        self.assertEqual(parsed["pair"], "EURUSD_otc")
        self.assertLessEqual(len(cb_exp(15, "EURUSD_otc").encode("utf-8")), 64)
        labels = [btn.text for row in signal_keyboard(15, "EURUSD_otc").inline_keyboard for btn in row]
        self.assertIn("✅ ⏱️ 15s", labels)
        rows = signal_keyboard(15).inline_keyboard[2:4]
        self.assertEqual([[btn.text for btn in row] for row in rows], [
            ["⏱️ 5s", "⏱️ 10s", "✅ ⏱️ 15s"],
            ["⏱️ 30s", "⏱️ 1m", "⏱️ 5m"],
        ])


class FiveSecondSignalTests(unittest.TestCase):
    def test_uptrend_signals_up_and_is_always_clean(self):
        ev = evaluate("EURUSD_otc", trend_candles(up=True, n=220), tf=5)
        self.assertEqual(ev.setup, "next_candle")
        self.assertEqual(ev.direction, "UP")
        self.assertTrue(ev.clean)
        self.assertEqual(ev.reason, "")
        self.assertGreaterEqual(ev.confidence, 55)
        self.assertLessEqual(ev.confidence, 95)

    def test_downtrend_signals_down_and_is_always_clean(self):
        ev = evaluate("EURUSD_otc", trend_candles(up=False, n=220), tf=5)
        self.assertEqual(ev.direction, "DOWN")
        self.assertTrue(ev.clean)
        self.assertGreaterEqual(ev.confidence, 55)
        self.assertLessEqual(ev.confidence, 95)

    def test_flat_and_doji_candles_still_return_decisive_signal(self):
        for bars in (flat_candles(80), trend_candles(up=True, n=40)):
            bars = list(bars)
            bars[-1] = candle(bars[-1]["c"], bars[-1]["c"], t=bars[-1]["t"])
            ev = evaluate("EURUSD_otc", bars, tf=5)
            self.assertIsNotNone(ev)
            self.assertTrue(ev.clean)
            self.assertIn(ev.direction, ("UP", "DOWN"))
            self.assertNotIn(ev.reason, ("weak", "doji", "reversal"))

    def test_short_history_below_minimum_returns_none(self):
        self.assertIsNone(evaluate("EURUSD_otc", trend_candles(n=MIN_CANDLES_5S - 1), tf=5))

    def test_caption_shows_eight_indicator_summary(self):
        ev = evaluate("EURUSD_otc", trend_candles(up=True, n=220), tf=5)
        caption = format_caption(ev, 5)
        self.assertIn("📈 Direction: UP (CALL)", caption)
        self.assertIn("8-indicator setup", caption)
        self.assertIn("Trend (EMA 50/200): Uptrend 📈", caption)
        self.assertNotIn("bullish", caption)
        self.assertNotIn("bearish", caption)
        self.assertNotIn("mixed", caption)
        self.assertIn("ROC(10):", caption)
        self.assertIn("RSI(14):", caption)
        self.assertIn("ATR%(14):", caption)
        self.assertIn("ADX(14):", caption)
        self.assertIn("+DI", caption)
        self.assertIn("-DI", caption)
        self.assertIn("MACD(12,20,9):", caption)
        self.assertIn("Bollinger(20,2):", caption)
        self.assertIn("Confidence:", caption)
        self.assertNotIn("AI", caption)
        self.assertNotIn("Factor match:", caption)
        self.assertLessEqual(len(caption), 1024)
        labels = [btn.text for row in signal_keyboard(5, "EURUSD_otc").inline_keyboard for btn in row]
        self.assertIn("📊 New signal", labels)
        self.assertTrue(any("5s" in text for text in labels))

    def test_caption_notes_ema_fallback_under_200_candles(self):
        ev = evaluate("EURUSD_otc", trend_candles(up=False, n=90), tf=5)
        caption = format_caption(ev, 5)
        self.assertIn("Trend (EMA 50/200): Downtrend 📉", caption)
        self.assertIn("📉 Direction: DOWN (PUT)", caption)
        self.assertNotIn("AI", caption)
        self.assertTrue(ev.readout["ema_fallback"])

    def test_caption_trend_is_uptrend_or_downtrend(self):
        rising = evaluate("EURUSD_otc", trend_candles(up=True, n=220), tf=5)
        falling = evaluate("EURUSD_otc", trend_candles(up=False, n=220), tf=5)
        rising_caption = format_caption(rising, 5)
        falling_caption = format_caption(falling, 5)
        self.assertIn("Trend (EMA 50/200): Uptrend 📈", rising_caption)
        self.assertIn("Trend (EMA 50/200): Downtrend 📉", falling_caption)
        self.assertNotIn("bullish", rising_caption)
        self.assertNotIn("bearish", falling_caption)
        for tf in (5, 10, 15, 60):
            up_caption = format_caption(evaluate("EURUSD_otc", trend_candles(up=True, n=80), tf=tf), tf)
            down_caption = format_caption(evaluate("EURUSD_otc", trend_candles(up=False, n=80), tf=tf), tf)
            self.assertIn("Uptrend", up_caption)
            self.assertIn("Downtrend", down_caption)
            self.assertNotIn("bullish", up_caption)
            self.assertNotIn("bearish", down_caption)

    def test_five_second_captions_contain_no_ai_wording(self):
        for up, n in ((True, 220), (False, 90), (True, 40)):
            ev = evaluate("EURUSD_otc", trend_candles(up=up, n=n), tf=5)
            caption = format_caption(ev, 5)
            self.assertNotIn("AI", caption)
            self.assertNotIn("AI Confidence", caption)
            self.assertNotIn("AI Next-Candle", caption)
            self.assertIn("8-indicator setup", caption)
            self.assertIn("Confidence:", caption)
            self.assertIn(ev.direction, ("UP", "DOWN"))
            self.assertTrue(ev.clean)

    def test_eight_indicator_expiries_always_signal_without_ai_wording(self):
        up = trend_candles(up=True, n=80)
        for tf, label in ((5, "5 sec"), (10, "10 sec"), (15, "15 sec"), (60, "1 min")):
            ev = evaluate("EURUSD_otc", up, tf=tf)
            self.assertEqual(ev.setup, "next_candle")
            self.assertTrue(ev.clean)
            self.assertIn(ev.direction, ("UP", "DOWN"))
            self.assertGreaterEqual(ev.confidence, 55)
            self.assertLessEqual(ev.confidence, 95)
            caption = format_caption(ev, tf)
            self.assertIn(f"⏱️ Expiry: {label}", caption)
            self.assertIn("8-indicator setup", caption)
            self.assertIn("Confidence:", caption)
            self.assertNotIn("AI", caption)
            self.assertNotIn("Factor match:", caption)

    def test_thirty_second_and_five_minute_stay_on_five_factor_strategy(self):
        up = trend_candles(up=True, n=40)
        for tf in (30, 300):
            ev = evaluate("EURUSD_otc", up, tf=tf)
            baseline = evaluate("EURUSD_otc", up)
            self.assertEqual(ev.setup, "factors")
            self.assertEqual(ev.match, baseline.match)
            self.assertEqual(ev.clean, baseline.clean)
            caption = format_caption(ev, tf)
            self.assertIn("Factor match:", caption)
            self.assertNotIn("8-indicator", caption)


class FiveSecondPickerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot.states.clear()
        self.candle_calls = []

        async def list_symbols(force=False):
            return ["EURUSD_otc", "GBPUSD_otc", "USDJPY_otc"]

        async def candles(symbol, expiry):
            self.candle_calls.append((symbol, expiry))
            return trend_candles(n=40)

        self.patches = [
            patch.object(bot.feed, "list_symbols", side_effect=list_symbols),
            patch.object(bot.feed, "get_symbols", side_effect=list_symbols),
            patch.object(bot.feed, "candles", side_effect=candles),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    async def test_eight_indicator_pickers_list_all_live_pairs_without_candle_scan(self):
        for tf, label in ((5, "5 sec"), (10, "10 sec"), (15, "15 sec"), (60, "1 min")):
            self.candle_calls.clear()
            st = bot.UserState(tf=tf)
            body, kb, pairs = await bot.picker_view(st, "")
            self.assertEqual(pairs, ["EURUSD_otc", "GBPUSD_otc", "USDJPY_otc"])
            self.assertIn(f"92% currency OTC pairs · {label}: 3", body)
            self.assertEqual(self.candle_calls, [])
            labels = [btn.text for row in kb.inline_keyboard for btn in row]
            for pair in pairs:
                self.assertTrue(any(pair in text for text in labels))
            self.assertTrue(any("15s" in text for text in labels))

    async def test_selecting_five_second_pair_does_not_fire_signal(self):
        sent = []

        async def fake_send(chat_id, context, st):
            sent.append(st.pair)

        query = MagicMock()
        query.data = cb_pair("GBPUSD_otc", 5)
        query.message = SimpleNamespace(text="92% currency OTC pairs · 5 sec: 3", photo=None, reply_markup=None)
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=11))
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(bot, "send_signal", side_effect=fake_send):
            await bot.on_callback(update, context)
        self.assertEqual(sent, [])
        self.assertEqual(bot.states[11].pair, "GBPUSD_otc")
        self.assertEqual(bot.states[11].tf, 5)
        self.assertEqual(self.candle_calls, [])


class FiveSecondFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_feed_requests_250_five_second_candles_and_keeps_short_replies(self):
        live = feed.OTChartsFeed()
        seen = {}

        def fake_get(path, params=None):
            seen["params"] = params
            return {"candles": [
                {"time": i * 5, "open": 1.0, "high": 1.001, "low": 0.999, "close": 1.0002}
                for i in range(91)
            ]}

        live._get_sync = fake_get
        with patch.object(feed, "api_key", return_value="test-key"):
            out = await live.candles("EURUSD_otc", 5)
        self.assertEqual(seen["params"]["tf"], 5)
        self.assertEqual(seen["params"]["limit"], 250)
        self.assertEqual(len(out), 90)  # forming bar dropped; short OTCharts reply still used
        ev = evaluate("EURUSD_otc", out, tf=5)
        self.assertTrue(ev.clean)
        self.assertTrue(ev.readout["ema_fallback"])

    async def test_feed_aggregates_fifteen_second_candles_from_five_second_bars(self):
        live = feed.OTChartsFeed()
        seen = {}

        def fake_get(path, params=None):
            seen["params"] = params
            bars = []
            price = 1.0
            for i in range(10):
                bars.append({
                    "time": i * 5,
                    "open": price,
                    "high": price + 0.001,
                    "low": price - 0.001,
                    "close": price + 0.0004,
                })
                price += 0.0004
            return {"candles": bars}

        live._get_sync = fake_get
        with patch.object(feed, "api_key", return_value="test-key"):
            out = await live.candles("EURUSD_otc", 15)
        self.assertEqual(feed.TF_REQUEST[15], 5)
        self.assertEqual(feed.CACHE_TTL[15], 3)
        self.assertEqual(seen["params"]["tf"], 5)
        self.assertEqual(seen["params"]["limit"], 500)
        self.assertTrue(out)
        for bar in out:
            self.assertEqual(bar["t"] % 15, 0)
            self.assertGreaterEqual(bar["n"], 3)

    async def test_feed_requests_250_one_minute_candles_and_falls_back_under_200(self):
        live = feed.OTChartsFeed()
        seen = {}

        def fake_get(path, params=None):
            seen["params"] = params
            return {"candles": [
                {"time": i * 60, "open": 1.0, "high": 1.001, "low": 0.999, "close": 1.0003}
                for i in range(91)
            ]}

        live._get_sync = fake_get
        with patch.object(feed, "api_key", return_value="test-key"):
            out = await live.candles("EURUSD_otc", 60)
        self.assertEqual(seen["params"]["tf"], 60)
        self.assertEqual(seen["params"]["limit"], 250)
        self.assertEqual(len(out), 90)
        ev = evaluate("EURUSD_otc", out, tf=60)
        self.assertTrue(ev.clean)
        self.assertEqual(ev.setup, "next_candle")
        self.assertTrue(ev.readout["ema_fallback"])
        caption = format_caption(ev, 60)
        self.assertIn("⏱️ Expiry: 1 min", caption)
        self.assertIn("8-indicator setup", caption)
        self.assertNotIn("AI", caption)


def _ema_last(values, period):
    alpha = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = alpha * v + (1 - alpha) * ema
    return ema


if __name__ == "__main__":
    unittest.main()
