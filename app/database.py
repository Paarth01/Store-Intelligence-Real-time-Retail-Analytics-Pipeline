"""
Database module for Store Intelligence API.

Manages SQLite connection, table creation, and POS data loading via aiosqlite.
"""

import csv
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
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


async def load_pos_data() -> None:
    """
    Load POS transactions from CSV into the database if the table is empty.

    Reads data/pos_transactions.csv and maps columns to the pos_transactions table.
    Skips loading if data already exists (idempotent).
    """
    if not POS_CSV_PATH.exists():
        logger.warning("POS CSV not found at %s; skipping load.", POS_CSV_PATH)
        return

    async with aiosqlite.connect(_db_path()) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute("SELECT COUNT(*) as cnt FROM pos_transactions")
        row = await cursor.fetchone()
        if row["cnt"] > 0:
            logger.info("POS data already loaded (%d rows); skipping.", row["cnt"])
            return

        rows_inserted = 0
        with open(POS_CSV_PATH, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            batch = []
            for record in reader:
                # Support two POS schemas:
                # Schema A (challenge): transaction_id, timestamp, basket_value_inr
                # Schema B (Purplle):   invoice_number, order_date, order_time, total_amount
                transaction_id = (
                    record.get("transaction_id") or
                    record.get("invoice_number") or ""
                ).strip()
                if not transaction_id:
                    continue

                store_id = record.get("store_id", "").strip()

                # Parse timestamp — Schema A has ISO-8601, Schema B has separate fields
                raw_ts = record.get("timestamp", "").strip()
                if raw_ts:
                    # Schema A: "2026-03-03T14:38:12Z"
                    try:
                        from datetime import datetime, timezone
                        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                        order_time = dt.strftime("%H:%M:%S")
                        order_date = dt.strftime("%d-%m-%Y")
                    except ValueError:
                        order_time = ""
                        order_date = ""
                else:
                    # Schema B: separate order_date + order_time fields
                    order_time = record.get("order_time", "").strip()
                    order_date = record.get("order_date", "").strip()

                try:
                    basket = float(
                        record.get("basket_value_inr") or
                        record.get("total_amount") or 0
                    )
                except (ValueError, TypeError):
                    basket = 0.0

                batch.append((
                    transaction_id,
                    store_id,
                    order_time,
                    order_date,
                    basket,
                    transaction_id,
                ))
                if len(batch) >= 500:
                    await conn.executemany(
                        """INSERT OR IGNORE INTO pos_transactions
                           (transaction_id, store_id, order_time, order_date,
                            basket_value_inr, invoice_number)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        batch,
                    )
                    rows_inserted += len(batch)
                    batch = []

            if batch:
                await conn.executemany(
                    """INSERT OR IGNORE INTO pos_transactions
                       (transaction_id, store_id, order_time, order_date,
                        basket_value_inr, invoice_number)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    batch,
                )
                rows_inserted += len(batch)

        await conn.commit()
        logger.info("Loaded %d POS transactions from CSV.", rows_inserted)