import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.db import Database
from app.marketplace import _attribute_names, _stars_price


class Model:
    name = "Model X"


class Backdrop:
    name = "Blue"


class Pattern:
    name = "Star"


class MarketplaceParserTests(unittest.TestCase):
    def test_price_from_stars_amount(self):
        gift = SimpleNamespace(
            resell_amount=[SimpleNamespace(amount=125, nanos=0)]
        )
        self.assertEqual(_stars_price(gift), 125.0)

    def test_attributes_are_mapped_to_marketplace_fields(self):
        gift = SimpleNamespace(attributes=[Model(), Backdrop(), Pattern()])
        self.assertEqual(
            _attribute_names(gift),
            ("Model X", "Blue", "Star"),
        )


class MarketplaceDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp_dir.name) / "data" / "test.db"))
        await self.db.init()

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_live_snapshot_catalog_and_listings(self):
        catalog = [{
            "gift_id": 101,
            "title": "Gift Type",
            "base_price": 50,
            "resale_count": 1,
            "variants": ["Model X / Blue / Star"],
        }]
        listings = [{
            "gift_id": 101,
            "gift_num": 7,
            "slug": "gift-7",
            "model": "Model X",
            "background": "Blue",
            "symbol": "Star",
            "price": 125,
            "url": "https://t.me/nft/gift-7",
            "market_key": "101|model x|blue|star",
        }]
        self.assertEqual(await self.db.sync_market_snapshot(catalog, listings), 1)
        rows = await self.db.all_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "telegram_mtproto")
        self.assertEqual(rows[0]["gift_num"], 7)
        overview = await self.db.market_overview()
        self.assertEqual(overview["gift_types"], 1)
        self.assertEqual(overview["market_listings"], 1)

    async def test_empty_snapshot_marks_old_market_rows_inactive(self):
        catalog = [{
            "gift_id": 101, "title": "Gift Type", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Model X", "background": "Blue", "symbol": "Star",
            "price": 125, "url": "https://t.me/nft/gift-7",
            "market_key": "101|model x|blue|star",
        }
        await self.db.sync_market_snapshot(catalog, [listing])
        await self.db.sync_market_snapshot(catalog, [])
        self.assertEqual(await self.db.all_active(), [])


if __name__ == "__main__":
    unittest.main()
