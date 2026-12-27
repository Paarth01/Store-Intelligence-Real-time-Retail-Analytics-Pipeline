"""
Database module for Store Intelligence API.

Manages SQLite connection, table creation, and POS data loading via aiosqlite.
"""

import csv
import logging
import math
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator

import aiosqlite

logger = logging.getLogger(__name__)

POS_CSV_PATH = Path("data/pos_transactions.csv")


def _db_path() -> str:
    """Return the filesystem path to the SQLite database file (read from env each call)."""
    url = os.getenv("DATABASE_URL", "sqlite:///./data/store_intelligence.db")
    for prefix in ("sqlite:///", "sqlite+aiosqlite:///"):
        if url.startswith(prefix):
            return url[len(prefix):]
    if "://" in url:
        raise ValueError(f"DATABASE_URL must be a sqlite:/// URL or a file path, not {url!r}")
    return url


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
    # Copy to a temp file and rename, so a crash mid-copy never leaves a partial database that
    # later starts would take for a real one.
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".seeding")
    os.close(fd)
    try:
        shutil.copyfile(seed, tmp)
        os.replace(tmp, target)  # ponytail: one uvicorn worker; os.link if several workers seed at once
    finally:
        Path(tmp).unlink(missing_ok=True)
    logger.info("Seeded %s from %s.", target, seed)


def _read_pos_invoices() -> list[tuple]:
    """
    One row per transaction from the POS CSV: (transaction_id, store_id, order_time, order_date,
    basket_value_inr, invoice_number). The Purplle export has one CSV line per item, so an invoice's
    basket value is the sum of its lines' total_amount.
    """
    invoices: dict[str, list] = {}
    bad_amounts = conflicts = 0
    with open(POS_CSV_PATH, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        # Schema A (challenge): transaction_id, timestamp, basket_value_inr -- one row per transaction
        # Schema B (Purplle):   invoice_number, order_date, order_time, total_amount -- one row per line
        per_line = "transaction_id" not in (reader.fieldnames or [])
        for record in reader:
            transaction_id = (record.get("transaction_id") or record.get("invoice_number") or "").strip()
            if not transaction_id:
                continue
            try:
                amount = float(record.get("basket_value_inr") or record.get("total_amount") or 0)
            except (ValueError, TypeError):
                amount = math.nan
            if not math.isfinite(amount):
                bad_amounts += 1
                amount = 0.0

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
            store_id = (record.get("store_id") or "").strip()

            row = invoices.get(transaction_id)
            if row is None:
                invoices[transaction_id] = [transaction_id, store_id, order_time, order_date, amount, transaction_id]
            elif per_line:  # another line of the same invoice
                row[4] += amount
                conflicts += (row[1], row[3]) != (store_id, order_date)
            # Schema A: a repeated transaction_id is a duplicate row; the first is kept.
    if bad_amounts:
        logger.warning("%d POS CSV lines have an unreadable amount; counted as 0.", bad_amounts)
    if conflicts:
        logger.warning("%d POS CSV lines disagree with their invoice's store or date; "
                       "counted under the invoice's first line.", conflicts)
    return [(*row[:4], round(row[4], 2), row[5]) for row in invoices.values()]


async def load_pos_data() -> None:
    """
    Load POS transactions from the CSV, one row per invoice (its lines summed).

    An empty table is filled. A table that already has data is left alone except for rows from
    this CSV (same id, store and date) whose basket value differs: an earlier loader kept only each
    invoice's first line, so those totals are repaired in place. Other rows are never touched.
    A CSV that is missing or can't be read is logged and skipped, so it never stops startup.
    """
    try:
        invoices = _read_pos_invoices()
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        logger.warning("Could not read the POS CSV at %s (%s); skipping load.", POS_CSV_PATH, exc)
        return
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
                   WHERE transaction_id = ? AND store_id = ? AND order_date = ?
                     AND (basket_value_inr IS NULL OR ABS(basket_value_inr - ?) > 0.005)""",
                [(row[4], row[0], row[1], row[3], row[4]) for row in invoices],
            )
            if cursor.rowcount:
                logger.info("Repaired the basket value of %d POS transactions.", cursor.rowcount)
        await conn.commit()
