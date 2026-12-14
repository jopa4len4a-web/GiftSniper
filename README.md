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
- Preserves the database and Telegram session in the persistent `/app/data` volume.

This application does not make real purchases, create invoices, transfer Stars, change listings, or mutate Telegram accounts. Its optional paper mode records simulated purchases against a virtual Stars balance only.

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
- `TG_SESSION_ENCRYPTION_KEY` — отдельный секрет: 64 hex-символа (32 байта), хранить только в защищённых переменных BotHost отдельно от `/app/data`.

Optional:
- `DB_PATH=/app/data/giftsniper.db`
- `DEFAULT_THRESHOLD_PERCENT=10`
- `MARKET_SYNC_INTERVAL_SECONDS=300`
- `TG_2FA_PASSWORD` — temporary only if the Telegram account has 2FA enabled and QR authorization requests the password. Remove it immediately after setup.

## Account linking

The optional `/link` flow only verifies that a Telegram account belongs to the requesting user. It does not upload a Telethon session and does not change the Marketplace data source. The read-only collector uses the single server session configured by `TG_SESSION_PATH`.

### First-time setup on BotHost (no interactive terminal input required)

1. Set `BOT_TOKEN`, `ADMIN_ID`, `TG_API_ID`, `TG_API_HASH` and a private 64-character hex `TG_SESSION_ENCRYPTION_KEY` in BotHost project settings.
2. Ensure `/app/data` is mounted to persistent storage. The default compose file maps it to `./data`.
3. Rebuild the Docker image and start the container so the new `qrcode` dependency is installed.
4. Open the container console and run exactly once:

   `python -m app.account_setup`

5. The console prints an ASCII QR code. On a second device, open the official Telegram app → Settings → Devices → Link Desktop Device, then scan the QR code shown in the BotHost console. Do not send or publish the QR code; it is a one-time login credential.
6. If Telegram asks for the account's 2-Step Verification password, temporarily add `TG_2FA_PASSWORD` in BotHost's protected environment settings, restart the one-time setup command, and remove that variable immediately after successful authorization. Do not paste the password into chat, source code, shell command history, or GitHub.
7. Confirm that the console reports the account is connected. The session is stored as AES-256-GCM encrypted data at `TG_SESSION_PATH.enc` inside persistent `/app/data`. Keep `TG_SESSION_ENCRYPTION_KEY` separate from the data volume. Losing the key makes the encrypted session unrecoverable.
8. Restart the main bot container. It should reuse the authorized session; do not run account setup on every restart.

If the QR expires, run the setup command again to generate a fresh one. If the session is already authorized, the command only reports the connected account and exits.

Never send login codes, 2FA passwords, QR login tokens, or `.session` files to the bot or another user. Keep the BotHost data volume private.

Monitoring preferences, notification history and virtual simulation balances are per-user. The Marketplace snapshot is shared.

## Commands

- `/start` — control panel
- `/account` — linked-account status
- `/link` — create a one-time account-link code
- `/unlink` — remove the link without deleting the local session
- `/market` — refresh the complete available resale catalog
- `/scan` — refresh Marketplace and calculate Floor/deviations
- `/floor` — show current Floor groups
- `/catalog` — list gift types discovered from Telegram
- `/threshold 10` — set minimum deviation percentage
- `/status` — service statistics
- `/history` — per-user alert history
- `/paper` — virtual balance and paper-mode status
- `/paper_budget 1000` — set a virtual Stars balance
- `/paper_auto on|off` — enable or disable simulated automatic buys (no real Stars are spent)
- `/paper_history` — simulated purchase history
- `/access` — list access grants (owner only)
- `/access_public on` / `/access_public off` — enable or disable public access (owner only)
- `/grant @username` — grant access to a Telegram username (owner only)
- `/revoke @username` — revoke a username grant (owner only)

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
