# 🏪 Store Intelligence
> **Real-time retail analytics and operational intelligence for physical storefronts.**

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![PyTorch](https://img.shields.io/badge/PyTorch-YOLOv8-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)](https://pytorch.org)
[![Docker](https://img.shields.io/badge/Docker-Compatible-2496ED?style=flat-square&logo=docker&logoColor=white)](https://docker.com)
[![Tests Coverage](https://img.shields.io/badge/Tests_Coverage-83%25-green?style=flat-square)](https://pytest.org)
[![License](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)

**Store Intelligence** is a lightweight, edge-compatible computer vision and async web analytics pipeline. By transforming standard security CCTV video streams into structured spatial event telemetry, it delivers e-commerce-style metrics—like zone-level heatmaps, shopping conversion funnels, register queue depth, and automated operational alerts—to physical retail store managers, running entirely on standard CPU edge hardware.

Our deployment target is the high-traffic beauty retail outlet on **Brigade Road, Bangalore (Store ID: `ST1008`)**.

---

## 📸 Dashboard Preview

*A sleek, real-time web portal that streams store analytics using Server-Sent Events (SSE).*

> **Illustrative mock-up:** the numbers below are placeholder values, not output from the bundled seed data or any real store.

```
┌────────────────────────────────────────────────────────────────────────┐
│  BRIGADE ROAD STORE — LIVE ANALYTICS                        [LIVE] 🟢  │
├────────────────────────────────────────────────────────────────────────┤
│  [ Visitors Today ]  [ Conversion Rate ]  [ Queue Depth ]  [ Abandon ] │
│        1,234                14.2%              2 / 10          4.5%    │
├────────────────────────────────────────────────────────────────────────┤
│  CONVERSION FUNNEL                                                     │
│  ENTRY        ████████████████████████████████ 1,234                   │
│  ZONE_VISIT   ██████████████████████          850    [-31.1%]          │
│  BILLING_ZONE ██████████                      320    [-62.3%]          │
│  PURCHASE     █████                           175    [-45.3%]          │
├────────────────────────────────────────────────────────────────────────┤
│  ZONE HEATMAP (Normalized Scores)                                      │
│  [ SKIN ]          [ MAKEUP ]       [ BATH & BODY ]   [ PERSONAL CARE ]│
│  78% (HIGH)        95% (HIGH)       32% (LOW)         45% (HIGH)       │
├────────────────────────────────────────────────────────────────────────┤
│  ACTIVE ANOMALIES                                                      │
│  ⚠️ WARN: Billing queue depth reached 6. Suggest adding floor staff.   │
│  ℹ️ INFO: No events detected in zone BATH_AND_BODY for over 30 minutes.│
└────────────────────────────────────────────────────────────────────────┘
```

---

## ⚡ Quick Start in 5 Commands

Start the real-time API, database, and process pre-recorded video feeds in minutes:

```bash
# 1. Clone the repository and enter the directory
git clone https://github.com/Paarth01/Store-Intelligence-Real-time-Retail-Analytics-Pipeline.git
cd Store-Intelligence-Real-time-Retail-Analytics-Pipeline

# 2. Place your physical store layout data & POS transactions
cp /path/to/pos_transactions.csv data/pos_transactions.csv

# 3. Load CCTV mp4 video footage feeds into the pipeline directory
cp /path/to/videos/*.mp4 data/videos/

# 4. Start the async API and SQLite database containers
docker compose up -d

# 5. Execute the vision tracking & event ingestion pipeline
bash pipeline/run.sh
```

> **Data note:** customer and staff identifiers in the bundled POS sample (`data/pos_transactions.csv`) are pseudonymised (`Customer-NNN`, `CUST-NNNN`, `Staff-NN`, `SP-NN`, `EMP-NN`); no code reads those columns.

Once the pipeline completes, open your browser to:
👉 **`http://localhost:8000/dashboard`**

### 💻 Running Locally (Windows Native Start)
If you are running locally on Windows and want to launch the FastAPI server and dashboard quickly without Docker (using your active virtual environment), you can use the built-in automated runners:
*   **Method A (Double-Click)**: Simply double-click the **`run_local.bat`** file in your file explorer.
*   **Method B (PowerShell)**: Open your terminal in the workspace and execute:
    ```powershell
    .\run_local.ps1
    ```

Both methods automatically activate the Python virtual environment, boot up the FastAPI Uvicorn server in a separate terminal window, and launch the web dashboard in your default browser.

---

## 🏗️ System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        DATA SOURCES                             │
│  ┌──────────────────────┐    ┌────────────────────────────────┐ │
│  │  5 CCTV Video Clips  │    │  pos_transactions.csv (POS)    │ │
│  │  (.mp4 files)        │    │  ~N transactions, 10-Apr-2026  │ │
│  └──────────┬───────────┘    └──────────────┬─────────────────┘ │
└─────────────│───────────────────────────────│───────────────────┘
              │                               │
              ▼                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                    DETECTION PIPELINE                           │
│  detect.py ──► tracker.py ──► emit.py ──► *.jsonl               │
│  (YOLOv8n)    (VisitorTracker)  (EventEmitter)                  │
│  ByteTrack    Re-ID / zones      Schema + POS correlation       │
│  CPU-only     StaffClassifier                                   │
└─────────────────────────────────┬───────────────────────────────┘
                                  │  ingest_to_api.py
                                  │  (batched POST /events/ingest)
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                     FASTAPI APPLICATION                         │
│  ┌────────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────┐    │
│  │ /ingestion │  │ /metrics │  │ /funnel  │  │ /anomalies  │    │
│  └────────────┘  └──────────┘  └──────────┘  └─────────────┘    │
│  ┌────────────┐  ┌──────────┐  ┌──────────────────────────┐     │
│  │ /heatmap   │  │ /health  │  │  /stream (SSE)           │     │
│  └────────────┘  └──────────┘  └──────────────────────────┘     │
│                     SQLite (aiosqlite)                          │
└─────────────────────────────────┬───────────────────────────────┘
                                  │  SSE / REST
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                      DASHBOARD                                  │
│  dashboard/index.html  (Vanilla JS + CSS, no frameworks)        │
│  ─ Metric cards  ─ Funnel chart  ─ Heatmap  ─ Anomaly list      │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🛠️ Key Algorithmic Innovations

To bridge the gap between computer vision bounding boxes and physical business context, we engineered three proprietary stateful heuristics:

### 1. Centroid-Based Trajectory Re-ID
Standard frame-based tracking frequently double-counts customers who step out of the doorway briefly and return. Our tracker computes real-time Euclidean centroid distances:
$$d = \sqrt{(cx_{new} - cx_{exited})^2 + (cy_{new} - cy_{exited})^2}$$
If $d \leq 0.15$ in normalized coordinates and the time gap $\leq 30$ minutes, the system automatically merges the trajectories, preserves the `visitor_id`, and broadcasts a `REENTRY` event.

### 2. 4-Rule Staff Classifier Heuristic
To prevent store employees from polluting consumer metrics, a stateful majority-vote classifier evaluates tracks against four parameters:
*   **Zone Frequency**: Moving through $\geq 3$ distinct zones within 10 minutes.
*   **Duration**: Continuous presence on the floor exceeding 45 minutes.
*   **Early Entry**: Entering the store layout prior to `12:30` (opening preparation).
*   **Walking Speed**: Average centroid speed exceeding `0.4` normalized units/second.

### 3. POS-Based Conversion (Prototype Rule)
POS rows share no identifier with camera tracks, so conversion has to be inferred from timing. The intended design matches each visitor's `BILLING` zone time against POS transaction times within a **5-minute window**. What the code does today:
*   **`/stores/{id}/metrics`** (`converted_visitors`, `conversion_rate`): every non-staff visitor with a `BILLING` zone event on the requested date is counted as converted, as long as at least one POS transaction exists for that store and date. No per-visitor time matching is done, so this tends to overstate conversion.
*   **Why**: the sample clips use a default start time of 12:00:00 (the seed DB's events span 12:00:00–12:02:24 on 2026-04-10), while POS order times for that day run from 12:15:05 to 21:39:55. The timestamps don't line up, so a strict 5-minute match finds no conversions.
*   **`/stores/{id}/funnel`** (`PURCHASE` stage): does apply a 5-minute time-of-day window (a POS `order_time` up to 5 minutes after the visitor's first `BILLING` timestamp). On the bundled seed data it reports 0 purchases while `/metrics` reports 7 converted visitors, for the reason above.
*   Per-visitor 5-minute matching for `/metrics` is **not implemented**; it needs clip timestamps aligned to real wall-clock time.

---

## 📈 Active Operational Anomalies

The analytics backend runs background queries to surface real-time friction points:
*   `BILLING_QUEUE_SPIKE`: Triggers warnings if queue depth exceeds 5 people, and critical alerts if it exceeds 10.
*   `CONVERSION_DROP`: Alerts if the daily conversion rate slips below 80% of the historical 7-day average.
*   `DEAD_ZONE`: Identifies if any zone registers zero shopper activity for over 30 minutes.
*   `STALE_FEED`: Flags if a security camera feed has failed to ingest telemetry for over 10 minutes.

---

## 🚦 Verification & Test Suite

The system includes a rigorous test suite of **40 pytest cases** validating event validation, Re-ID consistency, API endpoints, funnel calculations, and anomaly alerts.

To run tests with code coverage:
```bash
# Run pytest locally inside your virtual environment
.\venv\Scripts\pytest -v --cov=app --cov-report=term-missing
```

### Coverage Report Breakdown
```text
Name               Stmts   Miss  Cover
--------------------------------------
app\anomalies.py      85      2    98%
app\database.py       73     45    38% (Idempotent POS csv load)
app\funnel.py         68     12    82%
app\health.py         40      3    92%
app\ingestion.py      38      7    82%
app\main.py          108     28    74%
app\metrics.py        71      2    97%
app\models.py        101      2    98%
--------------------------------------
TOTAL                584    101    83%
```

---

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
