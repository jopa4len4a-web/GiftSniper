"""Telegram message chunking helpers."""


def split_message(value: str, limit: int = 3900) -> list[str]:
    """Split text into Telegram-safe chunks without dropping long lines."""
    if limit < 16:
        raise ValueError("limit must be at least 16")
    if not value:
        return []

    chunks: list[str] = []
    current = ""

    def push(piece: str) -> None:
        nonlocal current
        if current:
            chunks.append(current)
        current = piece

    for line in value.splitlines() or [value]:
        # Preserve visual line breaks where possible.
        remaining = line
        while len(remaining) > limit:
            available = limit - (1 if current else 0)
            if available <= 0:
                push("")
                available = limit
            cut = remaining.rfind(" ", 0, available + 1)
            if cut <= 0:
                cut = available
            piece = remaining[:cut]
            if current:
                current += "\n" + piece
            else:
                current = piece
            push(current)
            remaining = remaining[cut:].lstrip()

        candidate = remaining if not current else current + "\n" + remaining
        if len(candidate) > limit:
            push(remaining)
        else:
            current = candidate

    if current:
        chunks.append(current)
    return chunks
