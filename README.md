# GiftSniper

Telegram Gifts market-monitoring bot. Current build is **read-only / dry-run**:
- Telegram control panel with start/stop, scan, Floor, statistics and history;
- exact grouping by model + background + symbol;
- configurable discount threshold;
- SQLite persistence and Docker deployment;
- manual public-listing snapshots with duplicate URL updates;
- periodic scanning of the local dataset.

## Important limits

This build does not buy gifts, transfer Stars, log into user accounts, or ask for Telegram login codes / 2FA passwords. It does not collect private profile data or track private users.

There is no verified live Marketplace feed wired in yet. Telegram's public Bot API does not expose a complete Marketplace listings feed, so this version does not pretend manual snapshots are live marketplace data. A read-only adapter can be added when a permitted and reliable source is confirmed.

The calculated group Floor is the lowest price currently stored for the exact attribute combination. Potential deals compare each listing against the cheapest *other* listing in that same group. One listing alone is never labelled a deal.

## Setup

1. Create a bot using BotFather.
2. Copy `.env.example` to `.env`.
3. Set `BOT_TOKEN` and your numeric Telegram `ADMIN_ID`.
4. Deploy with Docker Compose or run locally:

```bash
pip install -r requirements.txt
python -m app
```

For BotHost, deploy the repository as a Docker project and keep `/app/data` on a persistent volume.

## Commands

- `/start` — control panel
- `/status` — status and counters
- `/threshold 10` — alert threshold in percent
- `/add model|background|symbol|price|url` — add/update a listing snapshot
- `/list` — list active snapshots with IDs
- `/remove ID` — deactivate a snapshot
- `/scan` — scan now
- `/history` — alert history

Example:
```
/add Onyx|Midnight|Star|850|https://t.me/example
```

Database: `data/giftsniper.db`. Mount this directory persistently to avoid losing data on redeploy.
