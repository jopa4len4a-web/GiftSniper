from collections import defaultdict

def group_key(row):
    return (row["model"].strip().casefold(),
            row["background"].strip().casefold(),
            row["symbol"].strip().casefold())

def analyze(listings, threshold_percent):
    """
    For each listing, compare it with the cheapest *other* listing in the
    exact same model/background/symbol group. A lone listing cannot be called
    a bargain because there is no independent comparison price.
    """
    groups = defaultdict(list)
    for row in listings:
        groups[group_key(row)].append(row)

    floors = {}
    deals = []
    for key, rows in groups.items():
        prices = sorted(float(row["price"]) for row in rows)
        floors[key] = prices[0]
        if len(rows) < 2:
            continue
        for row in rows:
            alternatives = [float(other["price"]) for other in rows if other["id"] != row["id"]]
            if not alternatives:
                continue
            reference = min(alternatives)
            price = float(row["price"])
            discount = (reference - price) / reference * 100 if reference else 0
            if discount >= threshold_percent:
                deals.append((row, reference, discount))
    return floors, deals
