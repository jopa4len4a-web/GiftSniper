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

This application is read-only. It does not create invoices, purchase gifts, transfer Stars, change listings, or mutate Telegram accounts.

## Telegram API behavior

The resale endpoint is a user-only MTProto method. The Bot API alone cannot retrieve the complete collectible resale marketplace. The collector uses Telegram's `payments.getStarGifts` and `payments.getResaleStarGifts` methods. The account-link flow verifies ownership only; it never uploads the linked user's session. The Android helper stores the Telethon session locally on the owner's phone. Per-user marketplace collection is not yet routed through linked sessions; the current server collector continues to use the host's configured session.

The catalog contains all gift types returned by Telegram. Live resale rows exist only for gifts that Telegram reports as available for resale. Telegram may return incomplete/empty data, apply FloodWait, or change its API schema; the bot reports errors instead of fabricating prices.

## Environment

Required:
- `BOT_TOKEN`
- `ADMIN_ID`

For live Marketplace access:
- `TG_API_ID`
- `TG_API_HASH`
- `TG_SESSION_PATH=/app/data/telegram_userbot`

Optional:
- `DB_PATH=/app/data/giftsniper.db`
- `DEFAULT_THRESHOLD_PERCENT=10`
- `MARKET_SYNC_INTERVAL_SECONDS=300`

## Connect a personal Telegram account from Android

The account owner can verify and link their own Telegram account without sending login credentials to the bot:

1. Install **Termux** from its official F-Droid/GitHub distribution.
2. In Termux, install Python and Git: `pkg update && pkg install python git -y`.
3. Clone this repository and install dependencies: `git clone https://github.com/jopa4len4a-web/GiftSniper.git && cd GiftSniper && pip install -r requirements.txt`.
4. Run `python android_companion.py`.
5. Enter the Telegram API ID and API Hash from `my.telegram.org`, the bot username, and the one-time token from `/link`.
6. Enter the phone number and login code in the local Termux prompt. If Telegram asks for the 2-step verification password, enter it there.
7. The helper sends only `/link_confirm TOKEN` from the authorized account. The Telethon session stays under `~/.giftsniper/` on that phone.

Do not upload, send, or share the generated `.session` file. The bot stores only the Telegram account ID, username, and link status. Unlink with `/unlink`; this does not delete the local session.

**Important:** this link currently verifies account ownership. It does not yet make the BotHost process use that phone's local session for Marketplace collection. The existing server-side collector still uses the host session configured below.

## First-time setup on BotHost

1. Set all environment variables above in the BotHost project settings.
2. Rebuild the Docker image and start the container.
3. Open the container console and run:

   `python -m app.account_setup`

4. Complete authorization in that console. The phone number, login code and 2FA password are entered locally; the bot never asks for them in Telegram chat.
5. The session file is stored in `/app/data`. Keep that volume private and persistent. Never publish or send the `.session` file.
6. Open the bot and use `/market` for the first import, then enable monitoring from the menu.

Never send login codes, 2FA passwords, QR-login approvals, or `.session` files to the bot or BotHost.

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
- `/history` — alert history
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
