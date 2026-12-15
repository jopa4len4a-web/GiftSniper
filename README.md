# GiftSniper

Telegram Gifts marketplace reader and price analytics bot.

## What it does

- Reads the Telegram collectible gift catalog through MTProto.
- Automatically iterates every gift type returned by Telegram.
- For gift types with resale availability, reads all pages of resale listings, sorted by Stars price.
- Extracts model, backdrop and pattern attributes from each collectible.
- Stores the current marketplace snapshot in SQLite.
- Calculates a separate Floor for each exact model + backdrop + pattern combination.
- Tracks price deviations, history and scan statistics.
- Runs periodic read-only refreshes and sends notifications.
- Can notify about the cheapest listing in each exact gift variant group.
- Preserves the database and Telegram session in the persistent `/app/data` volume.

This application is read-only and does not initiate payments or mutate Telegram accounts. Floor monitoring never spends Stars.

## Floor candidate logic

The internal Floor is the minimum observed resale price in each exact group:
gift type ID + model + background + symbol. The Floor monitor reports only
listing(s) whose current snapshot price equals that group's Floor. It does not
use an absolute Stars threshold. A listing above its group's Floor is never
reported as a Floor candidate.

The Floor value from Telegram's `payments.getUniqueStarGiftValueInfo` is a
separate estimate expressed in the smallest unit of a localized fiat currency,
not Stars; it is not compared directly with resale prices denominated in Stars.

## Telegram API behavior

The resale endpoint is a user-only MTProto method. The Bot API alone cannot retrieve the complete collectible resale marketplace. The collector uses Telegram's `payments.getStarGifts` and `payments.getResaleStarGifts` methods. The account-link flow verifies identity only and never uploads the linked user's session. The server collector uses one host-owned session configured with `TG_SESSION_PATH`; linked accounts are not used as data sources.

The catalog contains all gift types returned by Telegram. Live resale rows exist only for gifts that Telegram reports as available for resale. Telegram may return incomplete/empty data, apply FloodWait, or change its API schema; the bot reports errors instead of fabricating prices.

## Listing verification and public metadata

Before a price alert is sent, the bot re-queries each candidate with
`payments.getUniqueStarGift(slug)`. The alert is kept only if Telegram still
returns the same collectible slug with the same Stars resale price. If the
listing disappeared, changed price, or Telegram cannot verify it, the bot
does not send that alert. Verification requests are serialized because all
users share one server-side MTProto session.

Telegram's `payments.getStarGifts` returns the current base gift catalog and
base gift-type IDs; it is not an event stream for every newly created
collectible instance. `payments.getResaleStarGifts` returns collectible
instances currently listed for resale, including their slug, number,
attributes and resale price. The unique-gift object may also contain optional
`owner_id`, `owner_name` or `owner_address` fields, but these are not
guaranteed. `payments.getUniqueStarGift` resolves a known slug; it does not
provide a global directory of every user's gifts. The bot therefore reports
only metadata actually returned by Telegram and does not infer private owners
or crawl unrelated profiles.

## Environment

Required:
- `BOT_TOKEN`
- `ADMIN_ID`

For live Marketplace access:
- `TG_API_ID`
- `TG_API_HASH`
- `TG_SESSION_PATH=/app/data/telegram_userbot`
- `TG_SESSION_STRING` — temporary secret for the first launch; remove it from BotHost after the encrypted session is saved.
- `TG_SESSION_ENCRYPTION_KEY` — a separate permanent secret: 64 hex characters (32 bytes), stored in BotHost's protected environment panel separately from `/app/data`.

Optional:
- `DB_PATH=/app/data/giftsniper.db`
- `DEFAULT_THRESHOLD_PERCENT=15`
- `MARKET_SYNC_INTERVAL_SECONDS=300`

## Account linking

The optional `/link` flow only verifies that a Telegram account belongs to the requesting user. It does not upload a Telethon session and does not change the Marketplace data source. The read-only collector uses the single server session configured by `TG_SESSION_PATH`.

### First-time MTProto setup with Termux (no QR and no BotHost console)

1. Install Python in Termux: `pkg update && pkg install python`.
2. Install Telethon: `python -m pip install telethon`.
3. Download the local generator from this repository: `curl -L https://raw.githubusercontent.com/jopa4len4a-web/GiftSniper/main/tools/termux_session.py -o termux_session.py`.
4. Run it: `python termux_session.py`. Enter your own `TG_API_ID`, `TG_API_HASH` (from `my.telegram.org`) and phone number. The login code is entered locally in Termux; the script does not send it to the bot or save it.
5. If Telegram requires a 2FA password, the generator stops without asking for it. Accounts with 2FA are not supported.
6. In BotHost's protected environment-variable panel, set `TG_API_ID`, `TG_API_HASH`, `TG_SESSION_STRING` (the generated value) and `TG_SESSION_ENCRYPTION_KEY`. Generate the encryption key locally with `python -c "import secrets; print(secrets.token_hex(32))"`. Also set the normal bot variables.
7. Ensure `/app/data` is persistent, then restart the bot. On its first successful MTProto connection, GiftSniper encrypts the session into `TG_SESSION_PATH.enc`.
8. After confirming the bot connects successfully, remove `TG_SESSION_STRING` from BotHost's environment panel and restart once more. Keep `TG_SESSION_ENCRYPTION_KEY` permanently; without it the encrypted session cannot be opened.

The StringSession is a bearer credential: anyone who obtains it may be able to access the Telegram account. Never paste it into this chat, send it to a bot, commit it to Git, or include it in logs. The collector is read-only and does not execute purchases or transfer Stars. The server uses one owner-configured session; the optional `/link` flow does not turn every linked user's account into a separate data source.

Monitoring preferences and notification history are per-user. The Marketplace snapshot is shared.
The manual purchase watchlist is also per-user. A candidate is rechecked through
`payments.getUniqueStarGift` before it is added; the saved maximum price is a
target for manual follow-up. The bot does not execute purchases or payment
requests. The `/balance` command explains that the ordinary Bot API cannot read a user's personal Telegram Stars balance.

## Commands

- `/start` — control panel
- `/account` — linked-account status
- `/link` — create a one-time account-link code
- `/unlink` — remove the link without deleting the local session
- `/market` — refresh the complete available resale catalog
- `/scan` — refresh Marketplace and calculate Floor/deviations
- `/floor` — show current Floor groups
- `/catalog` — list gift types discovered from Telegram
- `/threshold 10` — set minimum deviation percentage for analytics
- `/autobuy monitor` — enable read-only notifications for new lowest-price listings
- `/autobuy off` — disable Floor notifications
- `/status` — service statistics
- `/history` — per-user alert history
- `/queue` — personal manual purchase watchlist; adding a lot rechecks its live Telegram price
- `/balance` — explains why the personal Stars balance is unavailable through Bot API
- `/access` — list access grants (owner only)
- `/access_public on` / `/access_public off` — enable or disable public access (owner only)
- `/grant @username` — grant access to a Telegram username (owner only)
- `/revoke @username` — revoke a Telegram username grant (owner only)

## Access management

By default, the bot is private: only `ADMIN_ID` can use it. The owner can:

- Open access to everyone with `/access_public on`.
- Close public access with `/access_public off`; individually granted users retain access.
- Grant a specific username with `/grant @username`.
- Revoke a grant with `/revoke @username`.
- Review current access rules with `/access`.

Username grants are checked against the Telegram username on each interaction. If a person changes their username, the owner must update the grant. Access-management commands remain owner-only even while public access is enabled. Access rules are stored in SQLite and survive container restarts.

## Data model

A market variant is grouped by:
- gift type ID
- model
- backdrop
- pattern

The public display labels are model / background / symbol. A Floor is calculated only from currently collected resale listings in the same exact group. If there are no listings for a group, no Floor is shown.

## Development

```bash
pip install -r requirements.txt
python -m compileall -q app tests
python -m unittest discover -s tests -v
```

GitHub Actions runs compilation and regression tests on every push and pull request.
