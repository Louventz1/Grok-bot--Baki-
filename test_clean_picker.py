"""Unit tests for the clean-setup pair picker."""
from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
from formatting import (
    cb_pair,
    cb_pairs,
    cb_refresh,
    clean_pairs_header,
    no_clean_pairs_keyboard,
    no_clean_pairs_text,
    parse_callback,
    picker_keyboard,
)
from indicators import evaluate


def _series(closes, wick=0.00005):
    candles = []
    prev = closes[0]
    for i, close in enumerate(closes):
        open_ = prev
        candles.append({
            "t": i * 60,
            "o": open_,
            "h": max(open_, close) + wick,
            "l": min(open_, close) - wick,
            "c": close,
        })
        prev = close
    return candles


def trend_candles(up=True, n=40, step=0.001):
    closes = [1.0]
    for _ in range(n):
        closes.append(closes[-1] + (step if up else -step))
    return _series(closes)


def weak_candles():
    return _series([1.0 + 0.00005 * ((i % 3) - 1) for i in range(41)])


def reversal_candles():
    candles = trend_candles(up=True)
    last_close = candles[-2]["c"]
    candles[-1] = {
        "t": candles[-1]["t"],
        "o": last_close + 0.0002,
        "h": last_close + 0.0003,
        "l": last_close - 0.0004,
        "c": last_close - 0.0003,
    }
    return candles


def four_of_five_candles():
    # Alternating drift that still clears the 4/5 clean-setup bar.
    return _series([1.0 + (0.0005 if i % 2 == 0 else -0.0002) for i in range(41)])


class CleanPickerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot._clean_cache.clear()
        bot._clean_inflight.clear()
        bot.states.clear()
        self.symbols = ["EURUSD_otc", "GBPUSD_otc", "USDJPY_otc", "AUDUSD_otc"]
        self.candles = {
            "EURUSD_otc": trend_candles(up=True),
            "GBPUSD_otc": weak_candles(),
            "USDJPY_otc": reversal_candles(),
            "AUDUSD_otc": four_of_five_candles(),
        }
        self.candle_calls = []

        async def list_symbols(force=False):
            return list(self.symbols)

        async def candles(symbol, expiry):
            self.candle_calls.append((symbol, expiry))
            return list(self.candles[symbol])

        self.feed_patch = patch.multiple(
            bot.feed,
            list_symbols=list_symbols,
            get_symbols=list_symbols,
            candles=candles,
        )
        self.feed_patch.start()

    def tearDown(self):
        self.feed_patch.stop()

    def test_fixture_evaluations_match_signal_rules(self):
        clean_up = evaluate("EURUSD_otc", trend_candles(up=True))
        weak = evaluate("GBPUSD_otc", weak_candles())
        reversal = evaluate("USDJPY_otc", reversal_candles())
        four = evaluate("AUDUSD_otc", four_of_five_candles())
        self.assertTrue(clean_up.clean)
        self.assertEqual(clean_up.match, 5)
        self.assertFalse(weak.clean)
        self.assertFalse(reversal.clean)
        self.assertTrue(four.clean)
        self.assertEqual(four.match, 4)

    async def test_picker_lists_only_clean_92_currency_pairs(self):
        rows = await bot.clean_setup_pairs(30)
        pairs = [r["pair"] for r in rows]
        self.assertEqual(pairs, ["EURUSD_otc", "AUDUSD_otc"])
        self.assertNotIn("GBPUSD_otc", pairs)
        self.assertNotIn("USDJPY_otc", pairs)
        self.assertEqual(rows[0]["match"], 5)
        self.assertEqual(rows[1]["match"], 4)

    async def test_sort_is_match_then_name(self):
        self.symbols = ["ZZZUSD_otc", "AAAUSD_otc", "MMMUSD_otc"]
        self.candles = {
            "ZZZUSD_otc": trend_candles(up=True),
            "AAAUSD_otc": four_of_five_candles(),
            "MMMUSD_otc": trend_candles(up=False),
        }
        rows = await bot.clean_setup_pairs(30, force=True)
        self.assertEqual([r["pair"] for r in rows], ["MMMUSD_otc", "ZZZUSD_otc", "AAAUSD_otc"])

    async def test_cache_avoids_repeat_fetches_until_refresh(self):
        await bot.clean_setup_pairs(30)
        first = len(self.candle_calls)
        await bot.clean_setup_pairs(30)
        self.assertEqual(len(self.candle_calls), first)
        await bot.clean_setup_pairs(30, force=True)
        self.assertGreater(len(self.candle_calls), first)

    async def test_short_expiry_cache_ttl(self):
        self.assertEqual(bot.clean_cache_ttl(5), 5.0)
        self.assertEqual(bot.clean_cache_ttl(10), 5.0)
        self.assertEqual(bot.clean_cache_ttl(30), 8.0)
        self.assertEqual(bot.clean_cache_ttl(60), 8.0)
        self.assertEqual(bot.clean_cache_ttl(300), 8.0)

    async def test_empty_state_has_refresh_and_expiry_buttons(self):
        self.candles = {s: weak_candles() for s in self.symbols}
        st = bot.UserState(tf=30)
        body, kb, pairs = await bot.picker_view(st, "🔄 Choose a clean-setup pair (currency OTC, 92% payout):")
        self.assertEqual(pairs, [])
        self.assertIn(no_clean_pairs_text(30), body)
        labels = [btn.text for row in kb.inline_keyboard for btn in row]
        data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("🔄 Refresh clean pairs", labels)
        self.assertTrue(any(d.startswith("refresh:") for d in data))
        for label in ("5s", "10s", "15s", "30s", "1m", "5m"):
            self.assertTrue(any(label in text for text in labels))
        self.assertFalse(any("Scan ALL" in text for text in labels))
        for callback in data:
            self.assertLessEqual(len(callback.encode("utf-8")), 64)

    async def test_picker_header_and_buttons_exclude_weak_pairs(self):
        st = bot.UserState(tf=30)
        body, kb, pairs = await bot.picker_view(st, "")
        self.assertEqual(body, clean_pairs_header(30, 2))
        labels = [btn.text for row in kb.inline_keyboard for btn in row]
        self.assertTrue(any("EURUSD_otc" in text for text in labels))
        self.assertTrue(any("AUDUSD_otc" in text for text in labels))
        self.assertFalse(any("GBPUSD_otc" in text for text in labels))
        self.assertFalse(any("USDJPY_otc" in text for text in labels))
        self.assertFalse(any("Scan ALL" in text for text in labels))

    def test_stateless_callbacks_round_trip(self):
        pair_cb = cb_pair("EURUSD_otc", 60)
        pairs_cb = cb_pairs(1, 60, "EURUSD_otc")
        refresh_cb = cb_refresh(30)
        self.assertEqual(parse_callback(pair_cb)["pair"], "EURUSD_otc")
        self.assertEqual(parse_callback(pair_cb)["tf"], 60)
        parsed_page = parse_callback(pairs_cb)
        self.assertEqual(parsed_page["action"], "pairs")
        self.assertEqual(parsed_page["page"], 1)
        self.assertEqual(parsed_page["tf"], 60)
        parsed_refresh = parse_callback(refresh_cb)
        self.assertEqual(parsed_refresh["action"], "refresh")
        self.assertEqual(parsed_refresh["tf"], 30)
        for data in (pair_cb, pairs_cb, refresh_cb):
            self.assertLessEqual(len(data.encode("utf-8")), 64)

    async def test_picking_clean_pair_sends_no_signal(self):
        sent = []

        async def fake_send(chat_id, context, st):
            sent.append(st.pair)

        query = MagicMock()
        query.data = cb_pair("EURUSD_otc", 60)
        query.message = SimpleNamespace(text="Clean setup pairs", photo=None, reply_markup=None)
        query.answer = AsyncMock()
        query.edit_message_text = AsyncMock()
        update = SimpleNamespace(
            callback_query=query,
            effective_chat=SimpleNamespace(id=42),
        )
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(bot, "send_signal", side_effect=fake_send):
            await bot.on_callback(update, context)
        self.assertEqual(sent, [])
        self.assertEqual(bot.states[42].pair, "EURUSD_otc")
        self.assertEqual(bot.states[42].tf, 60)
        context.bot.send_message.assert_awaited()
        args, kwargs = context.bot.send_message.await_args
        text = kwargs.get("text") or (args[1] if len(args) > 1 else "")
        self.assertTrue(str(text).startswith("✅ Pair selected:"))
        markup = kwargs.get("reply_markup")
        labels = [btn.text for row in markup.inline_keyboard for btn in row]
        self.assertIn("📊 New signal", labels)
        self.assertIn("🔄 Change pair", labels)
        self.assertFalse(any("Scan ALL" in text for text in labels))

    def test_keyboards_never_include_scan_all(self):
        kb = picker_keyboard(["EURUSD_otc"], 0, 60)
        empty = no_clean_pairs_keyboard(60)
        for markup in (kb, empty):
            labels = [btn.text for row in markup.inline_keyboard for btn in row]
            self.assertFalse(any("Scan ALL" in text for text in labels))


if __name__ == "__main__":
    unittest.main()
