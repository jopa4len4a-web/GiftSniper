"""Read-only monitor for the cheapest listing in each exact gift variant.

The project's Floor is the lowest observed Stars listing in a group
(gift type + model + background + symbol). This module reports only listings
at that Floor; it never creates invoices or sends Stars payment requests.
"""
from dataclasses import dataclass

from app.market import group_key


@dataclass(frozen=True)
class FloorCandidate:
    status: str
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


def select_candidates(rows) -> list[dict]:
    """Return only the lowest-priced listing(s) in each exact variant group."""
    groups: dict[tuple, list] = {}
    for row in rows:
        try:
            price = float(_field(row, "price", 0))
        except (TypeError, ValueError):
            continue
        slug = str(_field(row, "slug", "") or "").strip()
        if not slug or price <= 0:
            continue
        groups.setdefault(group_key(row), []).append(row)

    result = []
    for group_rows in groups.values():
        floor_price = min(float(_field(row, "price", 0)) for row in group_rows)
        for row in group_rows:
            price = float(_field(row, "price", 0))
            if price != floor_price:
                continue
            gift_id = _field(row, "gift_id")
            result.append({
                "id": _field(row, "id"),
                "gift_id": int(gift_id) if gift_id is not None else None,
                "slug": str(_field(row, "slug", "")).strip(),
                "price": price,
                "url": _field(row, "url", ""),
                "floor": floor_price,
            })
    result.sort(key=lambda item: (item["price"], item["slug"]))
    return result


def run_once(rows, mode: str, seen: set[str] | None = None) -> list[FloorCandidate]:
    """Report new current-Floor listings. No purchase mode exists."""
    if mode != "monitor":
        return []
    seen = seen if seen is not None else set()
    outcomes = []
    for candidate in select_candidates(rows):
        slug = candidate["slug"]
        seen_key = f"{slug}:{candidate['price']:g}"
        if seen_key in seen:
            continue
        seen.add(seen_key)
        outcomes.append(FloorCandidate(
            "floor",
            candidate["gift_id"],
            slug,
            candidate["price"],
            f"текущий Floor группы: {candidate['floor']:g} Stars",
        ))
    return outcomes
