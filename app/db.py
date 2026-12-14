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
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_id INTEGER NOT NULL,
                reference_floor REAL NOT NULL,
                discount_percent REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(listing_id),
                FOREIGN KEY(listing_id) REFERENCES listings(id)
            );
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
        now = datetime.now(timezone.utc).isoformat()
        async with self.connect() as db:
            await db.execute(
                "UPDATE listings SET active=0, updated_at=CURRENT_TIMESTAMP "
                "WHERE source='telegram_mtproto' AND active=1"
            )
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
            await db.commit()
        return len(listings)

    async def all_active(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM listings WHERE active=1 ORDER BY price ASC"
            )
            return await cur.fetchall()

    async def market_overview(self):
        async with self.connect() as db:
            cur = await db.execute("""
              SELECT
                (SELECT COUNT(*) FROM gift_types) AS gift_types,
                (SELECT COUNT(*) FROM listings WHERE source='telegram_mtproto' AND active=1) AS market_listings,
                (SELECT COUNT(DISTINCT market_key) FROM listings
                   WHERE source='telegram_mtproto' AND active=1) AS variants,
                (SELECT MAX(last_seen_at) FROM listings
                   WHERE source='telegram_mtproto') AS last_market_sync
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
