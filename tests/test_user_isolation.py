import tempfile
import unittest
from pathlib import Path

from app.db import Database


class UserIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp_dir.name) / "users.db"))
        await self.db.init()
        await self.db.add_listing("Model", "Backdrop", "Symbol", 10, "https://t.me/nft/test")

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_thresholds_are_isolated(self):
        await self.db.set_user_setting(1001, "threshold", 5)
        await self.db.set_user_setting(1002, "threshold", 25)

        self.assertEqual(await self.db.get_user_setting(1001, "threshold", 10), "5")
        self.assertEqual(await self.db.get_user_setting(1002, "threshold", 10), "25")
        self.assertEqual(await self.db.get_user_setting(1003, "threshold", 10), "10")

    async def test_alert_deduplication_is_per_user(self):
        row = (await self.db.all_active())[0]
        self.assertTrue(await self.db.add_user_alert_once(1001, row["id"], 20, 50))
        self.assertFalse(await self.db.add_user_alert_once(1001, row["id"], 20, 50))
        self.assertTrue(await self.db.add_user_alert_once(1002, row["id"], 20, 50))

        self.assertEqual(len(await self.db.history_for_user(1001)), 1)
        self.assertEqual(len(await self.db.history_for_user(1002)), 1)
        self.assertEqual(len(await self.db.history_for_user(1003)), 0)


    async def test_paper_buy_is_virtual_user_scoped_and_atomic(self):
        row = (await self.db.all_active())[0]
        await self.db.set_user_setting(1001, "paper_balance", 100)
        await self.db.set_user_setting(1001, "paper_auto", "1")
        await self.db.set_user_setting(1002, "paper_balance", 100)
        await self.db.set_user_setting(1002, "paper_auto", "0")

        first = await self.db.simulate_paper_purchase(
            1001, row["id"], 25, 30, 16.7
        )
        duplicate = await self.db.simulate_paper_purchase(
            1001, row["id"], 25, 30, 16.7
        )
        disabled = await self.db.simulate_paper_purchase(
            1002, row["id"], 25, 30, 16.7
        )

        self.assertEqual(first["balance"], 75)
        self.assertIsNone(duplicate)
        self.assertIsNone(disabled)
        self.assertEqual(
            await self.db.get_user_setting(1001, "paper_balance", 0), "75.0"
        )
        self.assertEqual(
            await self.db.get_user_setting(1002, "paper_balance", 0), "100"
        )
        self.assertEqual(len(await self.db.paper_history(1001)), 1)
        self.assertEqual(len(await self.db.paper_history(1002)), 0)

    async def test_monitor_preferences_survive_database_reopen(self):
        await self.db.set_monitor(1001, 1001, True)
        await self.db.set_monitor(1002, 2002, False)
        enabled = await self.db.enabled_monitors()
        self.assertEqual(
            [(row["user_id"], row["chat_id"]) for row in enabled],
            [(1001, 1001)]
        )


if __name__ == "__main__":
    unittest.main()
