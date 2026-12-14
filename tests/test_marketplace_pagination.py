import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import marketplace


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.offsets = []

    async def __call__(self, request):
        self.offsets.append(request.offset)
        if not self.responses:
            raise AssertionError("Unexpected extra page request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeFloodWait(Exception):
    def __init__(self, seconds=0):
        self.seconds = seconds


class MarketplacePaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_follows_all_pages_until_empty_cursor(self):
        client = FakeClient([
            SimpleNamespace(gifts=["first"], next_offset="cursor-1"),
            SimpleNamespace(gifts=["second"], next_offset=""),
        ])

        with patch.object(marketplace.asyncio, "sleep", return_value=None):
            items, pages = await marketplace._fetch_resale_pages(client, 123)

        self.assertEqual(items, ["first", "second"])
        self.assertEqual(pages, 2)
        self.assertEqual(client.offsets, ["", "cursor-1"])

    async def test_repeated_cursor_fails_instead_of_accepting_partial_scan(self):
        client = FakeClient([
            SimpleNamespace(gifts=["first"], next_offset="cursor-1"),
            SimpleNamespace(gifts=["second"], next_offset="cursor-1"),
        ])

        with patch.object(marketplace.asyncio, "sleep", return_value=None):
            with self.assertRaises(marketplace.MarketplacePaginationError):
                await marketplace._fetch_resale_pages(client, 123)

    async def test_page_limit_fails_instead_of_accepting_partial_scan(self):
        client = FakeClient([
            SimpleNamespace(gifts=["first"], next_offset="cursor-1"),
        ])

        with patch.object(marketplace, "MAX_RESALE_PAGES", 1):
            with self.assertRaises(marketplace.MarketplacePaginationError):
                await marketplace._fetch_resale_pages(client, 123)

    async def test_flood_wait_retries_then_succeeds(self):
        client = FakeClient([
            FakeFloodWait(),
            SimpleNamespace(gifts=["first"], next_offset=""),
        ])

        with patch.object(marketplace, "FloodWaitError", FakeFloodWait):
            with patch.object(marketplace.asyncio, "sleep", return_value=None):
                response = await marketplace._call_with_flood_wait(
                    client, SimpleNamespace(offset=""), "test operation"
                )

        self.assertEqual(response.gifts, ["first"])
        self.assertEqual(len(client.offsets), 2)

    async def test_flood_wait_retry_limit_aborts(self):
        client = FakeClient([FakeFloodWait() for _ in range(4)])

        with patch.object(marketplace, "FloodWaitError", FakeFloodWait):
            with patch.object(marketplace.asyncio, "sleep", return_value=None):
                with self.assertRaises(RuntimeError):
                    await marketplace._call_with_flood_wait(
                        client, SimpleNamespace(offset=""), "test operation"
                    )

        self.assertEqual(len(client.offsets), 4)

    async def test_non_text_cursor_is_rejected(self):
        client = FakeClient([
            SimpleNamespace(gifts=["first"], next_offset=123),
        ])

        with self.assertRaises(marketplace.MarketplacePaginationError):
            await marketplace._fetch_resale_pages(client, 123)


if __name__ == "__main__":
    unittest.main()
