# GiftSniper

Telegram Gifts market monitor. This first version is a **read-only / dry-run monitor**:
- stores public listing snapshots;
- calculates Floor separately for each `model + background + symbol`;
- finds listings below the group Floor by a configurable percentage;
- prevents duplicate alerts;
- keeps scan history in SQLite;
- sends Telegram notifications.

It does not buy gifts, move Stars, request Telegram login codes, or collect credentials. Telegram does not provide a stable, documented public endpoint for every Marketplace view, so the market-data adapter is deliberately separated from the bot. Until a compliant source is configured, listings can be imported with `/add`.

## Run on BotHost / Docker

1. Create a Telegram bot with BotFather and copy its token.
2. Copy `.env.example` to `.env` and fill in `BOT_TOKEN` and your numeric Telegram user ID in `ADMIN_ID`.
3. Deploy with Docker Compose, or run locally:

```bash
pip install -r requirements.txt
python -m app
```

## Commands

- `/start` — control panel
- `/status` — monitor status and listing count
- `/threshold 10` — alert when a listing is at least 10% below its group Floor
- `/add model|background|symbol|price|url` — add a public listing snapshot
- `/scan` — calculate Floors and send new alerts
- `/history` — recent alerts

Example:
```
/add Onyx|Midnight|Star|850|https://t.me/nft
``

Floor is the minimum known active price in the local snapshot set for the exact attribute combination. It is not claimed to be the live global Telegram Marketplace Floor until a verified public data provider is connected.

## Environment

See `.env.example`. The database is stored in `data/giftsniper.db`; mount `./data` as a persistent volume.

## Project layout

- `app/bot.py` — Telegram interface and commands
- `app/db.py` — SQLite storage
- `app/market.py` — Floor calculation and deal detection
- `app/config.py` — environment settings

The next integration step is a verified, permitted read-only Marketplace data source. Do not paste Telegram login codes or 2FA passwords into this bot.
