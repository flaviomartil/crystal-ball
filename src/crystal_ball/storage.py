"""SQLite WAL event log, sealed forecast receipts, and canonical JSON-LD export."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import ActionIntent, BacktestMetrics, ForecastReceipt, TaskEvent
from .policy import verify_action_intent


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    title TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    assignee TEXT,
    priority TEXT,
    estimate_hours REAL,
    metadata_json TEXT NOT NULL,
    UNIQUE(task_id, status, recorded_at, effective_at)
);

CREATE TABLE IF NOT EXISTS forecast_receipts (
    receipt_id TEXT PRIMARY KEY,
    receipt_digest TEXT NOT NULL,
    forecast_origin TEXT NOT NULL,
    sealed_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    deadline_hours REAL NOT NULL,
    model_mode TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calibration_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluated_at TEXT NOT NULL,
    origins_evaluated INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    mae_hours REAL NOT NULL,
    coverage_80 REAL NOT NULL,
    coverage_90 REAL NOT NULL,
    brier_score REAL NOT NULL,
    fallback_triggered INTEGER NOT NULL,
    payload_json TEXT NOT NULL
);
"""


class CrystalStorage:
    """SQLite WAL storage backend for Crystal Ball."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

    def append_events(self, events: list[TaskEvent], intent: ActionIntent | None = None) -> int:
        """Append task events idempotently to the WAL event log."""
        payload = [e.to_dict() for e in events]
        if intent is not None:
            verify_action_intent(intent, payload)
        inserted = 0
        conn = self._connect()
        try:
            with conn:
                for e in events:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO task_events (
                            task_id, title, stage, status, recorded_at, effective_at,
                            depends_on_json, assignee, priority, estimate_hours, metadata_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            e.task_id,
                            e.title,
                            e.stage,
                            e.status,
                            e.recorded_at,
                            e.effective_at,
                            json.dumps(list(e.depends_on)),
                            e.assignee,
                            e.priority,
                            e.estimate_hours,
                            json.dumps(e.metadata, sort_keys=True),
                        ),
                    )
                    inserted += cur.rowcount
        finally:
            conn.close()
        return inserted

    def load_events(self) -> list[TaskEvent]:
        """Load all task events ordered by recorded_at, effective_at, id."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM task_events ORDER BY recorded_at ASC, effective_at ASC, id ASC"
            ).fetchall()
        finally:
            conn.close()
        events: list[TaskEvent] = []
        for r in rows:
            events.append(
                TaskEvent(
                    task_id=r["task_id"],
                    title=r["title"],
                    stage=r["stage"],
                    status=r["status"],
                    recorded_at=r["recorded_at"],
                    effective_at=r["effective_at"],
                    depends_on=tuple(json.loads(r["depends_on_json"])),
                    assignee=r["assignee"],
                    priority=r["priority"],
                    estimate_hours=r["estimate_hours"],
                    metadata=json.loads(r["metadata_json"]),
                )
            )
        return events

    def save_receipt(self, receipt: ForecastReceipt, intent: ActionIntent | None = None) -> None:
        """Persist a sealed forecast receipt."""
        payload = receipt.to_dict()
        if intent is not None:
            verify_action_intent(intent, payload)
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO forecast_receipts (
                        receipt_id, receipt_digest, forecast_origin, sealed_at,
                        seed, deadline_hours, model_mode, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt.receipt_id,
                        receipt.receipt_digest,
                        receipt.forecast_origin,
                        receipt.sealed_at,
                        receipt.seed,
                        receipt.deadline_hours,
                        receipt.model_mode,
                        json.dumps(payload, sort_keys=True),
                    ),
                )
        finally:
            conn.close()

    def load_receipts(self) -> list[dict[str, Any]]:
        """Load all sealed forecast receipts."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT payload_json FROM forecast_receipts ORDER BY sealed_at DESC"
            ).fetchall()
        finally:
            conn.close()
        return [json.loads(r["payload_json"]) for r in rows]

    def save_calibration(self, metrics: BacktestMetrics, evaluated_at: str) -> None:
        """Record a calibration/backtest run."""
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO calibration_runs (
                        evaluated_at, origins_evaluated, sample_count, mae_hours,
                        coverage_80, coverage_90, brier_score, fallback_triggered, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evaluated_at,
                        metrics.origins_evaluated,
                        metrics.sample_count,
                        metrics.mae_hours,
                        metrics.coverage_80,
                        metrics.coverage_90,
                        metrics.brier_score,
                        1 if metrics.fallback_triggered else 0,
                        json.dumps(metrics.to_dict(), sort_keys=True),
                    ),
                )
        finally:
            conn.close()


def to_canonical_jsonld(
    receipt: ForecastReceipt | None = None,
    metrics: BacktestMetrics | None = None,
    events_count: int = 0,
) -> dict[str, Any]:
    """Export Crystal Ball artifacts as canonical JSON-LD."""
    graph: list[dict[str, Any]] = []
    if receipt is not None:
        graph.append(
            {
                "@id": f"urn:crystal-ball:receipt:{receipt.receipt_id}",
                "@type": "cb:ForecastReceipt",
                "cb:receiptDigest": receipt.receipt_digest,
                "cb:forecastOrigin": receipt.forecast_origin,
                "cb:sealedAt": receipt.sealed_at,
                "cb:modelMode": receipt.model_mode,
                "cb:projectQuantilesHours": {
                    "p10": receipt.project_p10_hours,
                    "p50": receipt.project_p50_hours,
                    "p80": receipt.project_p80_hours,
                    "p90": receipt.project_p90_hours,
                },
                "cb:projectOnTimeProb": receipt.project_on_time_prob,
                "cb:leaksPrevented": receipt.leaks_prevented,
                "cb:stormWindows": [s.to_dict() for s in receipt.storm_windows],
                "cb:taskForecasts": [t.to_dict() for t in receipt.task_forecasts],
            }
        )
    if metrics is not None:
        graph.append(
            {
                "@id": "urn:crystal-ball:calibration:latest",
                "@type": "cb:CalibrationAutopsy",
                "cb:originsEvaluated": metrics.origins_evaluated,
                "cb:sampleCount": metrics.sample_count,
                "cb:maeHours": metrics.mae_hours,
                "cb:baselineMaeHours": metrics.baseline_mae_hours,
                "cb:coverage80": metrics.coverage_80,
                "cb:coverage90": metrics.coverage_90,
                "cb:brierScore": metrics.brier_score,
                "cb:fallbackTriggered": metrics.fallback_triggered,
                "cb:fallbackReason": metrics.fallback_reason,
            }
        )
    return {
        "@context": {
            "cb": "https://crystal-ball.neurosymbolic.dev/vocab#",
            "prov": "http://www.w3.org/ns/prov#",
            "xsd": "http://www.w3.org/2001/XMLSchema#",
        },
        "@type": "cb:ForecastBundle",
        "cb:eventsCount": events_count,
        "@graph": graph,
    }
