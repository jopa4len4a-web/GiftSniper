import unittest

from app.market import analyze


def listing(listing_id, price, gift_id=100, model="Model", background="Blue", symbol="Star"):
    return {
        "id": listing_id,
        "price": price,
        "gift_id": gift_id,
        "model": model,
        "background": background,
        "symbol": symbol,
    }


class MarketAnalysisTests(unittest.TestCase):
    def test_floor_is_scoped_to_exact_gift_variant(self):
        rows = [
            listing(1, 500, gift_id=100),
            listing(2, 700, gift_id=100),
            listing(3, 300, gift_id=200),
        ]

        floors, deals = analyze(rows, 0)

        self.assertEqual(floors[(100, "model", "blue", "star")], 500)
        self.assertEqual(floors[(200, "model", "blue", "star")], 300)
        self.assertEqual({row["id"] for row, _, _ in deals}, {1})

    def test_cheapest_listing_is_compared_with_second_cheapest(self):
        rows = [listing(1, 800), listing(2, 1000), listing(3, 1200)]

        _, deals = analyze(rows, 20)

        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0][0]["id"], 1)
        self.assertEqual(deals[0][1], 1000)
        self.assertAlmostEqual(deals[0][2], 20)

    def test_equal_lowest_prices_are_not_false_discounts(self):
        rows = [listing(1, 800), listing(2, 800), listing(3, 1000)]

        _, deals = analyze(rows, 1)

        self.assertEqual(deals, [])

    def test_single_listing_has_floor_but_no_comparison_deal(self):
        floors, deals = analyze([listing(1, 800)], 0)

        self.assertEqual(floors[(100, "model", "blue", "star")], 800)
        self.assertEqual(deals, [])

    def test_trait_names_are_case_insensitive(self):
        rows = [
            listing(1, 700, model="Model", background="BLUE", symbol="Star"),
            listing(2, 1000, model="model", background="blue", symbol="STAR"),
        ]

        floors, deals = analyze(rows, 20)

        self.assertEqual(len(floors), 1)
        self.assertEqual(len(deals), 1)


if __name__ == "__main__":
    unittest.main()
