import unittest

from app.market import analyze


class MarketTests(unittest.TestCase):
    def test_floor_is_separated_by_all_attributes(self):
        rows = [
            {"id": 1, "gift_id": 101, "model": "A", "background": "Blue", "symbol": "Star", "price": 100},
            {"id": 2, "gift_id": 101, "model": "A", "background": "Blue", "symbol": "Star", "price": 80},
            {"id": 3, "gift_id": 101, "model": "A", "background": "Red", "symbol": "Star", "price": 50},
        ]
        floors, deals = analyze(rows, 10)
        self.assertEqual(floors[(101, "a", "blue", "star")], 80)
        self.assertEqual(floors[(101, "a", "red", "star")], 50)
        self.assertEqual([item[0]["id"] for item in deals], [2])

    def test_floor_never_mixes_different_gift_types(self):
        rows = [
            {"id": 1, "gift_id": 101, "model": "A", "background": "Blue", "symbol": "Star", "price": 100},
            {"id": 2, "gift_id": 202, "model": "A", "background": "Blue", "symbol": "Star", "price": 50},
        ]
        floors, deals = analyze(rows, 0)
        self.assertEqual(floors[(101, "a", "blue", "star")], 100)
        self.assertEqual(floors[(202, "a", "blue", "star")], 50)
        self.assertEqual(deals, [])

    def test_single_listing_is_not_a_deal(self):
        rows = [
            {"id": 1, "gift_id": 101, "model": "A", "background": "Blue", "symbol": "Star", "price": 100}
        ]
        floors, deals = analyze(rows, 0)
        self.assertEqual(len(floors), 1)
        self.assertEqual(deals, [])


if __name__ == "__main__":
    unittest.main()
