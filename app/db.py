from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import json

import aiosqlite


class Database:
    def __init__(self, path: str):
        self.path = path

    @asynccontextmanager
    async def connect(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            await db.execute("PRAGMA busy_timeout=5000")
            yield db

    async def init(self):
        async with self.connect() as db:
            await db.executescript("""
            CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model TEXT NOT NULL COLLATE NOCASE,
                background TEXT NOT NULL COLLATE NOCASE,
                symbol TEXT NOT NULL COLLATE NOCASE,
                price REAL NOT NULL CHECK(price > 0),
                url TEXT NOT NULL UNIQUE,
                source TEXT NOT NULL DEFAULT 'manual',
                active INTEGER NOT NULL DEFAULT 1,
                gift_id INTEGER,
                gift_num INTEGER,
                slug TEXT,
                market_key TEXT,
                last_seen_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_listing_group
              ON listings(model, background, symbol, active, price);
            CREATE INDEX IF NOT EXISTS idx_listing_source
              ON listings(source, active);
            CREATE TABLE IF NOT EXISTS gift_types (
                gift_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                base_price INTEGER NOT NULL DEFAULT 0,
                resale_count INTEGER NOT NULL DEFAULT 0,
                variants_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS access_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                granted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS access_usernames (
                username TEXT PRIMARY KEY COLLATE NOCASE,
                granted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS user_consents (
                user_id INTEGER NOT NULL,
                scope TEXT NOT NULL,
                version INTEGER NOT NULL,
                accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(user_id, scope, version)
            );
            CREATE TABLE IF NOT EXISTS account_link_tokens (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_account_link_tokens_user
              ON account_link_tokens(user_id);
            CREATE TABLE IF NOT EXISTS linked_accounts (
                user_id INTEGER PRIMARY KEY,
                telegram_user_id INTEGER NOT NULL,
                username TEXT,
                linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
                        CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id INTEGER NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY(user_id, key)
            );
            CREATE TABLE IF NOT EXISTS user_monitors (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS paper_purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                price REAL NOT NULL,
                reference_price REAL NOT NULL,
                discount_percent REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, listing_id),
                FOREIGN KEY(listing_id) REFERENCES listings(id)
            );
            CREATE TABLE IF NOT EXISTS purchase_watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                max_price REAL NOT NULL CHECK(max_price > 0),
                status TEXT NOT NULL DEFAULT 'watching',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, listing_id),
                FOREIGN KEY(listing_id) REFERENCES listings(id)
            );
            CREATE INDEX IF NOT EXISTS idx_purchase_watchlist_user
              ON purchase_watchlist(user_id, status, id DESC);
            CREATE INDEX IF NOT EXISTS idx_paper_user
              ON paper_purchases(user_id, id DESC);
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_id INTEGER NOT NULL,
                reference_floor REAL NOT NULL,
                discount_percent REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(listing_id),
                FOREIGN KEY(listing_id) REFERENCES listings(id)
            );
            CREATE TABLE IF NOT EXISTS user_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                reference_floor REAL NOT NULL,
                discount_percent REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, listing_id),
                FOREIGN KEY(listing_id) REFERENCES listings(id)
            );
            CREATE INDEX IF NOT EXISTS idx_user_alerts_user
              ON user_alerts(user_id, id DESC);
            CREATE TABLE IF NOT EXISTS scan_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listings_count INTEGER NOT NULL,
                groups_count INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """)
            # Safe additive migration for databases created by earlier versions.
            cur = await db.execute("PRAGMA table_info(listings)")
            columns = {row["name"] for row in await cur.fetchall()}
            migrations = {
                "gift_id": "INTEGER",
                "gift_num": "INTEGER",
                "slug": "TEXT",
                "market_key": "TEXT",
                "last_seen_at": "TEXT",
            }
            for name, declaration in migrations.items():
                if name not in columns:
                    await db.execute(f"ALTER TABLE listings ADD COLUMN {name} {declaration}")
            await db.commit()


    async def set_public_access(self, enabled: bool):
        await self.set_setting("public_access", "1" if enabled else "0")

    async def public_access_enabled(self) -> bool:
        return (await self.get_setting("public_access", "0")) == "1"

    async def grant_user(self, user_id: int, username: str | None = None):
        async with self.connect() as db:
            await db.execute("""
              INSERT INTO access_users(user_id,username) VALUES(?,?)
              ON CONFLICT(user_id) DO UPDATE SET username=excluded.username
            """, (int(user_id), username.lstrip("@") if username else None))
            if username:
                await db.execute(
                    "INSERT OR REPLACE INTO access_usernames(username) VALUES(?)",
                    (username.lstrip("@"),)
                )
            await db.commit()

    async def grant_username(self, username: str):
        normalized = username.strip().lstrip("@").lower()
        async with self.connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO access_usernames(username) VALUES(?)",
                (normalized,)
            )
            await db.commit()

    async def revoke_user(self, user_id: int):
        async with self.connect() as db:
            cur = await db.execute("DELETE FROM access_users WHERE user_id=?", (int(user_id),))
            await db.commit()
            return cur.rowcount > 0

    async def revoke_username(self, username: str):
        normalized = username.strip().lstrip("@").lower()
        async with self.connect() as db:
            cur = await db.execute(
                "DELETE FROM access_usernames WHERE username=?", (normalized,)
            )
            await db.commit()
            return cur.rowcount > 0

    async def has_access(self, user_id: int, username: str | None = None) -> bool:
        if await self.public_access_enabled():
            return True
        normalized = username.lstrip("@").lower() if username else ""
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT 1 FROM access_users WHERE user_id=?", (int(user_id),)
            )
            if await cur.fetchone():
                return True
            if normalized:
                cur = await db.execute(
                    "SELECT 1 FROM access_usernames WHERE username=?", (normalized,)
                )
                if await cur.fetchone():
                    return True
            return False

    async def access_list(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT user_id,username,granted_at FROM access_users ORDER BY granted_at DESC"
            )
            users = await cur.fetchall()
            cur = await db.execute(
                "SELECT username,granted_at FROM access_usernames ORDER BY granted_at DESC"
            )
            usernames = await cur.fetchall()
            return users, usernames

    async def add_listing(self, model, background, symbol, price, url, source="manual"):
        async with self.connect() as db:
            cur = await db.execute("""
                INSERT INTO listings(model,background,symbol,price,url,source,last_seen_at)
                VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)
                ON CONFLICT(url) DO UPDATE SET
                  model=excluded.model, background=excluded.background,
                  symbol=excluded.symbol, price=excluded.price,
                  source=excluded.source, active=1, updated_at=CURRENT_TIMESTAMP,
                  last_seen_at=CURRENT_TIMESTAMP
            """, (model.strip(), background.strip(), symbol.strip(),
                  float(price), url.strip(), source))
            await db.commit()
            return cur.rowcount > 0

    async def sync_market_snapshot(self, gift_types, listings):
        # An empty catalog is almost always an upstream/API failure. Refuse it
        # here as well as in the collector so no caller can erase a good snapshot.
        if not gift_types:
            raise ValueError(
                "Refusing to replace Marketplace snapshot with an empty catalog."
            )
        now = datetime.now(timezone.utc).isoformat()
        async with self.connect() as db:
            # Lock before touching the current snapshot. All deactivation,
            # inserts and sync metadata remain one atomic transaction.
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "UPDATE listings SET active=0, updated_at=CURRENT_TIMESTAMP "
                "WHERE source='telegram_mtproto' AND active=1"
            )
            await db.execute("DELETE FROM gift_types")
            for gift in gift_types:
                await db.execute("""
                    INSERT INTO gift_types(gift_id,title,base_price,resale_count,variants_json,updated_at)
                    VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)
                    ON CONFLICT(gift_id) DO UPDATE SET
                      title=excluded.title, base_price=excluded.base_price,
                      resale_count=excluded.resale_count,
                      variants_json=excluded.variants_json,
                      updated_at=CURRENT_TIMESTAMP
                """, (
                    gift["gift_id"], gift["title"], gift.get("base_price", 0),
                    gift.get("resale_count", 0),
                    json.dumps(gift.get("variants", []), ensure_ascii=False),
                ))
            for item in listings:
                await db.execute("""
                    INSERT INTO listings(
                      model,background,symbol,price,url,source,active,
                      gift_id,gift_num,slug,market_key,last_seen_at
                    ) VALUES(?,?,?,?,?,'telegram_mtproto',1,?,?,?,?,?)
                    ON CONFLICT(url) DO UPDATE SET
                      model=excluded.model, background=excluded.background,
                      symbol=excluded.symbol, price=excluded.price,
                      source='telegram_mtproto', active=1,
                      gift_id=excluded.gift_id, gift_num=excluded.gift_num,
                      slug=excluded.slug, market_key=excluded.market_key,
                      last_seen_at=excluded.last_seen_at,
                      updated_at=CURRENT_TIMESTAMP
                """, (
                    item["model"], item["background"], item["symbol"],
                    item["price"], item["url"], item["gift_id"],
                    item.get("gift_num"), item.get("slug"), item["market_key"], now,
                ))
            await db.execute("""
                INSERT INTO settings(key,value) VALUES('last_market_sync',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (now,))
            await db.commit()
        return len(listings)

    async def all_active(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM listings WHERE active=1 ORDER BY price ASC"
            )
            return await cur.fetchall()

    async def market_active(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM listings WHERE active=1 AND source='telegram_mtproto' ORDER BY price ASC"
            )
            return await cur.fetchall()

    async def market_listing_by_id(self, listing_id):
        """Return a stored Telegram Marketplace listing by its local ID, even if inactive."""
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM listings WHERE id=? AND source='telegram_mtproto'",
                (int(listing_id),)
            )
            return await cur.fetchone()

    async def market_overview(self):
        async with self.connect() as db:
            cur = await db.execute("""
              SELECT
                (SELECT COUNT(*) FROM gift_types) AS gift_types,
                (SELECT COUNT(*) FROM listings WHERE source='telegram_mtproto' AND active=1) AS market_listings,
                (SELECT COUNT(DISTINCT market_key) FROM listings
                   WHERE source='telegram_mtproto' AND active=1) AS variants,
                (SELECT value FROM settings WHERE key='last_market_sync') AS last_market_sync
            """)
            return await cur.fetchone()

    async def gift_type_list(self, limit=30):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM gift_types ORDER BY title COLLATE NOCASE LIMIT ?",
                (limit,)
            )
            return await cur.fetchall()

    async def deactivate(self, listing_id):
        async with self.connect() as db:
            cur = await db.execute(
                "UPDATE listings SET active=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (listing_id,)
            )
            await db.commit()
            return cur.rowcount > 0


    async def set_monitor(self, user_id, chat_id, enabled=True):
        async with self.connect() as db:
            await db.execute("""
                INSERT INTO user_monitors(user_id,chat_id,enabled)
                VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                  chat_id=excluded.chat_id, enabled=excluded.enabled,
                  updated_at=CURRENT_TIMESTAMP
            """, (int(user_id), int(chat_id), 1 if enabled else 0))
            await db.commit()

    async def enabled_monitors(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT user_id,chat_id FROM user_monitors WHERE enabled=1"
            )
            return await cur.fetchall()

    async def add_purchase_watch(self, user_id: int, listing_id: int, max_price: float):
        """Track a manual purchase target; this never initiates a Telegram payment."""
        price = float(max_price)
        if price <= 0 or price != price or price == float("inf"):
            raise ValueError("max_price must be a finite positive number")
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT id FROM listings WHERE id=? AND source='telegram_mtproto'",
                (int(listing_id),)
            )
            if await cur.fetchone() is None:
                return False
            await db.execute("""
                INSERT INTO purchase_watchlist(user_id,listing_id,max_price)
                VALUES(?,?,?)
                ON CONFLICT(user_id,listing_id) DO UPDATE SET
                    max_price=excluded.max_price,
                    status='watching',
                    updated_at=CURRENT_TIMESTAMP
            """, (int(user_id), int(listing_id), price))
            await db.commit()
            return True

    async def purchase_watchlist(self, user_id: int, limit: int = 50):
        async with self.connect() as db:
            cur = await db.execute("""
                SELECT w.id AS watch_id,w.max_price,w.status,w.created_at,
                       l.id AS listing_id,l.model,l.background,l.symbol,
                       l.price,l.url,l.slug,l.active
                FROM purchase_watchlist w
                JOIN listings l ON l.id=w.listing_id
                WHERE w.user_id=? AND w.status IN ('watching','ready')
                ORDER BY w.id DESC LIMIT ?
            """, (int(user_id), int(limit)))
            return await cur.fetchall()

    async def mark_purchase_watch_ready(
        self, user_id: int, watch_id: int, observed_price: float
    ):
        """Mark a target ready once, after a live Telegram price check."""
        price = float(observed_price)
        if price <= 0 or price != price or price == float("inf"):
            return False
        async with self.connect() as db:
            cur = await db.execute("""
                UPDATE purchase_watchlist
                SET status='ready', updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND user_id=? AND status='watching' AND max_price>=?
            """, (int(watch_id), int(user_id), price))
            await db.commit()
            return cur.rowcount == 1

    async def remove_purchase_watch(self, user_id: int, watch_id: int):
        async with self.connect() as db:
            cur = await db.execute("""
                DELETE FROM purchase_watchlist
                WHERE id=? AND user_id=?
            """, (int(watch_id), int(user_id)))
            await db.commit()
            return cur.rowcount == 1

    async def simulate_paper_purchase(self, user_id, listing_id, price, reference, discount):
        """Atomically debit a virtual-only balance; never contacts Telegram payments."""
        async with self.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            cur = await db.execute(
                "SELECT value FROM user_settings WHERE user_id=? AND key='paper_auto'",
                (int(user_id),)
            )
            auto = await cur.fetchone()
            cur = await db.execute(
                "SELECT value FROM user_settings WHERE user_id=? AND key='paper_balance'",
                (int(user_id),)
            )
            balance_row = await cur.fetchone()
            balance = float(balance_row["value"]) if balance_row else 0.0
            cost = float(price)
            if not auto or auto["value"] != "1" or cost <= 0 or balance < cost:
                await db.rollback()
                return None
            cur = await db.execute("""
                INSERT OR IGNORE INTO paper_purchases(
                    user_id,listing_id,price,reference_price,discount_percent
                ) VALUES(?,?,?,?,?)
            """, (int(user_id), int(listing_id), cost, float(reference), float(discount)))
            if cur.rowcount != 1:
                await db.rollback()
                return None
            remaining = balance - cost
            await db.execute("""
                INSERT INTO user_settings(user_id,key,value) VALUES(?,'paper_balance',?)
                ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value
            """, (int(user_id), str(remaining)))
            await db.commit()
            return {"price": cost, "balance": remaining}

    async def paper_history(self, user_id, limit=20):
        async with self.connect() as db:
            cur = await db.execute("""
                SELECT p.*,l.model,l.background,l.symbol,l.url
                FROM paper_purchases p
                JOIN listings l ON l.id=p.listing_id
                WHERE p.user_id=?
                ORDER BY p.id DESC LIMIT ?
            """, (int(user_id), int(limit)))
            return await cur.fetchall()

    async def set_user_setting(self, user_id, key, value):
        async with self.connect() as db:
            await db.execute("""
                INSERT INTO user_settings(user_id,key,value) VALUES(?,?,?)
                ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value
            """, (int(user_id), str(key), str(value)))
            await db.commit()

    async def get_user_setting(self, user_id, key, default):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT value FROM user_settings WHERE user_id=? AND key=?",
                (int(user_id), str(key))
            )
            row = await cur.fetchone()
            return row["value"] if row else str(default)

    async def history_for_user(self, user_id, limit=20):
        async with self.connect() as db:
            cur = await db.execute("""
                SELECT ua.*,l.model,l.background,l.symbol,l.price,l.url
                FROM user_alerts ua
                JOIN listings l ON l.id=ua.listing_id
                WHERE ua.user_id=?
                ORDER BY ua.id DESC LIMIT ?
            """, (int(user_id), int(limit)))
            return await cur.fetchall()

    async def set_setting(self, key, value):
        async with self.connect() as db:
            await db.execute("""
              INSERT INTO settings(key,value) VALUES(?,?)
              ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (key, str(value)))
            await db.commit()

    async def get_setting(self, key, default):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            )
            row = await cur.fetchone()
            return row["value"] if row else str(default)

    async def add_alert_once(self, listing_id, floor, discount):
        async with self.connect() as db:
            cur = await db.execute("""
              INSERT OR IGNORE INTO alerts(listing_id,reference_floor,discount_percent)
              VALUES(?,?,?)
            """, (listing_id, floor, discount))
            await db.commit()
            return cur.rowcount == 1

    async def add_user_alert_once(self, user_id, listing_id, floor, discount):
        """Notify once per meaningful price/reference change, not once per listing forever."""
        async with self.connect() as db:
            cur = await db.execute("""
                INSERT INTO user_alerts(
                    user_id,listing_id,reference_floor,discount_percent
                ) VALUES(?,?,?,?)
                ON CONFLICT(user_id,listing_id) DO UPDATE SET
                    reference_floor=excluded.reference_floor,
                    discount_percent=excluded.discount_percent,
                    created_at=CURRENT_TIMESTAMP
                WHERE
                    ROUND(user_alerts.reference_floor, 2) != ROUND(excluded.reference_floor, 2)
                    OR ROUND(user_alerts.discount_percent, 1) != ROUND(excluded.discount_percent, 1)
            """, (int(user_id), int(listing_id), float(floor), float(discount)))
            await db.commit()
            return cur.rowcount == 1

    async def history(self, limit=20):
        async with self.connect() as db:
            cur = await db.execute("""
              SELECT a.*,l.model,l.background,l.symbol,l.price,l.url
              FROM alerts a JOIN listings l ON l.id=a.listing_id
              ORDER BY a.id DESC LIMIT ?
            """, (limit,))
            return await cur.fetchall()

    async def stats(self):
        async with self.connect() as db:
            cur = await db.execute("""
              SELECT (SELECT COUNT(*) FROM listings WHERE active=1) AS listings,
                     (SELECT COUNT(*) FROM alerts) AS alerts,
                     (SELECT COUNT(*) FROM scan_runs) AS scans
            """)
            return await cur.fetchone()

    async def record_scan(self, listings_count, groups_count):
        async with self.connect() as db:
            await db.execute(
                "INSERT INTO scan_runs(listings_count,groups_count) VALUES(?,?)",
                (listings_count, groups_count)
            )
            await db.commit()

    async def has_user_consent(self, user_id: int, scope: str, version: int = 1) -> bool:
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT 1 FROM user_consents WHERE user_id=? AND scope=? AND version=?",
                (int(user_id), str(scope), int(version)),
            )
            return await cur.fetchone() is not None

    async def record_user_consent(self, user_id: int, scope: str, version: int = 1):
        async with self.connect() as db:
            await db.execute("""
                INSERT OR IGNORE INTO user_consents(user_id,scope,version)
                VALUES(?,?,?)
            """, (int(user_id), str(scope), int(version)))
            await db.commit()

    async def create_account_link_token(self, user_id: int, token: str, expires_at: int):
        async with self.connect() as db:
            await db.execute("DELETE FROM account_link_tokens WHERE user_id=?", (int(user_id),))
            await db.execute("DELETE FROM account_link_tokens WHERE expires_at<?", (int(expires_at) - 600,))
            await db.execute(
                "INSERT INTO account_link_tokens(token,user_id,expires_at) VALUES(?,?,?)",
                (token, int(user_id), int(expires_at)),
            )
            await db.commit()

    async def confirm_account_link(self, token: str, telegram_user_id: int, username: str | None):
        import time
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT user_id,expires_at FROM account_link_tokens WHERE token=?", (token,)
            )
            row = await cur.fetchone()
            if not row or int(row["expires_at"]) < int(time.time()):
                await db.execute("DELETE FROM account_link_tokens WHERE token=?", (token,))
                await db.commit()
                return None
            if int(row["user_id"]) != int(telegram_user_id):
                return None
            await db.execute(
                """INSERT INTO linked_accounts(user_id,telegram_user_id,username)
                   VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                   telegram_user_id=excluded.telegram_user_id,
                   username=excluded.username, linked_at=CURRENT_TIMESTAMP""",
                (int(row["user_id"]), int(telegram_user_id), username),
            )
            await db.execute("DELETE FROM account_link_tokens WHERE token=?", (token,))
            await db.commit()
            return int(row["user_id"])

    async def linked_account(self, user_id: int):
        async with self.connect() as db:
            cur = await db.execute("SELECT * FROM linked_accounts WHERE user_id=?", (int(user_id),))
            return await cur.fetchone()

    async def unlink_account(self, user_id: int):
        async with self.connect() as db:
            await db.execute("DELETE FROM linked_accounts WHERE user_id=?", (int(user_id),))
            await db.execute("DELETE FROM account_link_tokens WHERE user_id=?", (int(user_id),))
            await db.commit()
