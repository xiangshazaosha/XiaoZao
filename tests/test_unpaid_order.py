import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shopping.unpaid_order import BLOCKED, DONE, UNKNOWN, Checkout, Receipt, UnpaidOrders
from shopping.voice_reader import _matches, _variant


class UnpaidTest(unittest.TestCase):
    def setUp(self):
        fixture = json.loads((Path(__file__).resolve().parents[1] / "examples/compare.fixture.json").read_text("utf-8"))
        self.req, self.offer, self.now = fixture["request"], fixture["offers"][0], fixture["now"]
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "orders.db"
        self.orders = UnpaidOrders(self.db, lambda: self.now)
        self.page = Checkout({**copy.deepcopy(self.offer), "stage": "checkout_preview",
                              "observed_at": self.now}, "tab-1/nonce", True, 1)
        self.clicks = 0
        self.receipt = Receipt(self.page.document, "12345", self.offer["sku"], 1, self.offer["total_fen"],
                               "pending_payment")

    def checkout(self):
        return self.page

    def submit_if_unchanged(self, expected):
        self.assertEqual(self.page, expected)
        self.clicks += 1
        return self.receipt

    def run_order(self):
        return self.orders.submit_once("job1", "voice-scope", self.req, self.offer, self)

    def test_single_purchase_reaches_pending_payment_without_second_confirmation(self):
        self.assertEqual(DONE, self.run_order())
        self.orders = UnpaidOrders(self.db, lambda: self.now)
        self.assertEqual(DONE, self.run_order())
        self.assertEqual(1, self.clicks)

    def test_lost_reply_never_retries(self):
        self.receipt = None
        self.assertEqual(UNKNOWN, self.run_order())
        self.assertEqual(UNKNOWN, self.run_order())
        self.assertEqual(1, self.clicks)

    def test_separate_payment_must_be_proven(self):
        self.page = Checkout(self.page.preview, self.page.document, False, 1)
        self.assertEqual(BLOCKED, self.run_order())
        self.assertEqual(0, self.clicks)

    def test_extra_cart_items_or_price_change_never_submit(self):
        self.page = Checkout(self.page.preview, self.page.document, True, 2)
        self.assertEqual(BLOCKED, self.run_order())
        self.page = Checkout({**self.page.preview, "total_fen": 1}, self.page.document, True, 1)
        self.assertEqual(BLOCKED, self.run_order())
        self.assertEqual(0, self.clicks)

    def test_unrelated_receipt_not_accepted(self):
        self.receipt = Receipt("another-checkout", "12345", self.offer["sku"], 1, self.offer["total_fen"],
                               "pending_payment")
        self.assertEqual(UNKNOWN, self.run_order())

    def test_real_world_listing_counterexamples(self):
        self.assertFalse(_matches("大疆 Action 6", "大疆 Osmo Action 6 标准套装 拆封激活"))
        self.assertFalse(_matches("大疆 Action 6", "大疆 Action6 仅激活未使用 官方标配"))
        self.assertFalse(_matches("大疆 Action 6", "大疆 Action6 标准套装 9 9 新"))
        self.assertFalse(_matches("大疆 Action 6", "大疆 Action6S 标准套装"))
        self.assertTrue(_matches("大疆 Action 6", "大疆 Osmo Action 6 标准套装 未拆封未激活"))
        self.assertFalse(_variant("全新标准套装", "大疆 Osmo Action 6 标准版【自由潜水/浮潜套装】"))
