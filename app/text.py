"""Telegram message chunking helpers."""


def split_message(value: str, limit: int = 3900) -> list[str]:
    """Split text into Telegram-safe chunks without dropping long lines."""
    if limit < 16:
        raise ValueError("limit must be at least 16")
    if not value:
        return []

    chunks: list[str] = []
    current = ""

    for line in value.splitlines() or [value]:
        remaining = line
        while remaining:
            if not current:
                if len(remaining) <= limit:
                    current = remaining
                    remaining = ""
                else:
                    cut = remaining.rfind(" ", 0, limit + 1)
                    if cut <= 0:
                        cut = limit
                    chunks.append(remaining[:cut])
                    remaining = remaining[cut:].lstrip()
            elif len(current) + 1 + len(remaining) <= limit:
                current += "\\n" + remaining
                remaining = ""
            else:
                chunks.append(current)
                current = ""

    if current:
        chunks.append(current)
    return chunks
