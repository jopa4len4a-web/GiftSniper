import asyncio
import math
from dataclasses import dataclass
from typing import Any

import os

from telethon import TelegramClient, functions
from telethon.errors import FloodWaitError

from app.config import config
from app.session_store import encrypted_session_path, load_session, save_session


MAX_RESALE_PAGES = 500
MAX_FLOOD_WAIT_RETRIES = 3
MAX_FLOOD_WAIT_SECONDS = 120


class MarketplacePaginationError(RuntimeError):
    """The resale listing cursor did not terminate safely."""


async def _call_with_flood_wait(client, request, operation: str):
    """Retry transient Telegram FloodWait responses a bounded number of times."""
    retries = 0
    while True:
        try:
            return await client(request)
        except FloodWaitError as exc:
            retries += 1
            if retries > MAX_FLOOD_WAIT_RETRIES:
                raise RuntimeError(
                    f"Telegram FloodWait limit exceeded during {operation}."
                ) from exc
            wait_seconds = int(exc.seconds) + 1
            if wait_seconds > MAX_FLOOD_WAIT_SECONDS:
                raise RuntimeError(
                    f"Telegram requested a {wait_seconds}s FloodWait during {operation}; "
                    "scan aborted to preserve the previous snapshot."
                ) from exc
            await asyncio.sleep(wait_seconds)


@dataclass
class MarketSyncResult:
    gift_types: int
    listings: list[dict[str, Any]]
    pages: int
    catalog: list[dict[str, Any]]


def _attribute_names(gift) -> tuple[str, str, str]:
    model = background = symbol = "Unknown"
    for attr in getattr(gift, "attributes", []) or []:
        kind = type(attr).__name__.lower()
        name = str(getattr(attr, "name", "") or "").strip() or "Unknown"
        if "model" in kind:
            model = name
        elif "backdrop" in kind:
            background = name
        elif "pattern" in kind:
            symbol = name
    return model, background, symbol


def _stars_price(gift) -> float | None:
    amounts = getattr(gift, "resell_amount", None) or []
    if not amounts:
        return None
    amount = amounts[0]
    value = getattr(amount, "amount", None)
    if value is None:
        value = getattr(amount, "stars", None)
    if value is None:
        return None
    nanos = getattr(amount, "nanos", 0) or 0
    try:
        price = float(value) + float(nanos) / 1_000_000_000
    except (TypeError, ValueError, OverflowError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def _gift_title(gift) -> str:
    title = getattr(gift, "title", None)
    if title:
        return str(title)
    sticker = getattr(gift, "sticker", None)
    alt = getattr(sticker, "alt", None)
    return str(alt or f"Gift {getattr(gift, 'id', 'unknown')}")





def _live_listing_price(expected_slug: str, response) -> float | None:
    """Return Telegram's current resale price only for the exact requested slug."""
    gift = getattr(response, "gift", None)
    if gift is None:
        return None
    expected_slug = str(expected_slug or "").strip()
    current_slug = str(getattr(gift, "slug", "") or "").strip()
    if not expected_slug or current_slug != expected_slug:
        return None
    return _stars_price(gift)


def _matches_live_listing(listing, response) -> bool:
    """Return true only when Telegram still exposes this slug at the same Stars price."""
    current_price = _live_listing_price(listing.get("slug"), response)
    if current_price is None:
        return False
    try:
        return math.isclose(
            float(current_price), float(listing["price"]),
            rel_tol=0.0, abs_tol=0.000001,
        )
    except (KeyError, TypeError, ValueError):
        return False




async def _fetch_resale_pages(client, gift_id: int):
    """Fetch every resale page or fail; never report a truncated scan as complete."""
    items = []
    pages = 0
    offset = ""
    seen_offsets = {offset}
    while True:
        request = functions.payments.GetResaleStarGiftsRequest(
            gift_id=gift_id,
            offset=offset,
            limit=100,
            sort_by_price=True,
            stars_only=True,
            attributes_hash=0 if not offset else None,
        )
        response = await _call_with_flood_wait(
            client, request, f"resale pagination for gift {gift_id}"
        )

        pages += 1
        items.extend(getattr(response, "gifts", []) or [])
        next_offset = getattr(response, "next_offset", None)
        if not next_offset:
            return items, pages
        if not isinstance(next_offset, str):
            raise MarketplacePaginationError(
                f"Telegram returned a non-text pagination cursor for gift {gift_id}."
            )
        if next_offset in seen_offsets:
            raise MarketplacePaginationError(
                f"Telegram repeated a pagination cursor for gift {gift_id}; "
                "the snapshot was not committed."
            )
        if pages >= MAX_RESALE_PAGES:
            raise MarketplacePaginationError(
                f"Gift {gift_id} exceeded the {MAX_RESALE_PAGES}-page safety limit."
            )
        seen_offsets.add(next_offset)
        offset = next_offset
        await asyncio.sleep(0.15)


class TelegramMarketplace:
    """Read-only MTProto marketplace collector. No payment or mutation methods."""

    def __init__(self):
        if not config.tg_api_id or not config.tg_api_hash:
            raise RuntimeError("Не заданы TG_API_ID и TG_API_HASH.")
        self.client = TelegramClient(
            load_session(), config.tg_api_id, config.tg_api_hash
        )

    async def connect(self):
        await self.client.connect()
        try:
            if not await self.client.is_user_authorized():
                raise RuntimeError(
                    "MTProto-сессия не авторизована. Проверь TG_SESSION_STRING "
                    "или создай новую сессию в Termux."
                )

            # On first boot, move the bootstrap StringSession into the
            # encrypted persistent file. The environment value is no longer
            # needed by this running process after this succeeds.
            if os.getenv("TG_SESSION_STRING"):
                save_session(self.client.session)
                os.environ.pop("TG_SESSION_STRING", None)
        except Exception:
            await self.client.disconnect()
            raise

    async def disconnect(self):
        if self.client.is_connected():
            await self.client.disconnect()

    async def collect(self) -> MarketSyncResult:
        await self.connect()
        listings: list[dict[str, Any]] = []
        gift_types: list[dict[str, Any]] = []
        pages = 0
        try:
            catalog = await _call_with_flood_wait(
                self.client,
                functions.payments.GetStarGiftsRequest(hash=0),
                "gift catalog retrieval",
            )
            base_gifts = getattr(catalog, "gifts", []) or []

            for base in base_gifts:
                gift_id = int(getattr(base, "id", 0) or 0)
                if not gift_id:
                    continue
                resale_count = int(getattr(base, "availability_resale", 0) or 0)
                gift_types.append({
                    "gift_id": gift_id,
                    "title": _gift_title(base),
                    "base_price": int(getattr(base, "stars", 0) or 0),
                    "resale_count": resale_count,
                    "variants": [],
                })
                if resale_count <= 0:
                    continue

                page_items, page_count = await _fetch_resale_pages(
                    self.client, gift_id
                )
                pages += page_count
                for item in page_items:
                    slug = str(getattr(item, "slug", "") or "").strip()
                    price = _stars_price(item)
                    if not slug or price is None or price <= 0:
                        continue
                    model, background, symbol = _attribute_names(item)
                    market_key = "|".join(
                        (str(gift_id), model.casefold(),
                         background.casefold(), symbol.casefold())
                    )
                    listings.append({
                        "gift_id": gift_id,
                        "gift_num": getattr(item, "num", None),
                        "slug": slug,
                        "model": model,
                        "background": background,
                        "symbol": symbol,
                        "price": price,
                        "url": f"https://t.me/nft/{slug}",
                        "market_key": market_key,
                    })

            by_id = {item["gift_id"]: item for item in gift_types}
            variants: dict[int, set[str]] = {}
            for row in listings:
                variants.setdefault(row["gift_id"], set()).add(
                    " / ".join((row["model"], row["background"], row["symbol"]))
                )
            for gift_id, values in variants.items():
                by_id[gift_id]["variants"] = sorted(values)

            return MarketSyncResult(
                gift_types=len(gift_types), listings=listings, pages=pages,
                catalog=gift_types
            )
        finally:
            await self.disconnect()


    async def fetch_current_listing_price(self, slug: str) -> float | None:
        """
        Read the current resale price for one exact collectible slug.

        Returns None when Telegram no longer exposes that slug as a resale
        listing. API/network errors are propagated so callers can distinguish
        an unavailable listing from a failed verification.
        """
        slug = str(slug or "").strip()
        if not slug:
            return None
        await self.connect()
        try:
            response = await _call_with_flood_wait(
                self.client,
                functions.payments.GetUniqueStarGiftRequest(slug=slug),
                f"current price lookup for {slug}",
            )
            return _live_listing_price(slug, response)
        finally:
            await self.disconnect()

    async def verify_listings_current(self, listings) -> set[int]:
        """Recheck candidate resale slugs against Telegram immediately before alerting."""
        await self.connect()
        verified: set[int] = set()
        try:
            for listing in listings:
                slug = str(listing.get("slug") or "").strip()
                listing_id = listing.get("id")
                if not slug or listing_id is None:
                    continue
                try:
                    response = await _call_with_flood_wait(
                        self.client,
                        functions.payments.GetUniqueStarGiftRequest(slug=slug),
                        f"verification of listing {listing_id}",
                    )
                    if _matches_live_listing(listing, response):
                        verified.add(int(listing_id))
                except Exception:
                    # Fail closed: API errors and excessive FloodWaits never
                    # become stale alerts and never trap the verifier forever.
                    pass
                await asyncio.sleep(0.1)
            return verified
        finally:
            await self.disconnect()
