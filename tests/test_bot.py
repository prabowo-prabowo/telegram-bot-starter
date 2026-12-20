"""Unit tests for bot logic. No network, no real token needed.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot import (  # noqa: E402
    SubscriberStore,
    build_faq_keyboard,
    build_main_menu,
    handle_update,
    is_spam,
    load_faq,
    match_faq,
)

FAQ = [
    {
        "question": "How much does it cost?",
        "keywords": ["price", "cost", "how much"],
        "answer": "From $49.",
    },
    {
        "question": "How do I pay?",
        "keywords": ["pay", "payment", "usdt"],
        "answer": "Crypto or bank transfer.",
    },
]


def msg_update(text, chat_id=42, user_id=7, message_id=1):
    return {
        "update_id": 1,
        "message": {
            "message_id": message_id,
            "chat": {"id": chat_id},
            "from": {"id": user_id},
            "text": text,
        },
    }


def callback_update(data, chat_id=42):
    return {
        "update_id": 2,
        "callback_query": {
            "data": data,
            "message": {"chat": {"id": chat_id}},
        },
    }


class FaqTests(unittest.TestCase):
    def test_match_by_keyword(self):
        self.assertEqual(match_faq("what is the price?", FAQ)["answer"], "From $49.")
        self.assertEqual(
            match_faq("can I pay with USDT?", FAQ)["answer"],
            "Crypto or bank transfer.",
        )

    def test_no_match_returns_none(self):
        self.assertIsNone(match_faq("hello there friend", FAQ))

    def test_best_score_wins(self):
        entry = match_faq("price and cost and how much to pay", FAQ)
        self.assertEqual(entry["question"], "How much does it cost?")

    def test_load_faq_from_file(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as fh:
            json.dump({"faq": FAQ + [{"question": "", "answer": ""}]}, fh)
            path = fh.name
        try:
            loaded = load_faq(path)
            self.assertEqual(len(loaded), 2)  # empty entry dropped
            self.assertEqual(loaded[0]["keywords"], ["price", "cost", "how much"])
        finally:
            os.unlink(path)

    def test_shipped_faq_json_is_valid(self):
        path = os.path.join(os.path.dirname(__file__), "..", "faq.json")
        loaded = load_faq(path)
        self.assertGreaterEqual(len(loaded), 3)
        for entry in loaded:
            self.assertTrue(entry["question"])
            self.assertTrue(entry["answer"])
            self.assertTrue(entry["keywords"])


class SpamTests(unittest.TestCase):
    def test_plain_text_is_not_spam(self):
        self.assertFalse(is_spam("hello, how much does a bot cost?"))

    def test_link_is_spam(self):
        self.assertTrue(is_spam("earn money https://scam.example.xyz/win"))
        self.assertTrue(is_spam("join t.me/freecrypto123"))
        self.assertTrue(is_spam("visit www.cheap-pills.top now"))

    def test_allowed_domain_is_not_spam(self):
        self.assertFalse(
            is_spam("see https://example.com/pricing", {"example.com"})
        )
        self.assertFalse(
            is_spam("see https://docs.example.com/x", {"example.com"})
        )

    def test_mixed_links_still_spam(self):
        self.assertTrue(
            is_spam(
                "https://example.com and https://evil.xyz",
                {"example.com"},
            )
        )


class MenuTests(unittest.TestCase):
    def test_main_menu_structure(self):
        menu = build_main_menu()
        buttons = [b for row in menu["inline_keyboard"] for b in row]
        callbacks = {b["callback_data"] for b in buttons}
        self.assertEqual(
            callbacks,
            {"menu:faq", "menu:subscribe", "menu:unsubscribe", "menu:help"},
        )

    def test_faq_keyboard_lists_questions_plus_back(self):
        keyboard = build_faq_keyboard(FAQ)
        rows = keyboard["inline_keyboard"]
        self.assertEqual(len(rows), len(FAQ) + 1)
        self.assertEqual(rows[0][0]["callback_data"], "faq:0")
        self.assertEqual(rows[-1][0]["callback_data"], "menu:main")


class SubscriberStoreTests(unittest.TestCase):
    def test_add_remove_list(self):
        store = SubscriberStore()
        self.assertTrue(store.add(111))
        self.assertFalse(store.add(111))  # duplicate ignored
        self.assertTrue(store.add(222))
        self.assertEqual(store.list_ids(), [111, 222])
        self.assertIn(111, store)
        self.assertTrue(store.remove(111))
        self.assertFalse(store.remove(111))
        self.assertEqual(store.list_ids(), [222])


class HandleUpdateTests(unittest.TestCase):
    def setUp(self):
        self.store = SubscriberStore()

    def test_start_shows_menu(self):
        actions = handle_update(msg_update("/start"), FAQ, self.store)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["type"], "message")
        self.assertIn("inline_keyboard", actions[0]["reply_markup"])

    def test_help(self):
        actions = handle_update(msg_update("/help"), FAQ, self.store)
        self.assertIn("/subscribe", actions[0]["text"])

    def test_faq_question_answered(self):
        actions = handle_update(msg_update("how much is it?"), FAQ, self.store)
        self.assertEqual(actions[0]["text"], "From $49.")

    def test_unknown_text_gets_fallback(self):
        actions = handle_update(msg_update("asdf qwer"), FAQ, self.store)
        self.assertIn("/faq", actions[0]["text"])

    def test_spam_link_deleted_and_warned(self):
        actions = handle_update(
            msg_update("free money https://scam.xyz", message_id=99),
            FAQ,
            self.store,
        )
        types = [a["type"] for a in actions]
        self.assertEqual(types, ["delete", "message"])
        self.assertEqual(actions[0]["message_id"], 99)

    def test_subscribe_unsubscribe_flow(self):
        actions = handle_update(msg_update("/subscribe"), FAQ, self.store)
        self.assertIn("Subscribed", actions[0]["text"])
        self.assertIn(42, self.store)
        actions = handle_update(msg_update("/unsubscribe"), FAQ, self.store)
        self.assertIn("Unsubscribed", actions[0]["text"])
        self.assertNotIn(42, self.store)

    def test_broadcast_admin_only(self):
        self.store.add(1001)
        self.store.add(1002)
        denied = handle_update(
            msg_update("/broadcast hello", user_id=7),
            FAQ,
            self.store,
            admin_ids={999},
        )
        self.assertIn("Only admins", denied[0]["text"])

        allowed = handle_update(
            msg_update("/broadcast hello all", user_id=999),
            FAQ,
            self.store,
            admin_ids={999},
        )
        self.assertEqual(allowed[0]["type"], "broadcast")
        self.assertEqual(allowed[0]["chat_ids"], [1001, 1002])
        self.assertEqual(allowed[0]["text"], "hello all")

    def test_callback_faq_answer(self):
        actions = handle_update(callback_update("faq:1"), FAQ, self.store)
        self.assertEqual(actions[0]["text"], "Crypto or bank transfer.")

    def test_callback_subscribe(self):
        actions = handle_update(callback_update("menu:subscribe"), FAQ, self.store)
        self.assertIn(42, self.store)
        self.assertIn("Subscribed", actions[0]["text"])


if __name__ == "__main__":
    unittest.main()
