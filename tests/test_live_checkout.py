import unittest

from shopping.live_checkout import READ, read_checkouts


class CheckoutReadTests(unittest.TestCase):
    def test_no_mutations_and_total_not_a_receipt(self):
        class Browser:
            def tabs(self):
                return [
                    {"url": "https://mobile.yangkeduo.com/order_checkout.html?session=private", "tabId": 4},
                    {"url": "https://trade.jd.com/shopping/order/getOrderInfo.action", "tabId": 9},
                    {"url": "https://buy.tmall.com.other.test/order/confirm_order.htm", "tabId": 12},
                ]

            def _call(self, action, args):
                assert action == "evaluate" and args["code"] == READ
                assert args["tabId"] in (4, 9)
                if args["tabId"] == 4:
                    return {"value": {"host": "mobile.yangkeduo.com", "path": "/order_checkout.html",
                                      "label": "立即支付", "amount": "2,379.01"}}
                return {"value": {"host": "trade.jd.com", "path": "/shopping/order/getOrderInfo.action",
                                  "label": "提交订单", "amount": "2998.00"}}

        self.assertEqual(read_checkouts(Browser()), [
            {"platform": "pdd", "tab": 4, "status": "payment_control", "total_fen": 237901},
            {"platform": "jd", "tab": 9, "status": "not_verified"},
        ])
