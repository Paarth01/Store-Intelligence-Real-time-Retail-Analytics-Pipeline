"""
Regression tests for the portfolio-audit fixes. Each test names the behaviour that was wrong before.
"""

import asyncio
import csv
import json
import os
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from tests.test_api import BASE_DATE, STORE_ID, _ev, _fresh_client, _ingest, _ts

ROOT = Path(__file__).parent.parent


def _run(coro):
    """Run a coroutine on a private loop. _run() would leave no current loop behind, and the
    older tests call asyncio.get_event_loop()."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── ?date= on heatmap and stream ───────────────────────────────────────────

def test_heatmap_reads_the_requested_date(tmp_path):
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [_ev("ZONE_ENTER", visitor_id="V1", zone_id="SKIN"),
                     _ev("ZONE_ENTER", visitor_id="V2", zone_id="SKIN")])
    zones = {z["zone_id"]: z["visit_count"] for z in
             client.get(f"/stores/{STORE_ID}/heatmap?date={BASE_DATE}").json()["zones"]}
    assert zones["SKIN"] == 2  # the date was ignored: always today, so 0 on the sample data
    today = {z["zone_id"]: z["visit_count"] for z in client.get(f"/stores/{STORE_ID}/heatmap").json()["zones"]}
    assert today["SKIN"] == 0  # no date still means today


def _first_stream_event(store_id, day):
    from app.main import _metrics_stream

    async def first():
        gen = _metrics_stream(store_id, day)
        try:
            return json.loads((await gen.__anext__())["data"])
        finally:
            await gen.aclose()
    return _run(first())


def test_stream_reads_the_requested_date_and_that_days_queue(tmp_path):
    from datetime import date
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [
        _ev("ENTRY", visitor_id="V1"),
        _ev("ZONE_DWELL", visitor_id="V1", zone_id="BILLING", queue_depth=9, timestamp=_ts(10, 0)),
        _ev("ZONE_DWELL", visitor_id="V1", zone_id="BILLING", queue_depth=2, timestamp=_ts(15, 0)),
        _ev("ZONE_DWELL", visitor_id="V9", zone_id="BILLING", queue_depth=50,
            timestamp="2026-04-09T12:00:00Z"),  # another day
    ])
    payload = _first_stream_event(STORE_ID, date.fromisoformat(BASE_DATE))
    assert payload["date"] == BASE_DATE
    assert payload["unique_visitors"] == 1       # was 0: the stream only read today
    assert payload["current_queue_depth"] == 2   # the day's latest reading; was the all-time max, 50


def _status(client, url, timeout=10):
    """The status of a GET that must answer at once. On a thread, so an endless SSE response (what
    /stream did with a bad date) fails the test instead of hanging it."""
    import threading
    result = []
    t = threading.Thread(target=lambda: result.append(client.get(url).status_code), daemon=True)
    t.start()
    t.join(timeout)
    assert result, f"{url} did not answer within {timeout}s"
    return result[0]


@pytest.mark.parametrize("path", ["metrics", "funnel", "heatmap", "stream"])
def test_a_malformed_date_is_rejected(tmp_path, path):
    client = _fresh_client(str(tmp_path / "test.db"))
    assert _status(client, f"/stores/{STORE_ID}/{path}?date=abc") == 422  # metrics/funnel gave 500
    assert _status(client, f"/stores/{STORE_ID}/{path}?date=%25") == 422  # a LIKE wildcard


# ── POS: one row per invoice, its lines summed ─────────────────────────────

def _write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["invoice_number", "order_date", "order_time", "store_id", "total_amount"])
        w.writeheader()
        w.writerows(rows)


LINES = [
    {"invoice_number": "INV1", "order_date": "10-04-2026", "order_time": "12:15:05", "store_id": STORE_ID, "total_amount": "100.10"},
    {"invoice_number": "INV1", "order_date": "10-04-2026", "order_time": "12:15:05", "store_id": STORE_ID, "total_amount": "50.25"},
    {"invoice_number": "INV2", "order_date": "10-04-2026", "order_time": "13:00:00", "store_id": STORE_ID, "total_amount": "20"},
]


def _load(tmp_path, monkeypatch, existing=()):
    import app.database as db
    csv_path = tmp_path / "pos.csv"
    _write_csv(csv_path, LINES)
    monkeypatch.setattr(db, "POS_CSV_PATH", csv_path)
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp_path / 'test.db'}"
    _run(db.create_tables())
    with sqlite3.connect(tmp_path / "test.db") as c:
        c.executemany("INSERT INTO pos_transactions VALUES (?, ?, ?, ?, ?, ?)", existing)
    _run(db.load_pos_data())
    with sqlite3.connect(tmp_path / "test.db") as c:
        return dict(c.execute("SELECT transaction_id, basket_value_inr FROM pos_transactions"))


def test_pos_lines_are_summed_per_invoice(tmp_path, monkeypatch):
    assert _load(tmp_path, monkeypatch) == {"INV1": 150.35, "INV2": 20.0}  # INV1 was 100.10: first line only


def test_pos_totals_stored_by_the_old_loader_are_repaired(tmp_path, monkeypatch):
    old = [("INV1", STORE_ID, "12:15:05", "10-04-2026", 100.10, "INV1"),       # first line only
           ("MANUAL", STORE_ID, "09:00:00", "10-04-2026", 999.0, "MANUAL")]    # not from the CSV
    assert _load(tmp_path, monkeypatch, old) == {"INV1": 150.35, "MANUAL": 999.0}


def test_metrics_report_the_full_gmv(tmp_path, monkeypatch):
    _load(tmp_path, monkeypatch)
    from app.main import app
    from fastapi.testclient import TestClient
    body = TestClient(app).get(f"/stores/{STORE_ID}/metrics?date={BASE_DATE}").json()
    assert (body["total_gmv"], body["transactions"]) == (170.35, 2)


def test_the_committed_seed_db_has_full_pos_totals():
    with open(ROOT / "data" / "pos_transactions.csv", newline="", encoding="utf-8-sig") as f:
        expected = round(sum(float(r["total_amount"]) for r in csv.DictReader(f)), 2)
    with sqlite3.connect(ROOT / "data" / "store_intelligence_seed.db") as c:
        count, total = c.execute("SELECT COUNT(*), ROUND(SUM(basket_value_inr), 2) FROM pos_transactions").fetchone()
    assert (count, total) == (24, expected)  # it shipped 8508.59, the first lines only


# ── seeding a fresh data volume ─────────────────────────────────────────────

def test_a_missing_database_is_seeded_once(tmp_path, monkeypatch):
    from app.database import seed_database
    seed, target = tmp_path / "seed.db", tmp_path / "data" / "store.db"
    seed.write_bytes(b"seed")
    monkeypatch.setenv("SEED_DB_PATH", str(seed))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{target}")
    seed_database()
    assert target.read_bytes() == b"seed"  # Compose's ./data mount used to hide the image's seed copy
    target.write_bytes(b"ingested data")
    seed_database()
    assert target.read_bytes() == b"ingested data"  # never overwritten


def test_no_seeding_unless_asked(tmp_path, monkeypatch):
    from app.database import seed_database
    target = tmp_path / "store.db"
    monkeypatch.delenv("SEED_DB_PATH", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{target}")
    seed_database()
    monkeypatch.setenv("SEED_DB_PATH", str(tmp_path / "missing.db"))
    seed_database()  # a missing seed file is logged, not fatal
    assert not target.exists()


# ── errors ──────────────────────────────────────────────────────────────────

def test_database_errors_do_not_leak_details(tmp_path, monkeypatch):
    import app.main as main

    async def broken():
        raise aiosqlite.OperationalError("unable to open database file /secret/path/store.db")
        yield  # pragma: no cover
    client = _fresh_client(str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "get_db", broken)
    resp = client.get(f"/stores/{STORE_ID}/heatmap")
    assert resp.status_code == 503
    assert "/secret/path" not in resp.text  # was returned to the client
