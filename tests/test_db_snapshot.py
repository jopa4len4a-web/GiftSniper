import tempfile
import unittest
from pathlib import Path

from app.db import Database


class MarketSnapshotSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp_dir.name) / "test.db"))
        await self.db.init()
        await self.db.add_listing(
            "Model A", "Blue", "Star", 100,
            "https://t.me/nft/old-listing", source="telegram_mtproto",
        )

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_empty_catalog_cannot_deactivate_existing_snapshot(self):
        with self.assertRaises(ValueError):
            await self.db.sync_market_snapshot([], [])

        rows = await self.db.market_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://t.me/nft/old-listing")

    async def test_failed_write_rolls_back_deactivation_and_catalog_changes(self):
        gift_types = [{
            "gift_id": 77,
            "title": "New gift",
            "base_price": 10,
            "resale_count": 1,
            "variants": [],
        }]
        malformed_listing = {
            "model": "Model B",
            "background": "Red",
            "symbol": "Moon",
            "price": 90,
            "url": "https://t.me/nft/new-listing",
            "gift_id": 77,
            "gift_num": 2,
            "slug": "new-listing",
            # market_key intentionally missing to force a mid-transaction error.
        }

        with self.assertRaises(KeyError):
            await self.db.sync_market_snapshot(gift_types, [malformed_listing])

        rows = await self.db.market_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://t.me/nft/old-listing")
        self.assertEqual(await self.db.gift_type_list(), [])

    async def test_complete_snapshot_replaces_old_market_rows(self):
        gift_types = [{
            "gift_id": 88,
            "title": "Gift",
            "base_price": 10,
            "resale_count": 1,
            "variants": ["Model C / Green / Moon"],
        }]
        listings = [{
            "model": "Model C",
            "background": "Green",
            "symbol": "Moon",
            "price": 80,
            "url": "https://t.me/nft/new-complete",
            "gift_id": 88,
            "gift_num": 3,
            "slug": "new-complete",
            "market_key": "88|model c|green|moon",
        }]

        count = await self.db.sync_market_snapshot(gift_types, listings)

        rows = await self.db.market_active()
        self.assertEqual(count, 1)
        self.assertEqual([row["url"] for row in rows], ["https://t.me/nft/new-complete"])


if __name__ == "__main__":
    unittest.main()
