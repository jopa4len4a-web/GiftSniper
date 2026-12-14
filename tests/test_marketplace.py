import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.db import Database
from app.marketplace import _attribute_names, _fetch_resale_pages, _live_listing_price, _matches_live_listing, _stars_price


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

    def test_invalid_or_non_finite_prices_are_ignored(self):
        for amount in ("not-a-number", float("nan"), float("inf"), -1):
            gift = SimpleNamespace(
                resell_amount=[SimpleNamespace(amount=amount, nanos=0)]
            )
            self.assertIsNone(_stars_price(gift))

        missing = SimpleNamespace(resell_amount=[])
        self.assertIsNone(_stars_price(missing))

    def test_attributes_are_mapped_to_marketplace_fields(self):
        gift = SimpleNamespace(attributes=[Model(), Backdrop(), Pattern()])
        self.assertEqual(
            _attribute_names(gift),
            ("Model X", "Blue", "Star"),
        )


    def test_current_price_lookup_accepts_changed_price_but_requires_exact_slug(self):
        current = SimpleNamespace(
            gift=SimpleNamespace(
                slug="gift-5",
                resell_amount=[SimpleNamespace(amount=137, nanos=500_000_000)],
            )
        )
        self.assertEqual(_live_listing_price("gift-5", current), 137.5)
        self.assertIsNone(_live_listing_price("gift-6", current))
        self.assertIsNone(_live_listing_price("", current))
        self.assertIsNone(
            _live_listing_price(
                "gift-5",
                SimpleNamespace(gift=SimpleNamespace(slug="gift-5", resell_amount=[])),
            )
        )

    def test_listing_verification_requires_same_slug_and_price(self):
        listing = {"id": 5, "slug": "gift-5", "price": 125}
        current = SimpleNamespace(
            gift=SimpleNamespace(
                slug="gift-5",
                resell_amount=[SimpleNamespace(amount=125, nanos=0)],
            )
        )
        self.assertTrue(_matches_live_listing(listing, current))

        changed_price = SimpleNamespace(
            gift=SimpleNamespace(
                slug="gift-5",
                resell_amount=[SimpleNamespace(amount=126, nanos=0)],
            )
        )
        self.assertFalse(_matches_live_listing(listing, changed_price))

        different_slug = SimpleNamespace(
            gift=SimpleNamespace(
                slug="gift-6",
                resell_amount=[SimpleNamespace(amount=125, nanos=0)],
            )
        )
        self.assertFalse(_matches_live_listing(listing, different_slug))

        no_longer_listed = SimpleNamespace(
            gift=SimpleNamespace(slug="gift-5", resell_amount=None)
        )
        self.assertFalse(_matches_live_listing(listing, no_longer_listed))



class MarketplacePaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_next_offset_is_used_until_telegram_finishes(self):
        first = SimpleNamespace(id=1)
        second = SimpleNamespace(id=2)

        class FakeClient:
            def __init__(self):
                self.requests = []

            async def __call__(self, request):
                self.requests.append(request)
                if len(self.requests) == 1:
                    return SimpleNamespace(gifts=[first], next_offset="cursor-1")
                return SimpleNamespace(gifts=[second], next_offset=None)

        client = FakeClient()
        items, pages = await _fetch_resale_pages(client, 101)

        self.assertEqual(items, [first, second])
        self.assertEqual(pages, 2)
        self.assertEqual([request.offset for request in client.requests], ["", "cursor-1"])
        self.assertEqual(client.requests[0].attributes_hash, 0)
        self.assertIsNone(client.requests[1].attributes_hash)
        self.assertTrue(all(request.sort_by_price for request in client.requests))
        self.assertTrue(all(request.stars_only for request in client.requests))

    async def test_repeated_offset_aborts_instead_of_committing_partial_scan(self):
        class FakeClient:
            def __init__(self):
                self.requests = []

            async def __call__(self, request):
                self.requests.append(request)
                return SimpleNamespace(gifts=[], next_offset="same-cursor")

        client = FakeClient()
        with self.assertRaisesRegex(RuntimeError, "repeated a pagination cursor"):
            await _fetch_resale_pages(client, 202)

        self.assertEqual(len(client.requests), 2)

    async def test_page_limit_aborts_instead_of_returning_partial_scan(self):
        from unittest.mock import patch
        import app.marketplace as marketplace

        class FakeClient:
            def __init__(self):
                self.requests = []

            async def __call__(self, request):
                self.requests.append(request)
                return SimpleNamespace(
                    gifts=[SimpleNamespace(id=len(self.requests))],
                    next_offset=f"cursor-{len(self.requests)}",
                )

        client = FakeClient()
        with patch.object(marketplace, "MAX_RESALE_PAGES", 1):
            with self.assertRaisesRegex(RuntimeError, "exceeded the 1-page safety limit"):
                await _fetch_resale_pages(client, 303)

        self.assertEqual(len(client.requests), 1)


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


    async def test_market_listing_lookup_preserves_inactive_telegram_slug_for_recheck(self):
        await self.db.add_listing(
            "Manual Model", "Blue", "Star", 10, "https://example.com/manual"
        )
        catalog = [{
            "gift_id": 101, "title": "Gift Type", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Live Model", "background": "Blue", "symbol": "Star",
            "price": 125, "url": "https://t.me/nft/gift-7",
            "market_key": "101|live model|blue|star",
        }
        await self.db.sync_market_snapshot(catalog, [listing])
        rows = await self.db.market_active()
        live_id = rows[0]["id"]

        found = await self.db.market_listing_by_id(live_id)
        self.assertEqual(found["slug"], "gift-7")
        self.assertIsNone(await self.db.market_listing_by_id(999999))

        await self.db.deactivate(live_id)
        # Keep the slug so a later Telegram lookup can confirm that it disappeared.
        self.assertEqual(
            (await self.db.market_listing_by_id(live_id))["slug"],
            "gift-7",
        )

    async def test_purchase_watchlist_is_per_user_and_updates_target(self):
        catalog = [{
            "gift_id": 101, "title": "Gift Type", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Live Model", "background": "Blue", "symbol": "Star",
            "price": 125, "url": "https://t.me/nft/gift-7",
            "market_key": "101|live model|blue|star",
        }
        await self.db.sync_market_snapshot(catalog, [listing])
        listing_id = (await self.db.market_active())[0]["id"]

        self.assertTrue(await self.db.add_purchase_watch(7, listing_id, 120))
        self.assertTrue(await self.db.add_purchase_watch(7, listing_id, 115))
        self.assertTrue(await self.db.add_purchase_watch(8, listing_id, 110))

        user_seven = await self.db.purchase_watchlist(7)
        user_eight = await self.db.purchase_watchlist(8)
        self.assertEqual(len(user_seven), 1)
        self.assertEqual(user_seven[0]["max_price"], 115)
        self.assertEqual(user_eight[0]["max_price"], 110)
        self.assertTrue(await self.db.remove_purchase_watch(7, user_seven[0]["watch_id"]))
        self.assertEqual(await self.db.purchase_watchlist(7), [])
        self.assertEqual(len(await self.db.purchase_watchlist(8)), 1)

    async def test_purchase_watchlist_becomes_ready_only_at_or_below_limit(self):
        catalog = [{
            "gift_id": 101, "title": "Gift Type", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Live Model", "background": "Blue", "symbol": "Star",
            "price": 100, "url": "https://t.me/nft/gift-7",
            "market_key": "101|live model|blue|star",
        }
        await self.db.sync_market_snapshot(catalog, [listing])
        listing_id = (await self.db.market_active())[0]["id"]
        await self.db.add_purchase_watch(7, listing_id, 95)
        watch = (await self.db.purchase_watchlist(7))[0]

        self.assertFalse(
            await self.db.mark_purchase_watch_ready(7, watch["watch_id"], 96)
        )
        self.assertTrue(
            await self.db.mark_purchase_watch_ready(7, watch["watch_id"], 95)
        )
        self.assertFalse(
            await self.db.mark_purchase_watch_ready(7, watch["watch_id"], 90)
        )
        ready = await self.db.purchase_watchlist(7)
        self.assertEqual(ready[0]["status"], "ready")

    async def test_purchase_watchlist_rejects_non_marketplace_listing(self):
        await self.db.add_listing(
            "Manual Model", "Blue", "Star", 10, "https://example.com/manual"
        )
        listing_id = (await self.db.all_active())[0]["id"]
        self.assertFalse(await self.db.add_purchase_watch(7, listing_id, 9))

    async def test_market_active_excludes_manual_rows(self):
        await self.db.add_listing(
            "Manual Model", "Blue", "Star", 1, "https://example.com/manual"
        )
        catalog = [{
            "gift_id": 101, "title": "Gift Type", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Live Model", "background": "Blue", "symbol": "Star",
            "price": 125, "url": "https://t.me/nft/gift-7",
            "market_key": "101|live model|blue|star",
        }
        await self.db.sync_market_snapshot(catalog, [listing])
        rows = await self.db.market_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model"], "Live Model")

    async def test_access_control_defaults_to_private_and_supports_public_switch(self):
        self.assertFalse(await self.db.has_access(55, "guest"))
        await self.db.grant_username("guest")
        self.assertTrue(await self.db.has_access(55, "guest"))
        self.assertFalse(await self.db.has_access(56, "other"))
        await self.db.set_public_access(True)
        self.assertTrue(await self.db.has_access(56, "other"))
        await self.db.set_public_access(False)
        self.assertFalse(await self.db.has_access(56, "other"))

    async def test_revoke_username_removes_username_grant(self):
        await self.db.grant_username("sample_user")
        self.assertTrue(await self.db.has_access(88, "sample_user"))
        self.assertTrue(await self.db.revoke_username("@sample_user"))
        self.assertFalse(await self.db.has_access(88, "sample_user"))

    async def test_user_alert_repeats_only_after_meaningful_deal_change(self):
        await self.db.add_listing(
            "Model X", "Blue", "Star", 80, "https://t.me/nft/gift-alert"
        )
        listing_id = (await self.db.all_active())[0]["id"]

        self.assertTrue(await self.db.add_user_alert_once(7, listing_id, 100, 20))
        self.assertFalse(await self.db.add_user_alert_once(7, listing_id, 100, 20))
        # Tiny API rounding noise must not produce another notification.
        self.assertFalse(await self.db.add_user_alert_once(7, listing_id, 100.001, 20.04))
        # A material discount/reference change should be reported again.
        self.assertTrue(await self.db.add_user_alert_once(7, listing_id, 110, 27.3))

        history = await self.db.history_for_user(7, 10)
        self.assertEqual(len(history), 1)
        self.assertAlmostEqual(history[0]["reference_floor"], 110)
        self.assertAlmostEqual(history[0]["discount_percent"], 27.3)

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

    async def test_failed_snapshot_write_preserves_previous_committed_snapshot(self):
        original_catalog = [{
            "gift_id": 101, "title": "Original Gift", "base_price": 50,
            "resale_count": 1, "variants": [],
        }]
        original_listing = {
            "gift_id": 101, "gift_num": 7, "slug": "gift-7",
            "model": "Model X", "background": "Blue", "symbol": "Star",
            "price": 125, "url": "https://t.me/nft/gift-7",
            "market_key": "101|model x|blue|star",
        }
        await self.db.sync_market_snapshot(original_catalog, [original_listing])

        replacement_catalog = [{
            "gift_id": 202, "title": "Incomplete Gift", "base_price": 75,
            "resale_count": 1, "variants": [],
        }]
        malformed_listing = {
            "gift_id": 202, "gift_num": 8, "slug": "gift-8",
            "model": "Other Model", "background": "Red", "symbol": "Moon",
            "price": 150, "url": "https://t.me/nft/gift-8",
        }
        with self.assertRaises(KeyError):
            await self.db.sync_market_snapshot(replacement_catalog, [malformed_listing])

        rows = await self.db.market_active()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["slug"], "gift-7")
        catalog_rows = await self.db.gift_type_list(10)
        self.assertEqual([row["title"] for row in catalog_rows], ["Original Gift"])


if __name__ == "__main__":
    unittest.main()
