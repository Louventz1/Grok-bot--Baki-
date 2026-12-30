"""Default expiry is 5 seconds; the other expiry buttons still work."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bot
import feed
from formatting import EXPIRY_BUTTONS, cb_exp, parse_callback


def _candles():
    candles = []
    price = 1.0
    for i in range(40):
        open_ = price
        close = price + 0.001
        candles.append({
            "t": i * 5,
            "o": open_,
            "h": close + 0.00005,
            "l": open_ - 0.00005,
            "c": close,
        })
        price = close
    return candles


def _labels(markup):
    return [btn.text for row in markup.inline_keyboard for btn in row]


def _selected_expiry(markup):
    selected = [text for text in _labels(markup) if text.startswith("✅")]
    return selected


class DefaultExpiryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot._clean_cache.clear()
        bot._clean_inflight.clear()
        bot.states.clear()
        self.scan_tfs = []
        self.candle_calls = []

        async def list_symbols(force=False):
            return ["EURUSD_otc"]

        async def candles(symbol, expiry):
            self.candle_calls.append((symbol, expiry))
            return _candles()

        self.patches = [
            patch.object(bot.feed, "list_symbols", side_effect=list_symbols),
            patch.object(bot.feed, "get_symbols", side_effect=list_symbols),
            patch.object(bot.feed, "candles", side_effect=candles),
        ]
        for p in self.patches:
            p.start()

        original = bot.clean_setup_pairs

        async def tracking_scan(tf, force=False):
            self.scan_tfs.append(tf)
            return await original(tf, force=force)

        self.scan_patch = patch.object(bot, "clean_setup_pairs", side_effect=tracking_scan)
        self.scan_patch.start()

    def tearDown(self):
        self.scan_patch.stop()
        for p in self.patches:
            p.stop()

    def test_user_state_defaults_to_five_seconds(self):
        self.assertEqual(bot.UserState().tf, 5)
        self.assertEqual(feed.TF_REQUEST[5], 5)

    async def test_start_lists_five_second_pairs_and_marks_5s(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=7),
            effective_message=message,
        )
        await bot.cmd_start(update, SimpleNamespace(bot=SimpleNamespace()))
        self.assertEqual(bot.states[7].tf, 5)
        self.assertEqual(self.scan_tfs, [])
        self.assertEqual(self.candle_calls, [])
        kwargs = message.reply_text.await_args.kwargs
        markup = kwargs["reply_markup"]
        selected = _selected_expiry(markup)
        self.assertEqual(selected, ["✅ ⏱️ 5s"])
        labels = _labels(markup)
        for _sec, label in EXPIRY_BUTTONS:
            self.assertTrue(any(label in text for text in labels))
        expiry_rows = markup.inline_keyboard[:2]
        self.assertEqual([[btn.text.replace("✅ ", "") for btn in row] for row in expiry_rows], [
            ["⏱️ 5s", "⏱️ 10s", "⏱️ 15s"],
            ["⏱️ 30s", "⏱️ 1m", "⏱️ 5m"],
        ])
        text = kwargs["text"] if "text" in kwargs else message.reply_text.await_args.args[0]
        self.assertIn("92% currency OTC pairs · 5 sec", text)
        self.assertIn("EURUSD_otc", labels)

    async def test_pairs_defaults_to_open_five_second_list(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=8),
            effective_message=message,
        )
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        await bot.cmd_pairs(update, context)
        self.assertEqual(bot.states[8].tf, 5)
        self.assertEqual(self.scan_tfs, [])
        self.assertEqual(self.candle_calls, [])
        call = context.bot.send_message.await_args
        text = call.kwargs.get("text") or call.args[1]
        markup = call.kwargs["reply_markup"]
        self.assertEqual(_selected_expiry(markup), ["✅ ⏱️ 5s"])
        self.assertIn("5 sec", text)
        self.assertIn("92% currency OTC pairs", text)

    async def test_switching_expiries_still_works(self):
        bot.states[9] = bot.UserState()
        self.assertEqual(bot.states[9].tf, 5)
        sent_signals = []

        async def fake_signal(chat_id, context, st):
            sent_signals.append(st.tf)

        for sec, label in ((10, "10s"), (15, "15s"), (30, "30s"), (60, "1m"), (300, "5m"), (5, "5s")):
            query = MagicMock()
            query.data = cb_exp(sec)
            query.message = SimpleNamespace(
                text="Clean setup pairs (92% currency OTC · 5 sec): 1 ready",
                photo=None,
                reply_markup=None,
            )
            query.answer = AsyncMock()
            query.edit_message_text = AsyncMock()
            update = SimpleNamespace(
                callback_query=query,
                effective_chat=SimpleNamespace(id=9),
            )
            context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
            with patch.object(bot, "send_signal", side_effect=fake_signal):
                await bot.on_callback(update, context)
            self.assertEqual(bot.states[9].tf, sec)
            self.assertEqual(parse_callback(query.data)["sec"], sec)
            markup = query.edit_message_text.await_args.kwargs["reply_markup"]
            self.assertEqual(_selected_expiry(markup), [f"✅ ⏱️ {label}"])
            if sec in (5, 10, 15, 60):
                self.assertNotIn(sec, self.scan_tfs)
            else:
                self.assertIn(sec, self.scan_tfs)
        self.assertEqual(sent_signals, [])

    async def test_feed_requests_five_second_candles_for_default_expiry(self):
        live = feed.OTChartsFeed()
        seen = {}

        def fake_get(path, params=None):
            seen["path"] = path
            seen["params"] = params
            return {"candles": [
                {"time": i, "open": 1, "high": 1.1, "low": 0.9, "close": 1.01}
                for i in range(20)
            ]}

        live._get_sync = fake_get
        with patch.object(feed, "api_key", return_value="test-key"):
            await live.candles("EURUSD_otc", 5)
        self.assertEqual(seen["params"]["tf"], 5)
        self.assertEqual(seen["params"]["limit"], 250)


if __name__ == "__main__":
    unittest.main()
