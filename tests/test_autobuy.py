import asyncio
import unittest
from types import SimpleNamespace

from telethon.errors import RPCError

from app.autobuy import BuyGuard, run_once, select_candidates

THRESHOLD = 100


def row(slug="gift-1", price=50, gift_id=7, row_id=1):
    return {"id": row_id, "gift_id": gift_id, "slug": slug, "price": price,
            "url": f"https://t.me/nft/{slug}"}


class FakeClient:
    def __init__(self, listing_price=None, form_total=None, send_error=None, delay=False):
        self.listing_price = listing_price
        self.form_total = form_total
        self.send_error = send_error
        self.delay = delay
        self.calls = []

    async def __call__(self, request):
        name = type(request).__name__
        self.calls.append(name)
        if self.delay:
            await asyncio.sleep(0)
        if name == "GetUniqueStarGiftRequest":
            amount = [] if self.listing_price is None else [
                SimpleNamespace(amount=self.listing_price, nanos=0)]
            return SimpleNamespace(gift=SimpleNamespace(slug=request.slug, resell_amount=amount))
        if name == "GetUniqueStarGiftValueInfoRequest":
            return SimpleNamespace(floor_price=40, average_price=60, listed_count=3, currency="USD")
        if name == "GetPaymentFormRequest":
            return SimpleNamespace(
                form_id=9, invoice=SimpleNamespace(prices=[SimpleNamespace(amount=self.form_total)]))
        if name == "SendStarsFormRequest":
            if self.send_error:
                raise self.send_error
            return SimpleNamespace()
        raise AssertionError(name)

    @property
    def sends(self):
        return self.calls.count("SendStarsFormRequest")


class FakeMarketplace:
    def __init__(self, client):
        self.client = client
        self.disconnects = 0

    async def connect(self):
        pass

    async def disconnect(self):
        self.disconnects += 1


class SelectCandidatesTests(unittest.TestCase):
    def test_only_strictly_below_threshold(self):
        rows = [row("a", 99), row("b", 100), row("c", 101), row("d", 10)]
        result = select_candidates(rows, 100)
        self.assertEqual([item["slug"] for item in result], ["d", "a"])

    def test_zero_or_invalid_threshold_disables(self):
        self.assertEqual(select_candidates([row()], 0), [])
        self.assertEqual(select_candidates([row()], -5), [])
        self.assertEqual(select_candidates([row()], "abc"), [])

    def test_rows_without_slug_or_price_are_ignored(self):
        rows = [row("", 5), row("x", 0), {"slug": "y", "price": None}]
        self.assertEqual(select_candidates(rows, 100), [])


class RunOnceTests(unittest.IsolatedAsyncioTestCase):
    def guard(self, **kwargs):
        return BuyGuard(cooldown=60, daily_limit=kwargs.pop("daily_limit", 1000), **kwargs)

    async def test_dry_run_never_touches_telegram(self):
        def forbidden():
            raise AssertionError("no client in dry mode")

        guard = self.guard()
        outcomes = await run_once([row()], "dry", THRESHOLD, guard, marketplace_factory=forbidden)
        self.assertEqual([o.status for o in outcomes], ["dry"])
        again = await run_once([row()], "dry", THRESHOLD, guard, marketplace_factory=forbidden)
        self.assertEqual(again, [])

    async def test_off_mode_does_nothing(self):
        self.assertEqual(await run_once([row()], "off", THRESHOLD, self.guard()), [])

    async def test_live_buys_once_and_not_again(self):
        client = FakeClient(listing_price=50, form_total=50)
        market = FakeMarketplace(client)
        guard = self.guard()
        first = await run_once([row()], "live", THRESHOLD, guard, lambda: market)
        self.assertEqual(first[0].status, "bought")
        self.assertEqual(client.sends, 1)
        self.assertEqual(market.disconnects, 1)
        second = await run_once([row()], "live", THRESHOLD, guard, lambda: market)
        self.assertEqual(second[0].status, "skipped")
        self.assertEqual(client.sends, 1)

    async def test_price_not_below_threshold_is_not_bought(self):
        client = FakeClient(listing_price=150, form_total=150)
        outcomes = await run_once([row(price=150)], "live", THRESHOLD, self.guard(),
                                  lambda: FakeMarketplace(client))
        self.assertEqual(outcomes, [])
        self.assertEqual(client.calls, [])

    async def test_stale_listing_is_not_bought(self):
        client = FakeClient(listing_price=60, form_total=60)
        outcomes = await run_once([row(price=50)], "live", THRESHOLD, self.guard(),
                                  lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "stale")
        self.assertEqual(client.sends, 0)

    async def test_unlisted_gift_is_not_bought(self):
        client = FakeClient(listing_price=None)
        outcomes = await run_once([row()], "live", THRESHOLD, self.guard(),
                                  lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "stale")
        self.assertEqual(client.sends, 0)

    async def test_form_total_above_expected_aborts(self):
        client = FakeClient(listing_price=50, form_total=500)
        outcomes = await run_once([row()], "live", THRESHOLD, self.guard(),
                                  lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "failed")
        self.assertEqual(client.sends, 0)

    async def test_parallel_runs_buy_only_once(self):
        client = FakeClient(listing_price=50, form_total=50, delay=True)
        guard = self.guard()
        results = await asyncio.gather(*[
            run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
            for _ in range(5)
        ])
        self.assertEqual(client.sends, 1)
        bought = [o for batch in results for o in batch if o.status == "bought"]
        self.assertEqual(len(bought), 1)

    async def test_daily_limit_blocks_purchase(self):
        client = FakeClient(listing_price=50, form_total=50)
        guard = self.guard(daily_limit=40)
        outcomes = await run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "skipped")
        self.assertEqual(client.sends, 0)

    async def test_zero_daily_limit_blocks_everything(self):
        client = FakeClient(listing_price=50, form_total=50)
        guard = self.guard(daily_limit=0)
        outcomes = await run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "skipped")
        self.assertEqual(client.sends, 0)

    async def test_cooldown_blocks_same_gift_id_other_listing(self):
        client = FakeClient(listing_price=50, form_total=50)
        guard = self.guard()
        await run_once([row("a", 50)], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        outcomes = await run_once([row("b", 50)], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(outcomes[0].status, "skipped")
        self.assertEqual(client.sends, 1)

    async def test_timeout_during_payment_is_unknown_and_not_retried(self):
        client = FakeClient(listing_price=50, form_total=50, send_error=TimeoutError())
        guard = self.guard()
        first = await run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(first[0].status, "unknown")
        await run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(client.sends, 1)

    async def test_definite_rejection_releases_listing_but_keeps_cooldown(self):
        client = FakeClient(listing_price=50, form_total=50, send_error=RPCError(None, "BALANCE_TOO_LOW"))
        guard = self.guard()
        first = await run_once([row()], "live", THRESHOLD, guard, lambda: FakeMarketplace(client))
        self.assertEqual(first[0].status, "failed")
        self.assertEqual(guard.spent_24h(), 0)

    async def test_guard_export_restore_keeps_dedupe(self):
        guard = self.guard()
        guard.mark(7, "gift-1", 50)
        restored = self.guard()
        restored.restore(guard.export())
        self.assertIsNotNone(restored.check(8, "gift-1", 50))
        self.assertEqual(restored.spent_24h(), 50)


if __name__ == "__main__":
    unittest.main()
