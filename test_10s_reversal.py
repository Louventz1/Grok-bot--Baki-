"""10-second expiry uses candle reversal; other expiries keep the 5-factor engine."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import bot
import feed
from formatting import format_caption, signal_keyboard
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
            "t": i * 60,
            "o": open_,
            "h": max(open_, close) + 0.00005,
            "l": min(open_, close) - 0.00005,
            "c": close,
        })
        price = close
    return candles


class TenSecondReversalTests(unittest.IsolatedAsyncioTestCase):
    def test_green_10s_candle_signals_down(self):
        ev = evaluate("EURUSD_otc", [candle(1.0, 1.002)], tf=10)
        self.assertEqual(ev.direction, "DOWN")
        self.assertTrue(ev.clean)
        self.assertEqual(ev.setup, "reversal")
        self.assertEqual(ev.reason, "")

    def test_red_10s_candle_signals_up(self):
        ev = evaluate("EURUSD_otc", [candle(1.002, 1.0)], tf=10)
        self.assertEqual(ev.direction, "UP")
        self.assertTrue(ev.clean)
        self.assertEqual(ev.setup, "reversal")

    def test_flat_10s_candle_is_doji_and_not_clean(self):
        ev = evaluate("EURUSD_otc", [candle(1.0, 1.0)], tf=10)
        self.assertFalse(ev.clean)
        self.assertEqual(ev.reason, "doji")

    def test_other_expiries_still_use_five_factor_strategy(self):
        up = trend_candles(up=True)
        for tf in (30, 60, 300):
            ev = evaluate("EURUSD_otc", up, tf=tf)
            baseline = evaluate("EURUSD_otc", up)
            self.assertEqual(ev.setup, "factors")
            self.assertEqual(ev.direction, baseline.direction)
            self.assertEqual(ev.match, baseline.match)
            self.assertEqual(ev.clean, baseline.clean)
            self.assertGreaterEqual(ev.match, 4)
            self.assertTrue(ev.clean)
        # 5s uses the 8-indicator next-candle read, not the 5-factor gate.
        five = evaluate("EURUSD_otc", up, tf=5)
        self.assertEqual(five.setup, "next_candle")
        self.assertTrue(five.clean)
        self.assertIn(five.direction, ("UP", "DOWN"))
        # A green candle alone is not enough for the 5s indicator history.
        short = evaluate("EURUSD_otc", [candle(1.0, 1.002)], tf=5)
        self.assertIsNone(short)

    def test_10s_caption_describes_reversal_not_factor_match(self):
        down = evaluate("EURUSD_otc", [candle(1.0, 1.002)], tf=10)
        caption = format_caption(down, 10)
        self.assertIn("⏱️ Expiry: 10 sec", caption)
        self.assertIn("📉 Direction: DOWN (PUT)", caption)
        self.assertIn("Previous 10s candle closed Higher → SELL", caption)
        self.assertIn("Open: 1.0", caption)
        self.assertIn("Close: 1.002", caption)
        self.assertIn("Candle move:", caption)
        self.assertNotIn("Factor match:", caption)
        self.assertNotIn("Momentum:", caption)

        up = evaluate("EURUSD_otc", [candle(1.002, 1.0)], tf=10)
        up_caption = format_caption(up, 10)
        self.assertIn("📈 Direction: UP (CALL)", up_caption)
        self.assertIn("Previous 10s candle closed Lower → BUY", up_caption)

        labels = [btn.text for row in signal_keyboard(10, "EURUSD_otc").inline_keyboard for btn in row]
        self.assertIn("📊 New signal", labels)
        self.assertTrue(any("10s" in text for text in labels))

    async def test_10s_picker_keeps_only_non_doji_pairs(self):
        bot._clean_cache.clear()
        bot._clean_inflight.clear()
        candles = {
            "EURUSD_otc": [candle(1.0, 1.002)],
            "GBPUSD_otc": [candle(1.0, 1.0)],
            "USDJPY_otc": [],  # failed / 503 fetch
            "AUDUSD_otc": [candle(1.002, 1.0)],
        }

        async def list_symbols(force=False):
            return list(candles)

        async def fake_candles(symbol, expiry):
            self.assertEqual(expiry, 10)
            return list(candles[symbol])

        with patch.object(bot.feed, "list_symbols", side_effect=list_symbols), \
             patch.object(bot.feed, "candles", side_effect=fake_candles):
            rows = await bot.clean_setup_pairs(10, force=True)
        self.assertEqual([r["pair"] for r in rows], ["AUDUSD_otc", "EURUSD_otc"])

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
        self.assertTrue(out)
        for bar in out:
            self.assertEqual(bar["t"] % 10, 0)
            self.assertGreaterEqual(bar["n"], 2)
            self.assertIn("o", bar)
            self.assertIn("c", bar)


if __name__ == "__main__":
    unittest.main()
