"""10-second expiry uses the 8-indicator setup on aggregated 10s candles."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import bot
import feed
from formatting import EXPIRIES, cb_exp, expiry_label, format_caption, parse_callback, signal_keyboard
from indicators import evaluate


def candle(o, c, t=10):
    return {"t": t, "o": o, "h": max(o, c) + 0.0001, "l": min(o, c) - 0.0001, "c": c}


def trend_candles(up=True, n=40, step=0.001):
    candles = []
    price = 1.0
    for i in range(n):
        open_ = price
        close = price + (step if up else -step)
        candles.append({
            "t": i * 10,
            "o": open_,
            "h": max(open_, close) + 0.00005,
            "l": min(open_, close) - 0.00005,
            "c": close,
        })
        price = close
    return candles


class TenSecondEightIndicatorTests(unittest.IsolatedAsyncioTestCase):
    def test_10s_label_and_callback(self):
        self.assertEqual(EXPIRIES[10], "10 sec")
        self.assertEqual(expiry_label(10), "10 sec")
        self.assertEqual(parse_callback(cb_exp(10))["sec"], 10)
        self.assertLessEqual(len(cb_exp(10, "EURUSD_otc").encode("utf-8")), 64)

    def test_10s_uses_eight_indicator_engine_and_always_signals(self):
        up = evaluate("EURUSD_otc", trend_candles(up=True, n=80), tf=10)
        down = evaluate("EURUSD_otc", trend_candles(up=False, n=80), tf=10)
        self.assertEqual(up.setup, "next_candle")
        self.assertEqual(down.setup, "next_candle")
        self.assertEqual(up.direction, "UP")
        self.assertEqual(down.direction, "DOWN")
        self.assertTrue(up.clean)
        self.assertTrue(down.clean)
        self.assertGreaterEqual(up.confidence, 55)
        self.assertLessEqual(up.confidence, 95)
        # A single green candle is not enough history for the 8-indicator read.
        self.assertIsNone(evaluate("EURUSD_otc", [candle(1.0, 1.002)], tf=10))

    def test_10s_caption_is_eight_indicator_setup_without_ai(self):
        ev = evaluate("EURUSD_otc", trend_candles(up=True, n=80), tf=10)
        caption = format_caption(ev, 10)
        self.assertIn("⏱️ Expiry: 10 sec", caption)
        self.assertIn("8-indicator setup", caption)
        self.assertIn("Trend (EMA 50/200): Uptrend 📈", caption)
        self.assertIn("Confidence:", caption)
        self.assertNotIn("AI", caption)
        self.assertNotIn("10s candle reversal", caption)
        self.assertNotIn("Factor match:", caption)
        labels = [btn.text for row in signal_keyboard(10, "EURUSD_otc").inline_keyboard for btn in row]
        self.assertIn("📊 New signal", labels)
        self.assertTrue(any("10s" in text for text in labels))
        self.assertTrue(any("15s" in text for text in labels))

    def test_thirty_second_and_five_minute_still_use_five_factor_strategy(self):
        up = trend_candles(up=True)
        for tf in (30, 300):
            ev = evaluate("EURUSD_otc", up, tf=tf)
            baseline = evaluate("EURUSD_otc", up)
            self.assertEqual(ev.setup, "factors")
            self.assertEqual(ev.direction, baseline.direction)
            self.assertEqual(ev.match, baseline.match)
            self.assertEqual(ev.clean, baseline.clean)
            self.assertGreaterEqual(ev.match, 4)
            self.assertTrue(ev.clean)

    async def test_10s_picker_lists_all_live_pairs_without_candle_scan(self):
        bot.states.clear()
        candle_calls = []

        async def list_symbols(force=False):
            return ["EURUSD_otc", "GBPUSD_otc", "USDJPY_otc"]

        async def fake_candles(symbol, expiry):
            candle_calls.append((symbol, expiry))
            return trend_candles(n=40)

        with patch.object(bot.feed, "list_symbols", side_effect=list_symbols), \
             patch.object(bot.feed, "candles", side_effect=fake_candles):
            body, kb, pairs = await bot.picker_view(bot.UserState(tf=10), "")
        self.assertEqual(pairs, ["EURUSD_otc", "GBPUSD_otc", "USDJPY_otc"])
        self.assertIn("92% currency OTC pairs · 10 sec: 3", body)
        self.assertEqual(candle_calls, [])
        labels = [btn.text for row in kb.inline_keyboard for btn in row]
        self.assertTrue(any("15s" in text for text in labels))

    async def test_feed_returns_closed_10s_candles_from_5s_bars(self):
        live = feed.OTChartsFeed()
        seen = {}

        def fake_get(path, params=None):
            seen["params"] = params
            # Six 5s bars. candles() drops the newest forming bar, then aggregates
            # the rest into 10s buckets and drops an incomplete trailing bucket.
            bars = []
            price = 1.0
            for i in range(6):
                bars.append({
                    "time": i * 5,
                    "open": price,
                    "high": price + 0.001,
                    "low": price - 0.001,
                    "close": price + 0.0005,
                })
                price += 0.0005
            return {"candles": bars}

        live._get_sync = fake_get
        with patch.object(feed, "api_key", return_value="test-key"):
            out = await live.candles("EURUSD_otc", 10)
        self.assertEqual(seen["params"]["tf"], 5)
        self.assertEqual(seen["params"]["limit"], 500)
        self.assertTrue(out)
        for bar in out:
            self.assertEqual(bar["t"] % 10, 0)
            self.assertGreaterEqual(bar["n"], 2)
            self.assertIn("o", bar)
            self.assertIn("c", bar)


if __name__ == "__main__":
    unittest.main()
