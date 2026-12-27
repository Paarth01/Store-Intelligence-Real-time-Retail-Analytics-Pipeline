"""
Regression tests for the portfolio-audit fixes. Each test names the behaviour that was wrong before.
"""

import asyncio
import csv
import json
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from tests.test_api import BASE_DATE, STORE_ID, _ev, _fresh_client, _ingest, _ts

ROOT = Path(__file__).parent.parent


def _run(coro):
    """Run a coroutine on a private loop. asyncio.run() would leave no current loop behind, and the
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


def test_stream_orders_queue_readings_by_instant(tmp_path):
    from datetime import date
    client = _fresh_client(str(tmp_path / "test.db"))
    _ingest(client, [
        _ev("ZONE_DWELL", visitor_id="V1", zone_id="BILLING", queue_depth=3, timestamp=f"{BASE_DATE}T10:00:00Z"),
        _ev("ZONE_DWELL", visitor_id="V1", zone_id="BILLING", queue_depth=7, timestamp=f"{BASE_DATE}T10:00:00.500Z"),
        _ev("ZONE_DWELL", visitor_id="V2", zone_id="BILLING", queue_depth=9,
            timestamp=f"{BASE_DATE}T15:00:00+05:30"),  # 09:30Z
    ])
    payload = _first_stream_event(STORE_ID, date.fromisoformat(BASE_DATE))
    assert payload["current_queue_depth"] == 7  # string order picked 9: '15:00+05:30' sorts last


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
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


LINES = [
    {"invoice_number": "INV1", "order_date": "10-04-2026", "order_time": "12:15:05", "store_id": STORE_ID, "total_amount": "100.10"},
    {"invoice_number": "INV1", "order_date": "10-04-2026", "order_time": "12:15:05", "store_id": STORE_ID, "total_amount": "50.25"},
    {"invoice_number": "INV2", "order_date": "10-04-2026", "order_time": "13:00:00", "store_id": STORE_ID, "total_amount": "20"},
]


def _load(tmp_path, monkeypatch, existing=(), lines=LINES):
    """Load a POS CSV (rows, or raw bytes) into a fresh DB holding `existing`; return {id: total}."""
    import app.database as db
    csv_path = tmp_path / "pos.csv"
    if isinstance(lines, bytes):
        csv_path.write_bytes(lines)
    else:
        _write_csv(csv_path, lines)
    monkeypatch.setattr(db, "POS_CSV_PATH", csv_path)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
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


def test_repair_skips_rows_whose_store_or_date_changed(tmp_path, monkeypatch):
    old = [("INV1", STORE_ID, "12:15:05", "09-04-2026", 100.10, "INV1"),   # the CSV now says 10-04
           ("INV2", STORE_ID, "13:00:00", "10-04-2026", None, "INV2")]
    # INV1 got the CSV's 150.35 although that total belongs to another day; a NULL was never repaired
    assert _load(tmp_path, monkeypatch, old) == {"INV1": 100.10, "INV2": 20.0}


def test_an_unreadable_pos_csv_does_not_stop_startup(tmp_path, monkeypatch):
    old = [("INV1", STORE_ID, "12:15:05", "10-04-2026", 150.35, "INV1")]
    cp1252 = b"invoice_number,store_id,total_amount\nINV1,ST1008,Cr\xe8me 100\n"  # e.g. saved from Excel
    assert _load(tmp_path, monkeypatch, old, cp1252) == {"INV1": 150.35}  # raised UnicodeDecodeError


def test_a_repeated_schema_a_row_is_a_duplicate(tmp_path, monkeypatch):
    row = {"transaction_id": "T1", "store_id": STORE_ID, "timestamp": f"{BASE_DATE}T12:00:00Z",
           "basket_value_inr": "250"}
    assert _load(tmp_path, monkeypatch, lines=[row, row]) == {"T1": 250.0}  # was summed to 500


def test_an_unreadable_amount_does_not_null_the_invoice(tmp_path, monkeypatch):
    lines = [{**LINES[0], "total_amount": amount} for amount in ("100", "nan", "abc")]
    assert _load(tmp_path, monkeypatch, lines=lines) == {"INV1": 100.0}  # 'nan' made the total NULL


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


def test_a_failed_seed_copy_leaves_no_partial_database(tmp_path, monkeypatch):
    import app.database as db
    seed, target = tmp_path / "seed.db", tmp_path / "data" / "store.db"
    seed.write_bytes(b"seed")
    monkeypatch.setenv("SEED_DB_PATH", str(seed))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{target}")

    def dies_mid_copy(src, dst):
        Path(dst).write_bytes(b"se")
        raise OSError("No space left on device")
    monkeypatch.setattr(db.shutil, "copyfile", dies_mid_copy)
    with pytest.raises(OSError):
        db.seed_database()
    assert list(target.parent.iterdir()) == []  # the partial file was kept, and every later start failed on it


def test_database_url_forms(monkeypatch):
    from app.database import _db_path
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///./data/x.db")
    assert _db_path() == "./data/x.db"  # was 'sqlite+aio./data/x.db', which seeding then created
    monkeypatch.setenv("DATABASE_URL", "postgresql://user@host/db")
    with pytest.raises(ValueError):
        _db_path()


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
