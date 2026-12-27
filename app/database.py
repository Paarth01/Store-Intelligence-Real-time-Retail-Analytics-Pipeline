"""
Database module for Store Intelligence API.

Manages SQLite connection, table creation, and POS data loading via aiosqlite.
"""

import csv
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator

import aiosqlite

logger = logging.getLogger(__name__)

POS_CSV_PATH = Path("data/pos_transactions.csv")


def _db_path() -> str:
    """Return the filesystem path to the SQLite database file (read from env each call)."""
    url = os.getenv("DATABASE_URL", "sqlite:///./data/store_intelligence.db")
    return url.replace("sqlite:///", "")


async def get_db() -> AsyncGenerator[aiosqlite.Connection, None]:
    """
    Async context manager that yields a database connection.

    Enables row_factory so rows can be accessed as dicts.
    """
    async with aiosqlite.connect(_db_path()) as conn:
        conn.row_factory = aiosqlite.Row
        yield conn


async def create_tables() -> None:
    """
    Create all required database tables if they do not already exist.

    Tables: events, pos_transactions.
    """
    async with aiosqlite.connect(_db_path()) as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id      TEXT PRIMARY KEY,
                store_id      TEXT NOT NULL,
                camera_id     TEXT NOT NULL,
                visitor_id    TEXT NOT NULL,
                event_type    TEXT NOT NULL,
                timestamp     TEXT NOT NULL,
                zone_id       TEXT,
                dwell_ms      INTEGER DEFAULT 0,
                is_staff      INTEGER DEFAULT 0,
                confidence    REAL DEFAULT 1.0,
                queue_depth   INTEGER,
                sku_zone      TEXT,
                session_seq   INTEGER DEFAULT 0,
                ingested_at   TEXT NOT NULL
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_store_ts ON events (store_id, timestamp)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_visitor ON events (visitor_id)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_type ON events (event_type)"
        )

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS pos_transactions (
                transaction_id   TEXT PRIMARY KEY,
                store_id         TEXT NOT NULL,
                order_time       TEXT,
                order_date       TEXT,
                basket_value_inr REAL DEFAULT 0.0,
                invoice_number   TEXT
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pos_store_date ON pos_transactions (store_id, order_date)"
        )
        await conn.commit()
    logger.info("Database tables ensured.")


def seed_database() -> None:
    """
    On first start, copy the sample database to DATABASE_URL's path if SEED_DB_PATH is set and no
    database exists there yet. The Docker image sets SEED_DB_PATH to a copy kept outside data/,
    because Compose and Render mount a volume over data/ and would hide a seed baked in there.
    """
    seed = os.getenv("SEED_DB_PATH", "")
    target = Path(_db_path())
    if not seed or target.exists():
        return
    if not Path(seed).exists():
        logger.warning("SEED_DB_PATH %s not found; starting with an empty database.", seed)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(seed, target)
    logger.info("Seeded %s from %s.", target, seed)


def _read_pos_invoices() -> list[tuple]:
    """
    One row per transaction from the POS CSV: (transaction_id, store_id, order_time, order_date,
    basket_value_inr, invoice_number). The Purplle export has one CSV line per item, so an invoice's
    basket value is the sum of its lines' total_amount.
    """
    invoices: dict[str, list] = {}
    with open(POS_CSV_PATH, newline="", encoding="utf-8-sig") as f:
        for record in csv.DictReader(f):
            # Schema A (challenge): transaction_id, timestamp, basket_value_inr -- one row per transaction
            # Schema B (Purplle):   invoice_number, order_date, order_time, total_amount -- one row per line
            transaction_id = (record.get("transaction_id") or record.get("invoice_number") or "").strip()
            if not transaction_id:
                continue
            try:
                amount = float(record.get("basket_value_inr") or record.get("total_amount") or 0)
            except (ValueError, TypeError):
                amount = 0.0
            if transaction_id in invoices:
                invoices[transaction_id][4] += amount
                continue

            raw_ts = (record.get("timestamp") or "").strip()
            if raw_ts:  # Schema A: "2026-03-03T14:38:12Z"
                try:
                    dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    order_time, order_date = dt.strftime("%H:%M:%S"), dt.strftime("%d-%m-%Y")
                except ValueError:
                    order_time = order_date = ""
            else:  # Schema B: separate fields
                order_time = (record.get("order_time") or "").strip()
                order_date = (record.get("order_date") or "").strip()
            invoices[transaction_id] = [transaction_id, (record.get("store_id") or "").strip(),
                                        order_time, order_date, amount, transaction_id]
    return [(*row[:4], round(row[4], 2), row[5]) for row in invoices.values()]


async def load_pos_data() -> None:
    """
    Load POS transactions from the CSV, one row per invoice (its lines summed).

    An empty table is filled. A table that already has data is left alone except for rows from
    this CSV whose basket value differs: an earlier loader kept only each invoice's first line, so
    those totals are repaired in place. Rows from other sources are never touched.
    """
    if not POS_CSV_PATH.exists():
        logger.warning("POS CSV not found at %s; skipping load.", POS_CSV_PATH)
        return

    invoices = _read_pos_invoices()
    async with aiosqlite.connect(_db_path()) as conn:
        cursor = await conn.execute("SELECT COUNT(*) FROM pos_transactions")
        if (await cursor.fetchone())[0] == 0:
            await conn.executemany(
                """INSERT OR IGNORE INTO pos_transactions
                   (transaction_id, store_id, order_time, order_date, basket_value_inr, invoice_number)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                invoices,
            )
            logger.info("Loaded %d POS transactions from CSV.", len(invoices))
        else:
            cursor = await conn.executemany(
                """UPDATE pos_transactions SET basket_value_inr = ?
                   WHERE transaction_id = ? AND ABS(basket_value_inr - ?) > 0.005""",
                [(row[4], row[0], row[4]) for row in invoices],
            )
            if cursor.rowcount:
                logger.info("Repaired the basket value of %d POS transactions.", cursor.rowcount)
        await conn.commit()
