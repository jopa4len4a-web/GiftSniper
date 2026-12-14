from collections import defaultdict


def group_key(row):
    """Keep Floors isolated by Telegram base gift type and all three traits.

    Supports both plain dictionaries (tests/imports) and sqlite3.Row objects
    returned by the live database layer.
    """
    try:
        gift_id = row["gift_id"]
    except (KeyError, IndexError, TypeError):
        gift_id = None
    return (
        int(gift_id) if gift_id is not None else None,
        str(row["model"]).strip().casefold(),
        str(row["background"]).strip().casefold(),
        str(row["symbol"]).strip().casefold(),
    )


def analyze(listings, threshold_percent):
    """
    Return the lowest observed price per exact variant and candidate listings
    priced below every other active listing in that variant.

    Sorting each group once keeps the comparison O(n log n), rather than
    rebuilding an alternatives list for every row (O(n²) for large groups).
    """
    groups = defaultdict(list)
    for row in listings:
        groups[group_key(row)].append(row)

    floors = {}
    deals = []
    for key, rows in groups.items():
        ordered = sorted(rows, key=lambda row: (float(row["price"]), int(row["id"])))
        floors[key] = float(ordered[0]["price"])
        if len(ordered) < 2:
            continue

        cheapest_id = int(ordered[0]["id"])
        cheapest_other_for_first = float(ordered[1]["price"])
        floor_price = float(ordered[0]["price"])

        for row in ordered:
            price = float(row["price"])
            reference = (
                cheapest_other_for_first
                if int(row["id"]) == cheapest_id
                else floor_price
            )
            discount = (reference - price) / reference * 100 if reference > 0 else 0
            if discount >= threshold_percent:
                deals.append((row, reference, discount))

    return floors, deals
