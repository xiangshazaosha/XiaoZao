from unittest import TestCase
from shopping.compare import InputError
from shopping.deals import plan_deal


def basket(name, extra, shipping, *bundles):
    return dict(id=name, filler_total_fen=extra, shipping_fen=shipping,
                fees_fen=0, coupon_bundles=list(bundles))


def coupon(name, amount, eligible, threshold):
    return dict(id=name, discount_fen=amount, eligible_subtotal_fen=eligible,
                threshold_fen=threshold, eligible=True)


class DealTest(TestCase):
    def plan(self, *baskets):
        return plan_deal(dict(product_subtotal_fen=9900, baskets=list(baskets)))

    def test_cheaper_after_filler_shipping_and_existing_coupon(self):
        single = basket("single", 0, 0, [coupon("单品券", 200, 9900, 0)])
        combined = basket("combined", 200, 100, [coupon("满百券", 900, 10100, 10000)])
        r = self.plan(single, combined)
        self.assertEqual((9300, 400, False, False), (r["estimated_total_fen"],
                         r["saving_vs_no_filler_after_coupons_fen"], r["claimed"], r["cart_changed"]))
        combined["shipping_fen"] = 600
        self.assertEqual("single", self.plan(single, combined)["basket"])

    def test_dont_stack_unapproved_combinations(self):
        a, b = coupon("A", 500, 9900, 0), coupon("B", 900, 9900, 0)
        self.assertEqual(["B"], self.plan(basket("single", 0, 0, [a], [b]))["coupons_to_check"])
        self.assertEqual(["A", "B"], self.plan(basket("single", 0, 0, [a,b]))["coupons_to_check"])
        self.assertRaises(InputError, self.plan, basket("single", 0, 0, [a,a]))

    def test_ineligible_fillers_do_not_satisfy_threshold(self):
        r = self.plan(basket("single", 0, 0),
                      basket("wrong-store", 200, 0, [coupon("满百券", 900, 9900, 10000)]))
        self.assertEqual("single", r["basket"])
