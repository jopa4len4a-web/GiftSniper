import unittest

from app.autobuy import run_once, select_candidates


def row(slug="gift-1", price=50, gift_id=7, row_id=1,
        model="Model", background="Blue", symbol="Star"):
    return {
        "id": row_id, "gift_id": gift_id, "slug": slug, "price": price,
        "url": f"https://t.me/nft/{slug}",
        "model": model, "background": background, "symbol": symbol,
    }


class SelectCandidatesTests(unittest.TestCase):
    def test_only_lowest_price_in_each_exact_variant_is_selected(self):
        rows = [
            row("a", 100, row_id=1),
            row("b", 120, row_id=2),
            row("c", 80, row_id=3, model="Other"),
            row("d", 90, row_id=4, model="Other"),
        ]
        result = select_candidates(rows)
        self.assertEqual({item["slug"] for item in result}, {"a", "c"})
        self.assertEqual({item["price"] for item in result}, {100, 80})

    def test_groups_include_gift_type_and_all_traits(self):
        rows = [
            row("a", 100, gift_id=7, row_id=1),
            row("b", 90, gift_id=8, row_id=2),
            row("c", 80, gift_id=7, row_id=3, symbol="Moon"),
        ]
        self.assertEqual({item["slug"] for item in select_candidates(rows)}, {"a", "b", "c"})

    def test_equal_floor_listings_are_both_candidates(self):
        rows = [row("a", 50, row_id=1), row("b", 50, row_id=2)]
        self.assertEqual({item["slug"] for item in select_candidates(rows)}, {"a", "b"})

    def test_invalid_rows_are_ignored(self):
        rows = [
            row("", 10, row_id=1),
            row("zero", 0, row_id=2),
            {"slug": "bad", "price": "not-a-price", "model": "x",
             "background": "y", "symbol": "z"},
        ]
        self.assertEqual(select_candidates(rows), [])

    def test_floor_monitor_only_reports_new_candidates(self):
        seen = set()
        rows = [row("a", 50), row("b", 70, row_id=2)]
        first = run_once(rows, "monitor", seen)
        second = run_once(rows, "monitor", seen)
        self.assertEqual([item.slug for item in first], ["a"])
        self.assertEqual(second, [])

    def test_off_mode_does_nothing(self):
        self.assertEqual(run_once([row()], "off", set()), [])


if __name__ == "__main__":
    unittest.main()
