import tempfile
import time
import unittest
from pathlib import Path

from app.db import Database


class AccountLinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp_dir.name) / "links.db"))
        await self.db.init()

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_consent_is_per_user_scope_and_version(self):
        self.assertFalse(await self.db.has_user_consent(12345, "identity_link", 1))
        await self.db.record_user_consent(12345, "identity_link", 1)

        self.assertTrue(await self.db.has_user_consent(12345, "identity_link", 1))
        self.assertFalse(await self.db.has_user_consent(99999, "identity_link", 1))
        self.assertFalse(await self.db.has_user_consent(12345, "other_scope", 1))
        self.assertFalse(await self.db.has_user_consent(12345, "identity_link", 2))

        # Repeated callback delivery must be idempotent.
        await self.db.record_user_consent(12345, "identity_link", 1)
        self.assertTrue(await self.db.has_user_consent(12345, "identity_link", 1))

    async def test_token_is_one_time_and_bound_to_requesting_user(self):
        await self.db.create_account_link_token(12345, "one-time-secret-token-123456", int(time.time()) + 600)

        wrong_user = await self.db.confirm_account_link(
            "one-time-secret-token-123456", 99999, "wrong_user"
        )
        self.assertIsNone(wrong_user)
        self.assertIsNone(await self.db.linked_account(99999))

        linked = await self.db.confirm_account_link(
            "one-time-secret-token-123456", 12345, "owner_user"
        )
        self.assertEqual(linked, 12345)
        account = await self.db.linked_account(12345)
        self.assertEqual(account["telegram_user_id"], 12345)
        self.assertEqual(account["username"], "owner_user")

        reused = await self.db.confirm_account_link(
            "one-time-secret-token-123456", 12345, "owner_user"
        )
        self.assertIsNone(reused)

    async def test_expired_token_is_rejected(self):
        await self.db.create_account_link_token(12345, "expired-secret-token-123456", int(time.time()) - 1)
        result = await self.db.confirm_account_link(
            "expired-secret-token-123456", 12345, "owner_user"
        )
        self.assertIsNone(result)
        self.assertIsNone(await self.db.linked_account(12345))

    async def test_unlink_removes_server_side_link_only(self):
        await self.db.create_account_link_token(12345, "another-secret-token-123456", int(time.time()) + 600)
        await self.db.confirm_account_link(
            "another-secret-token-123456", 12345, "owner_user"
        )
        await self.db.unlink_account(12345)
        self.assertIsNone(await self.db.linked_account(12345))


if __name__ == "__main__":
    unittest.main()
