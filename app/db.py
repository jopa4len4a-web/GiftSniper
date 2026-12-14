from contextlib import asynccontextmanager
from pathlib import Path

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
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_listing_group
              ON listings(model, background, symbol, active, price);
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
            await db.commit()

    async def add_listing(self, model, background, symbol, price, url, source="manual"):
        async with self.connect() as db:
            cur = await db.execute("""
                INSERT INTO listings(model,background,symbol,price,url,source)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(url) DO UPDATE SET
                  model=excluded.model, background=excluded.background,
                  symbol=excluded.symbol, price=excluded.price,
                  source=excluded.source, active=1, updated_at=CURRENT_TIMESTAMP
            """, (model.strip(), background.strip(), symbol.strip(),
                  float(price), url.strip(), source))
            await db.commit()
            return cur.rowcount > 0

    async def all_active(self):
        async with self.connect() as db:
            cur = await db.execute(
                "SELECT * FROM listings WHERE active=1 ORDER BY price ASC"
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
