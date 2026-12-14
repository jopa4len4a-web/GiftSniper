import asyncio
import tempfile
import unittest
from pathlib import Path

import aiosqlite

from app.db import Database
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


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp_dir.name) / "nested" / "test.db"))
        await self.db.init()

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_additive_migration_adds_marketplace_columns(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.db"
        async with aiosqlite.connect(legacy_path) as legacy:
            await legacy.execute("""
                CREATE TABLE listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    model TEXT NOT NULL COLLATE NOCASE,
                    background TEXT NOT NULL COLLATE NOCASE,
                    symbol TEXT NOT NULL COLLATE NOCASE,
                    price REAL NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL DEFAULT 'manual',
                    active INTEGER NOT NULL DEFAULT 1
                )
            """)
            await legacy.commit()

        legacy_db = Database(str(legacy_path))
        await legacy_db.init()
        async with legacy_db.connect() as connection:
            cursor = await connection.execute("PRAGMA table_info(listings)")
            columns = {row["name"] for row in await cursor.fetchall()}
        self.assertTrue({
            "gift_id", "gift_num", "slug", "market_key", "last_seen_at"
        }.issubset(columns))

    async def test_duplicate_listing_url_updates_existing_row(self):
        await self.db.add_listing(
            "Model A", "Blue", "Star", 100, "https://example.com/duplicate"
        )
        await self.db.add_listing(
            "Model B", "Red", "Moon", 80, "https://example.com/duplicate"
        )
        rows = await self.db.all_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model"], "Model B")
        self.assertEqual(rows[0]["price"], 80)

    async def test_user_alert_deduplication_under_concurrency(self):
        await self.db.add_listing(
            "Model", "Blue", "Star", 125, "https://example.com/concurrent"
        )
        listing = (await self.db.all_active())[0]
        results = await asyncio.gather(*[
            self.db.add_user_alert_once(7001, listing["id"], 150, 16.6)
            for _ in range(10)
        ])
        self.assertEqual(sum(bool(value) for value in results), 1)
        self.assertEqual(len(await self.db.history_for_user(7001)), 1)

    async def test_database_crud_and_reopen(self):
        await self.db.add_listing("Model", "Blue", "Star", 125, "https://example.com/1")
        rows = await self.db.all_active()
        self.assertEqual(len(rows), 1)
        listing_id = rows[0]["id"]
        self.assertEqual(rows[0]["price"], 125)

        await self.db.set_setting("threshold", 12.5)
        self.assertEqual(await self.db.get_setting("threshold", 10), "12.5")

        self.assertTrue(await self.db.add_alert_once(listing_id, 150, 16.6))
        self.assertFalse(await self.db.add_alert_once(listing_id, 150, 16.6))
        self.assertEqual(len(await self.db.history()), 1)

        stats = await self.db.stats()
        self.assertEqual(stats["listings"], 1)
        self.assertEqual(stats["alerts"], 1)

        await self.db.record_scan(1, 1)
        self.assertEqual((await self.db.stats())["scans"], 1)

        self.assertTrue(await self.db.deactivate(listing_id))
        self.assertEqual(await self.db.all_active(), [])


if __name__ == "__main__":
    unittest.main()
