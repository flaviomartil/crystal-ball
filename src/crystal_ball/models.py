"""Typed data models for Crystal Ball."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class TaskEvent:
    """Immutable timestamped task lifecycle event."""

    task_id: str
    title: str
    stage: str
    status: str  # queued | in_progress | in_review | blocked | done
    recorded_at: str  # ISO-8601 UTC timestamp
    effective_at: str  # ISO-8601 UTC timestamp
    depends_on: tuple[str, ...] = ()
    assignee: str | None = None
    priority: str | None = None
    estimate_hours: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["depends_on"] = list(self.depends_on)
        return d


@dataclass(frozen=True)
class AsOfTaskState:
    """As-of feature snapshot for a single task at forecast_origin."""

    task_id: str
    title: str
    stage: str
    status: str
    queue_depth: int
    status_age_hours: float
    elapsed_since_start_hours: float
    dependency_readiness: float
    depends_on: list[str]
    missingness: dict[str, bool]
    last_recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AsOfSnapshot:
    """Strict recorded_at <= forecast_origin feature snapshot."""

    forecast_origin: str
    total_events_seen: int
    leaks_prevented: int
    completed_count: int
    active_count: int
    censored_count: int
    tasks: list[AsOfTaskState]
    stage_queue_depths: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "forecast_origin": self.forecast_origin,
            "total_events_seen": self.total_events_seen,
            "leaks_prevented": self.leaks_prevented,
            "completed_count": self.completed_count,
            "active_count": self.active_count,
            "censored_count": self.censored_count,
            "tasks": [t.to_dict() for t in self.tasks],
            "stage_queue_depths": dict(self.stage_queue_depths),
        }


@dataclass(frozen=True)
class TaskForecast:
    """Probabilistic remaining and completion forecast for one task."""

    task_id: str
    title: str
    stage: str
    status: str
    p10_hours: float
    p50_hours: float
    p80_hours: float
    p90_hours: float
    baseline_p50_hours: float
    on_time_prob: float
    censored_age_hours: float
    dependency_readiness: float
    model_used: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StormWindow:
    """Predicted resource contention window where concurrency exceeds capacity."""

    stage: str
    window_start_hours: float
    window_end_hours: float
    expected_concurrency: float
    p90_concurrency: float
    capacity_limit: int
    severity: str  # watch | storm | critical
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ForecastReceipt:
    """Cryptographically sealed forecast receipt generated before outcomes arrive."""

    receipt_id: str
    receipt_digest: str
    forecast_origin: str
    sealed_at: str
    seed: int
    deadline_hours: float
    model_mode: str  # kaplan_meier_dag | empirical_baseline_fallback
    fallback_reason: str | None
    project_p10_hours: float
    project_p50_hours: float
    project_p80_hours: float
    project_p90_hours: float
    project_on_time_prob: float
    task_forecasts: list[TaskForecast]
    storm_windows: list[StormWindow]
    leaks_prevented: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "receipt_digest": self.receipt_digest,
            "forecast_origin": self.forecast_origin,
            "sealed_at": self.sealed_at,
            "seed": self.seed,
            "deadline_hours": self.deadline_hours,
            "model_mode": self.model_mode,
            "fallback_reason": self.fallback_reason,
            "project_p10_hours": self.project_p10_hours,
            "project_p50_hours": self.project_p50_hours,
            "project_p80_hours": self.project_p80_hours,
            "project_p90_hours": self.project_p90_hours,
            "project_on_time_prob": self.project_on_time_prob,
            "task_forecasts": [t.to_dict() for t in self.task_forecasts],
            "storm_windows": [s.to_dict() for s in self.storm_windows],
            "leaks_prevented": self.leaks_prevented,
        }


@dataclass(frozen=True)
class BacktestMetrics:
    """Rolling-origin backtest calibration metrics."""

    origins_evaluated: int
    sample_count: int
    mae_hours: float
    baseline_mae_hours: float
    pinball_p10: float
    pinball_p50: float
    pinball_p80: float
    pinball_p90: float
    coverage_80: float
    coverage_90: float
    brier_score: float
    fallback_triggered: bool
    fallback_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AlertItem:
    """Actionable operational or calibration alert."""

    code: str
    severity: str  # info | warn | critical
    target: str
    message: str
    recommended_action: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ActionIntent:
    """Digest-bound authorization intent for state-mutating operations."""

    action: str
    target_path: str
    payload_digest: str
    dry_run: bool
    approved: bool
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
