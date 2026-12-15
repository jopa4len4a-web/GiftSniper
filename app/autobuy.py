"""Floor-threshold autobuy of resale gifts through the Marketplace Telethon client.

A listing is a purchase candidate when its Stars price is strictly below
FLOOR_THRESHOLD. Every purchase is guarded by a per-gift_id lock and cooldown,
a per-listing dedupe, a rolling 24h spending cap, a live re-verification of the
listing and a check of the payment form total before any Stars are spent.
"""
import asyncio
import json
import logging
import time
from contextlib import suppress
from dataclasses import dataclass

from telethon import functions
from telethon.errors import FloodWaitError, RPCError
from telethon.tl import types

from app.marketplace import TelegramMarketplace, _matches_live_listing

log = logging.getLogger("giftsniper.autobuy")

NET_TIMEOUT = 20
DAY = 86400
# Outcome of the request is unknown after these: the payment may have gone through.
_UNCERTAIN = (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)


@dataclass
class BuyOutcome:
    status: str  # dry | bought | unknown | failed | stale | skipped
    gift_id: int | None
    slug: str
    price: float
    detail: str = ""


def _field(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def select_candidates(rows, threshold) -> list[dict]:
    """Listings with 0 < price < threshold, cheapest first. threshold <= 0 disables."""
    try:
        limit = float(threshold)
    except (TypeError, ValueError):
        return []
    if not limit > 0:
        return []
    result = []
    for row in rows:
        slug = str(_field(row, "slug", "") or "").strip()
        try:
            price = float(_field(row, "price", 0))
        except (TypeError, ValueError):
            continue
        if not slug or not 0 < price < limit:
            continue
        gift_id = _field(row, "gift_id")
        result.append({
            "id": _field(row, "id"),
            "gift_id": int(gift_id) if gift_id is not None else None,
            "slug": slug,
            "price": price,
            "url": _field(row, "url", ""),
        })
    result.sort(key=lambda item: item["price"])
    return result


class BuyGuard:
    """Per-gift_id lock/cooldown, per-listing dedupe and rolling 24h spend cap."""

    def __init__(self, cooldown: float = 60, daily_limit: float = 1000, clock=time.time):
        self.cooldown = float(cooldown)
        self.daily_limit = float(daily_limit)
        self._clock = clock
        self._locks: dict = {}
        self._gift_until: dict = {}
        self._slugs: dict[str, float] = {}
        self._spend: list[tuple[float, float]] = []
        self.dry_seen: set[str] = set()

    def lock_for(self, gift_id) -> asyncio.Lock:
        return self._locks.setdefault(gift_id, asyncio.Lock())

    def spent_24h(self) -> float:
        cutoff = self._clock() - DAY
        self._spend = [item for item in self._spend if item[0] >= cutoff]
        return sum(amount for _ts, amount in self._spend)

    def check(self, gift_id, slug: str, price: float) -> str | None:
        now = self._clock()
        if now - self._slugs.get(slug, -DAY * 2) < DAY:
            return "по этому лоту уже была попытка покупки"
        if now < self._gift_until.get(gift_id, 0):
            return "cooldown по gift_id"
        if self.daily_limit <= 0:
            return "AUTOBUY_DAILY_LIMIT=0: покупки запрещены"
        if self.spent_24h() + price > self.daily_limit:
            return "превышен суточный лимит Stars"
        return None

    def mark(self, gift_id, slug: str, price: float) -> None:
        now = self._clock()
        self._slugs[slug] = now
        self._gift_until[gift_id] = now + self.cooldown
        self._spend.append((now, float(price)))

    def release(self, slug: str, price: float) -> None:
        """Undo mark() after a definite (server-side) rejection; cooldown stays."""
        self._slugs.pop(slug, None)
        for index in range(len(self._spend) - 1, -1, -1):
            if self._spend[index][1] == float(price):
                del self._spend[index]
                break

    def export(self) -> str:
        self.spent_24h()
        return json.dumps({"slugs": self._slugs, "spend": self._spend})

    def restore(self, raw: str) -> None:
        try:
            data = json.loads(raw or "{}")
            slugs = {str(k): float(v) for k, v in dict(data.get("slugs", {})).items()}
            spend = [(float(ts), float(amount)) for ts, amount in data.get("spend", [])]
        except (TypeError, ValueError, AttributeError):
            return
        self._slugs.update(slugs)
        self._spend.extend(spend)


def _resale_invoice(slug: str):
    cls = getattr(types, "InputInvoiceStarGiftResale", None)
    if cls is None:
        raise RuntimeError("Установленный Telethon не поддерживает покупку resale-подарков; обнови Telethon.")
    try:
        return cls(slug=slug, to_id=types.InputPeerSelf())
    except TypeError as exc:
        raise RuntimeError("Telethon слишком старый для покупки resale-подарков; обнови Telethon.") from exc


def _form_total(form) -> float | None:
    prices = getattr(getattr(form, "invoice", None), "prices", None)
    if not prices:
        return None
    try:
        return float(sum(int(item.amount) for item in prices))
    except (TypeError, ValueError, AttributeError):
        return None


async def _call(client, request):
    return await asyncio.wait_for(client(request), NET_TIMEOUT)


async def _value_info(client, slug: str) -> str:
    """Best-effort market context (floor/average/listed count); never blocks a purchase."""
    try:
        info = await _call(client, functions.payments.GetUniqueStarGiftValueInfoRequest(slug=slug))
        return (
            f"floor={getattr(info, 'floor_price', None)} "
            f"avg={getattr(info, 'average_price', None)} "
            f"listed={getattr(info, 'listed_count', None)} "
            f"({getattr(info, 'currency', '?')})"
        )
    except Exception:
        return ""


async def _buy_one(client, cand: dict, threshold: float, guard: BuyGuard) -> BuyOutcome:
    slug, price, gift_id = cand["slug"], cand["price"], cand["gift_id"]

    def out(status: str, detail: str = "") -> BuyOutcome:
        return BuyOutcome(status, gift_id, slug, price, detail)

    try:
        live = await _call(client, functions.payments.GetUniqueStarGiftRequest(slug=slug))
        if not _matches_live_listing(cand, live):
            return out("stale", "лот снят или цена изменилась")
        info = await _value_info(client, slug)
        invoice = _resale_invoice(slug)
        form = await _call(client, functions.payments.GetPaymentFormRequest(invoice=invoice))
        total = _form_total(form)
        if total is None:
            return out("failed", "не удалось определить сумму в платёжной форме")
        if total > price + 1e-6 or total >= threshold:
            return out("failed", f"сумма в форме {total:g} выше ожидаемой")
    except FloodWaitError as exc:
        return out("failed", f"FloodWait {exc.seconds} с")
    except Exception as exc:
        return out("failed", type(exc).__name__)

    # Mark BEFORE paying: a timeout after this point must never lead to a second purchase.
    guard.mark(gift_id, slug, price)
    try:
        await _call(client, functions.payments.SendStarsFormRequest(form_id=form.form_id, invoice=invoice))
    except FloodWaitError as exc:
        guard.release(slug, price)
        return out("failed", f"FloodWait {exc.seconds} с")
    except RPCError as exc:
        guard.release(slug, price)
        return out("failed", type(exc).__name__)
    except _UNCERTAIN:
        return out("unknown", "ответ не получен — проверь аккаунт вручную")
    log.info("autobuy purchased gift_id=%s slug=%s price=%s", gift_id, slug, price)
    return out("bought", info)


async def run_once(rows, mode: str, threshold: float, guard: BuyGuard,
                   marketplace_factory=TelegramMarketplace,
                   max_per_cycle: int = 1) -> list[BuyOutcome]:
    """One autobuy pass. mode: 'dry' reports only, 'live' pays."""
    if mode not in ("dry", "live"):
        return []
    candidates = select_candidates(rows, threshold)
    outcomes: list[BuyOutcome] = []
    if not candidates:
        return outcomes

    if mode == "dry":
        for cand in candidates:
            if cand["slug"] in guard.dry_seen:
                continue
            guard.dry_seen.add(cand["slug"])
            outcomes.append(BuyOutcome(
                "dry", cand["gift_id"], cand["slug"], cand["price"],
                f"цена {cand['price']:g} < порога {float(threshold):g}",
            ))
        return outcomes

    marketplace = None
    bought = 0
    try:
        for cand in candidates:
            if bought >= max_per_cycle:
                break
            async with guard.lock_for(cand["gift_id"]):
                reason = guard.check(cand["gift_id"], cand["slug"], cand["price"])
                if reason:
                    outcomes.append(BuyOutcome("skipped", cand["gift_id"], cand["slug"], cand["price"], reason))
                    continue
                if marketplace is None:
                    marketplace = marketplace_factory()
                    await asyncio.wait_for(marketplace.connect(), NET_TIMEOUT)
                outcome = await _buy_one(marketplace.client, cand, float(threshold), guard)
            outcomes.append(outcome)
            if outcome.status in ("bought", "unknown"):
                bought += 1
    finally:
        if marketplace is not None:
            with suppress(Exception):
                await marketplace.disconnect()
    return outcomes
