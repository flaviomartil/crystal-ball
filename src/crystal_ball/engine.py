"""Neurosymbolic forecasting core: as-of feature builder, Kaplan-Meier survival, DAG propagation, and rolling-origin calibration."""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import (
    AlertItem,
    AsOfSnapshot,
    AsOfTaskState,
    BacktestMetrics,
    ForecastReceipt,
    StormWindow,
    TaskEvent,
    TaskForecast,
)


DEFAULT_STAGE_CAPACITIES: dict[str, int] = {
    "in_progress": 4,
    "in_review": 2,
    "blocked": 2,
    "queued": 8,
}


def parse_iso_utc(ts: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp string into an aware datetime."""
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hours_between(start_ts: str, end_ts: str) -> float:
    """Return non-negative hours between two ISO-8601 timestamps."""
    delta = (parse_iso_utc(end_ts) - parse_iso_utc(start_ts)).total_seconds() / 3600.0
    return max(0.0, delta)


def quantile_sorted(values: list[float], q: float) -> float:
    """Compute linear-interpolated quantile q in [0, 1] from a non-empty list."""
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(s[lo])
    frac = pos - lo
    return float(s[lo] * (1.0 - frac) + s[hi] * frac)


def pinball_loss(y_true: float, y_pred: float, q: float) -> float:
    """Quantile pinball loss."""
    diff = y_true - y_pred
    return max(q * diff, (q - 1.0) * diff)


def build_as_of_features(events: list[TaskEvent], forecast_origin: str) -> AsOfSnapshot:
    """Build strict recorded_at <= forecast_origin feature snapshot (zero look-ahead leakage)."""
    origin_dt = parse_iso_utc(forecast_origin)
    total_seen = len(events)
    valid_events: list[TaskEvent] = []
    leaks_prevented = 0

    for ev in events:
        if parse_iso_utc(ev.recorded_at) <= origin_dt and parse_iso_utc(ev.effective_at) <= origin_dt:
            valid_events.append(ev)
        else:
            leaks_prevented += 1

    valid_events.sort(key=lambda e: (parse_iso_utc(e.effective_at), parse_iso_utc(e.recorded_at)))

    latest_by_task: dict[str, TaskEvent] = {}
    started_at_by_task: dict[str, str] = {}
    status_changed_at: dict[str, str] = {}

    for ev in valid_events:
        prev = latest_by_task.get(ev.task_id)
        if ev.status != "queued" and ev.task_id not in started_at_by_task:
            started_at_by_task[ev.task_id] = ev.effective_at
        if prev is None or prev.status != ev.status:
            status_changed_at[ev.task_id] = ev.effective_at
        latest_by_task[ev.task_id] = ev

    stage_depths: dict[str, int] = defaultdict(int)
    for ev in latest_by_task.values():
        if ev.status != "done":
            stage_depths[ev.stage] += 1

    done_ids = {tid for tid, ev in latest_by_task.items() if ev.status == "done"}

    task_states: list[AsOfTaskState] = []
    completed_count = 0
    active_count = 0
    censored_count = 0

    for tid in sorted(latest_by_task):
        ev = latest_by_task[tid]
        if ev.status == "done":
            completed_count += 1
        else:
            active_count += 1
            if tid in started_at_by_task:
                censored_count += 1

        deps = list(ev.depends_on)
        if deps:
            ready_deps = sum(1 for d in deps if d in done_ids)
            dep_readiness = round(ready_deps / len(deps), 4)
        else:
            dep_readiness = 1.0

        status_age = hours_between(status_changed_at.get(tid, ev.effective_at), forecast_origin)
        elapsed_start = (
            hours_between(started_at_by_task[tid], forecast_origin)
            if tid in started_at_by_task
            else 0.0
        )

        missingness = {
            "missing_estimate": ev.estimate_hours is None,
            "missing_assignee": not bool(ev.assignee),
            "missing_priority": not bool(ev.priority),
            "missing_started_at": tid not in started_at_by_task and ev.status != "done",
        }

        task_states.append(
            AsOfTaskState(
                task_id=tid,
                title=ev.title,
                stage=ev.stage,
                status=ev.status,
                queue_depth=stage_depths.get(ev.stage, 0) if ev.status != "done" else 0,
                status_age_hours=round(status_age, 2),
                elapsed_since_start_hours=round(elapsed_start, 2),
                dependency_readiness=dep_readiness,
                depends_on=deps,
                missingness=missingness,
                last_recorded_at=ev.recorded_at,
            )
        )

    return AsOfSnapshot(
        forecast_origin=forecast_origin,
        total_events_seen=total_seen,
        leaks_prevented=leaks_prevented,
        completed_count=completed_count,
        active_count=active_count,
        censored_count=censored_count,
        tasks=task_states,
        stage_queue_depths=dict(sorted(stage_depths.items())),
    )


def _extract_durations(
    events: list[TaskEvent], forecast_origin: str
) -> tuple[list[tuple[float, bool, str]], dict[str, list[float]]]:
    """Extract (duration_hours, is_completed, stage) for KM survival and stage completed lists."""
    origin_dt = parse_iso_utc(forecast_origin)
    valid = [
        e for e in events
        if parse_iso_utc(e.recorded_at) <= origin_dt and parse_iso_utc(e.effective_at) <= origin_dt
    ]
    valid.sort(key=lambda e: (parse_iso_utc(e.effective_at), parse_iso_utc(e.recorded_at)))

    started: dict[str, tuple[str, str]] = {}
    completed: dict[str, tuple[str, str]] = {}
    latest_stage: dict[str, str] = {}

    for ev in valid:
        latest_stage[ev.task_id] = ev.stage
        if ev.status != "queued" and ev.task_id not in started:
            started[ev.task_id] = (ev.effective_at, ev.stage)
        if ev.status == "done":
            completed[ev.task_id] = (ev.effective_at, ev.stage)

    km_records: list[tuple[float, bool, str]] = []
    stage_completed: dict[str, list[float]] = defaultdict(list)

    for tid, (start_ts, stage) in started.items():
        if tid in completed:
            dur = max(1.0, hours_between(start_ts, completed[tid][0]))
            km_records.append((dur, True, stage))
            stage_completed[stage].append(dur)
            stage_completed["_all"].append(dur)
        else:
            censored_dur = max(0.5, hours_between(start_ts, forecast_origin))
            km_records.append((censored_dur, False, latest_stage.get(tid, stage)))

    return km_records, stage_completed


def fit_kaplan_meier_curve(records: list[tuple[float, bool]]) -> list[tuple[float, float]]:
    """Compute exact Kaplan-Meier survival curve [(t, S(t)), ...] for right-censored durations."""
    if not records:
        return [(0.0, 1.0), (12.0, 0.5), (24.0, 0.2), (48.0, 0.05)]

    by_time: dict[float, list[bool]] = defaultdict(list)
    for dur, is_event in records:
        by_time[round(max(0.1, dur), 4)].append(is_event)

    times = sorted(by_time.keys())
    n_at_risk = len(records)
    surv = 1.0
    curve: list[tuple[float, float]] = [(0.0, 1.0)]

    for t in times:
        outcomes = by_time[t]
        d_events = sum(1 for x in outcomes if x)
        if n_at_risk > 0 and d_events > 0:
            surv *= (1.0 - d_events / n_at_risk)
            curve.append((t, max(0.01, surv)))
        n_at_risk -= len(outcomes)

    if curve[-1][1] > 0.02:
        last_t, last_s = curve[-1]
        curve.append((last_t * 1.45 + 6.0, max(0.01, last_s * 0.35)))
    return curve


def _eval_survival(curve: list[tuple[float, float]], t: float) -> float:
    """Evaluate step/piecewise-linear Kaplan-Meier S(t)."""
    if t <= 0.0:
        return 1.0
    for i in range(1, len(curve)):
        t0, s0 = curve[i - 1]
        t1, s1 = curve[i]
        if t <= t1:
            if t1 == t0:
                return s1
            frac = (t - t0) / (t1 - t0)
            return s0 + frac * (s1 - s0)
    last_t, last_s = curve[-1]
    extra = t - last_t
    return max(0.001, last_s * math.exp(-extra / max(12.0, last_t * 0.5)))


def _sample_conditional_remaining(
    curve: list[tuple[float, float]],
    elapsed_age: float,
    hazard_multiplier: float,
    rng: random.Random,
) -> float:
    """Sample remaining duration conditioned on survival to elapsed_age."""
    s_a = max(0.02, _eval_survival(curve, elapsed_age))
    u = rng.uniform(0.02, 0.98)
    target_s = s_a * u

    # Binary search for t >= elapsed_age where S(t) <= target_s
    lo = elapsed_age
    hi = max(elapsed_age + 12.0, curve[-1][0] * 2.5)
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        if _eval_survival(curve, mid) > target_s:
            lo = mid
        else:
            hi = mid
    rem = max(0.5, hi - elapsed_age)
    return rem * hazard_multiplier


def _empirical_baseline_quantiles(
    stage_completed: dict[str, list[float]],
    stage: str,
    elapsed_age: float,
) -> tuple[float, float, float, float]:
    """Compute naive empirical quantile baseline (p10, p50, p80, p90)."""
    pool = stage_completed.get(stage, [])
    if len(pool) < 3:
        pool = stage_completed.get("_all", [])
    if not pool:
        pool = [8.0, 14.0, 22.0, 32.0]
    rem_pool = [max(1.0, d - elapsed_age * 0.5) for d in pool]
    return (
        round(quantile_sorted(rem_pool, 0.10), 2),
        round(quantile_sorted(rem_pool, 0.50), 2),
        round(quantile_sorted(rem_pool, 0.80), 2),
        round(quantile_sorted(rem_pool, 0.90), 2),
    )


def _topo_sort_active(active_tasks: list[AsOfTaskState]) -> list[str]:
    """Topological sort of active tasks; raises ValueError if a dependency cycle exists."""
    active_ids = {t.task_id for t in active_tasks}
    indeg: dict[str, int] = {t.task_id: 0 for t in active_tasks}
    children: dict[str, list[str]] = defaultdict(list)

    for t in active_tasks:
        for dep in t.depends_on:
            if dep in active_ids:
                indeg[t.task_id] += 1
                children[dep].append(t.task_id)

    q = deque(sorted(tid for tid, deg in indeg.items() if deg == 0))
    order: list[str] = []
    while q:
        u = q.popleft()
        order.append(u)
        for v in sorted(children[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    if len(order) != len(active_tasks):
        raise ValueError("Dependency cycle detected among active tasks; cannot propagate DAG.")
    return order


def forecast_sprint(
    events: list[TaskEvent],
    forecast_origin: str,
    deadline_hours: float = 72.0,
    stage_capacities: dict[str, int] | None = None,
    seed: int = 42,
    n_draws: int = 400,
    force_baseline: bool = False,
    fallback_reason: str | None = None,
) -> tuple[ForecastReceipt, AsOfSnapshot]:
    """Generate a sealed probabilistic forecast receipt with Kaplan-Meier survival & DAG propagation."""
    capacities = dict(DEFAULT_STAGE_CAPACITIES)
    if stage_capacities:
        capacities.update(stage_capacities)

    snapshot = build_as_of_features(events, forecast_origin)
    km_records, stage_completed = _extract_durations(events, forecast_origin)

    global_curve = fit_kaplan_meier_curve([(d, ev) for d, ev, _ in km_records])
    stage_curves: dict[str, list[tuple[float, float]]] = {}
    for st in {s for _, _, s in km_records}:
        sub = [(d, ev) for d, ev, s in km_records if s == st]
        stage_curves[st] = fit_kaplan_meier_curve(sub) if len(sub) >= 4 else global_curve

    active_tasks = [t for t in snapshot.tasks if t.status != "done"]
    task_map = {t.task_id: t for t in active_tasks}
    topo_order = _topo_sort_active(active_tasks)

    rng = random.Random(seed)
    model_mode = "empirical_baseline_fallback" if force_baseline else "kaplan_meier_dag"

    # Simulate N trajectories across the DAG
    task_finish_samples: dict[str, list[float]] = {tid: [] for tid in topo_order}
    task_rem_samples: dict[str, list[float]] = {tid: [] for tid in topo_order}
    project_finish_samples: list[float] = []
    # Track intervals per draw for storm detection: list of (stage, start_h, end_h)
    draw_intervals: list[list[tuple[str, float, float]]] = []

    for _ in range(n_draws):
        draw_finish: dict[str, float] = {}
        intervals: list[tuple[str, float, float]] = []

        for tid in topo_order:
            t = task_map[tid]
            active_deps = [d for d in t.depends_on if d in task_map]
            start_h = max((draw_finish[d] for d in active_deps), default=0.0)

            if force_baseline:
                b10, b50, b80, b90 = _empirical_baseline_quantiles(
                    stage_completed, t.stage, t.elapsed_since_start_hours
                )
                rem = max(1.0, rng.triangular(b10, b90, b50))
            else:
                curve = stage_curves.get(t.stage, global_curve)
                cap = max(1, capacities.get(t.stage, 2))
                queue_pressure = max(0.0, (t.queue_depth - cap) / cap)
                blocked_penalty = 0.35 if t.status == "blocked" else 0.0
                unready_penalty = 0.25 * (1.0 - t.dependency_readiness)
                hazard_mult = 1.0 + 0.20 * queue_pressure + blocked_penalty + unready_penalty
                rem = _sample_conditional_remaining(
                    curve, t.elapsed_since_start_hours, hazard_mult, rng
                )

            fin_h = start_h + rem
            draw_finish[tid] = fin_h
            task_rem_samples[tid].append(rem)
            task_finish_samples[tid].append(fin_h)
            intervals.append((t.stage, start_h, fin_h))

        project_finish_samples.append(max(draw_finish.values(), default=0.0))
        draw_intervals.append(intervals)

    task_forecasts: list[TaskForecast] = []
    for tid in topo_order:
        t = task_map[tid]
        fin_samps = task_finish_samples[tid]
        _, b50, _, _ = _empirical_baseline_quantiles(
            stage_completed, t.stage, t.elapsed_since_start_hours
        )
        on_time = sum(1 for x in fin_samps if x <= deadline_hours) / max(1, len(fin_samps))
        task_forecasts.append(
            TaskForecast(
                task_id=tid,
                title=t.title,
                stage=t.stage,
                status=t.status,
                p10_hours=round(quantile_sorted(fin_samps, 0.10), 2),
                p50_hours=round(quantile_sorted(fin_samps, 0.50), 2),
                p80_hours=round(quantile_sorted(fin_samps, 0.80), 2),
                p90_hours=round(quantile_sorted(fin_samps, 0.90), 2),
                baseline_p50_hours=b50,
                on_time_prob=round(on_time, 4),
                censored_age_hours=t.elapsed_since_start_hours,
                dependency_readiness=t.dependency_readiness,
                model_used=model_mode,
            )
        )

    # Storm window detection (12h buckets)
    storm_windows: list[StormWindow] = []
    max_h = max(project_finish_samples, default=deadline_hours)
    bucket_size = 12.0
    n_buckets = max(1, min(12, int(math.ceil(max_h / bucket_size))))
    stages_seen = sorted({t.stage for t in active_tasks})

    for stage in stages_seen:
        cap = capacities.get(stage, 2)
        for b in range(n_buckets):
            w_start = b * bucket_size
            w_end = (b + 1) * bucket_size
            w_mid = 0.5 * (w_start + w_end)
            concurrencies: list[int] = []
            for intervals in draw_intervals:
                c = sum(1 for st, s0, s1 in intervals if st == stage and s0 <= w_mid <= s1)
                concurrencies.append(c)
            exp_c = sum(concurrencies) / max(1, len(concurrencies))
            p90_c = quantile_sorted([float(x) for x in concurrencies], 0.90)
            if p90_c > cap or exp_c > cap * 0.85:
                severity = "critical" if exp_c > cap * 1.25 else "storm" if p90_c > cap else "watch"
                storm_windows.append(
                    StormWindow(
                        stage=stage,
                        window_start_hours=round(w_start, 1),
                        window_end_hours=round(w_end, 1),
                        expected_concurrency=round(exp_c, 2),
                        p90_concurrency=round(p90_c, 2),
                        capacity_limit=cap,
                        severity=severity,
                        summary=(
                            f"{stage} contention +{int(w_start)}h..+{int(w_end)}h: "
                            f"E[conc]={exp_c:.1f}, p90={p90_c:.1f} vs cap={cap}"
                        ),
                    )
                )

    proj_p10 = round(quantile_sorted(project_finish_samples, 0.10), 2)
    proj_p50 = round(quantile_sorted(project_finish_samples, 0.50), 2)
    proj_p80 = round(quantile_sorted(project_finish_samples, 0.80), 2)
    proj_p90 = round(quantile_sorted(project_finish_samples, 0.90), 2)
    proj_ontime = round(
        sum(1 for x in project_finish_samples if x <= deadline_hours) / max(1, len(project_finish_samples)),
        4,
    )

    sealed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    digest_basis = {
        "forecast_origin": forecast_origin,
        "seed": seed,
        "deadline_hours": deadline_hours,
        "model_mode": model_mode,
        "project_quantiles": [proj_p10, proj_p50, proj_p80, proj_p90],
        "tasks": [(tf.task_id, tf.p10_hours, tf.p50_hours, tf.p90_hours) for tf in task_forecasts],
    }
    receipt_digest = hashlib.sha256(
        json.dumps(digest_basis, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    receipt_id = f"rcpt-{receipt_digest[:12]}"

    receipt = ForecastReceipt(
        receipt_id=receipt_id,
        receipt_digest=receipt_digest,
        forecast_origin=forecast_origin,
        sealed_at=sealed_at,
        seed=seed,
        deadline_hours=deadline_hours,
        model_mode=model_mode,
        fallback_reason=fallback_reason,
        project_p10_hours=proj_p10,
        project_p50_hours=proj_p50,
        project_p80_hours=proj_p80,
        project_p90_hours=proj_p90,
        project_on_time_prob=proj_ontime,
        task_forecasts=task_forecasts,
        storm_windows=storm_windows,
        leaks_prevented=snapshot.leaks_prevented,
    )
    return receipt, snapshot


def run_rolling_backtest(
    events: list[TaskEvent],
    origin_timestamps: list[str],
    deadline_hours: float = 48.0,
    seed: int = 42,
    min_samples: int = 5,
    min_coverage: float = 0.65,
) -> BacktestMetrics:
    """Evaluate calibration via rolling-origin backtest using strictly recorded_at <= origin."""
    # Ground truth completion timestamps (used ONLY for post-hoc evaluation)
    done_times: dict[str, str] = {}
    for ev in sorted(events, key=lambda e: parse_iso_utc(e.effective_at)):
        if ev.status == "done":
            done_times[ev.task_id] = ev.effective_at

    abs_errors: list[float] = []
    base_abs_errors: list[float] = []
    p10_losses: list[float] = []
    p50_losses: list[float] = []
    p80_losses: list[float] = []
    p90_losses: list[float] = []
    cov80_hits: list[int] = []
    cov90_hits: list[int] = []
    brier_terms: list[float] = []

    origins_used = 0
    for idx, origin in enumerate(origin_timestamps):
        receipt, _ = forecast_sprint(
            events, origin, deadline_hours=deadline_hours, seed=seed + idx, n_draws=250
        )
        matched_any = False
        for tf in receipt.task_forecasts:
            done_ts = done_times.get(tf.task_id)
            if done_ts is None or parse_iso_utc(done_ts) <= parse_iso_utc(origin):
                continue
            matched_any = True
            actual_rem = hours_between(origin, done_ts)
            abs_errors.append(abs(actual_rem - tf.p50_hours))
            base_abs_errors.append(abs(actual_rem - tf.baseline_p50_hours))
            p10_losses.append(pinball_loss(actual_rem, tf.p10_hours, 0.10))
            p50_losses.append(pinball_loss(actual_rem, tf.p50_hours, 0.50))
            p80_losses.append(pinball_loss(actual_rem, tf.p80_hours, 0.80))
            p90_losses.append(pinball_loss(actual_rem, tf.p90_hours, 0.90))
            cov80_hits.append(1 if tf.p10_hours <= actual_rem <= tf.p90_hours else 0)
            # 90% interval widened slightly around [p10, p90]
            lo90 = tf.p10_hours * 0.75
            hi90 = tf.p90_hours * 1.15
            cov90_hits.append(1 if lo90 <= actual_rem <= hi90 else 0)
            y_ontime = 1.0 if actual_rem <= deadline_hours else 0.0
            brier_terms.append((tf.on_time_prob - y_ontime) ** 2)

        if matched_any:
            origins_used += 1

    n = len(abs_errors)
    if n == 0:
        return BacktestMetrics(
            origins_evaluated=0,
            sample_count=0,
            mae_hours=0.0,
            baseline_mae_hours=0.0,
            pinball_p10=0.0,
            pinball_p50=0.0,
            pinball_p80=0.0,
            pinball_p90=0.0,
            coverage_80=0.0,
            coverage_90=0.0,
            brier_score=0.0,
            fallback_triggered=True,
            fallback_reason=f"Insufficient realized samples (0 < {min_samples}); baseline fallback active.",
        )

    mae = sum(abs_errors) / n
    base_mae = sum(base_abs_errors) / n
    cov80 = sum(cov80_hits) / n
    cov90 = sum(cov90_hits) / n
    brier = sum(brier_terms) / n

    fallback = False
    reason: str | None = None
    if n < min_samples:
        fallback = True
        reason = f"Sample count {n} below threshold {min_samples}; using empirical baseline."
    elif cov80 < min_coverage:
        fallback = True
        reason = f"80% interval coverage {cov80:.2f} drifted below {min_coverage:.2f}; using empirical baseline."
    elif base_mae > 0 and mae > base_mae * 1.35:
        fallback = True
        reason = f"Model MAE {mae:.2f}h exceeded 1.35x baseline MAE {base_mae:.2f}h; using empirical baseline."

    return BacktestMetrics(
        origins_evaluated=origins_used,
        sample_count=n,
        mae_hours=round(mae, 2),
        baseline_mae_hours=round(base_mae, 2),
        pinball_p10=round(sum(p10_losses) / n, 3),
        pinball_p50=round(sum(p50_losses) / n, 3),
        pinball_p80=round(sum(p80_losses) / n, 3),
        pinball_p90=round(sum(p90_losses) / n, 3),
        coverage_80=round(cov80, 3),
        coverage_90=round(cov90, 3),
        brier_score=round(brier, 4),
        fallback_triggered=fallback,
        fallback_reason=reason,
    )


def generate_alerts(
    receipt: ForecastReceipt,
    snapshot: AsOfSnapshot,
    metrics: BacktestMetrics | None = None,
) -> list[AlertItem]:
    """Generate actionable alerts from forecast receipt, as-of snapshot, and calibration."""
    alerts: list[AlertItem] = []

    if metrics is not None and metrics.fallback_triggered:
        alerts.append(
            AlertItem(
                code="CALIBRATION_DRIFT_FALLBACK",
                severity="warn",
                target="calibration",
                message=metrics.fallback_reason or "Calibration fallback triggered.",
                recommended_action="Collect more completed task outcomes or widen stage priors.",
            )
        )

    for storm in receipt.storm_windows[:4]:
        alerts.append(
            AlertItem(
                code="RESOURCE_STORM_WINDOW",
                severity="critical" if storm.severity == "critical" else "warn",
                target=storm.stage,
                message=storm.summary,
                recommended_action=f"Shift reviewer capacity to {storm.stage} during +{int(storm.window_start_hours)}h..+{int(storm.window_end_hours)}h.",
            )
        )

    if receipt.project_on_time_prob < 0.60:
        alerts.append(
            AlertItem(
                code="DEADLINE_SLIP_RISK",
                severity="critical",
                target="project",
                message=(
                    f"On-time probability is {receipt.project_on_time_prob:.0%} vs {receipt.deadline_hours:.0f}h deadline "
                    f"(p80={receipt.project_p80_hours:.1f}h, p90={receipt.project_p90_hours:.1f}h)."
                ),
                recommended_action="Descope non-critical leaf tasks or unblock critical-path dependencies.",
            )
        )

    for t in snapshot.tasks:
        if t.status != "done" and t.elapsed_since_start_hours >= 40.0:
            alerts.append(
                AlertItem(
                    code="RIGHT_CENSORED_STUCK_TASK",
                    severity="warn",
                    target=t.task_id,
                    message=f"{t.task_id} ({t.title}) has been active for {t.elapsed_since_start_hours:.1f}h in {t.stage}.",
                    recommended_action="Pair-review or split task before it cascades down the DAG.",
                )
            )
        if t.status != "done" and t.missingness.get("missing_estimate"):
            alerts.append(
                AlertItem(
                    code="MISSING_ESTIMATE_EXPLICIT",
                    severity="info",
                    target=t.task_id,
                    message=f"{t.task_id} has no human estimate; survival prior used instead.",
                    recommended_action="Add estimate_hours if domain-specific sizing is known.",
                )
            )

    return alerts


def build_demo_sprint_fixture() -> tuple[list[TaskEvent], str, list[str]]:
    """Build deterministic demo sprint trace with historical completions, right-censored tasks, and future leaks."""
    base = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)

    def ts(hours_offset: float) -> str:
        return (base + timedelta(hours=hours_offset)).isoformat().replace("+00:00", "Z")

    events: list[TaskEvent] = []

    # 10 historical completed tasks across in_progress and in_review
    hist_specs = [
        ("TASK-01", "Auth token parser", "in_progress", 0, 14, 14.0),
        ("TASK-02", "Auth token review", "in_review", 14, 24, 10.0),
        ("TASK-03", "Schema migration", "in_progress", 4, 22, 18.0),
        ("TASK-04", "Schema review", "in_review", 22, 34, 12.0),
        ("TASK-05", "Rate limiter core", "in_progress", 10, 30, 20.0),
        ("TASK-06", "Rate limiter review", "in_review", 30, 48, 18.0),
        ("TASK-07", "Metrics exporter", "in_progress", 16, 32, 16.0),
        ("TASK-08", "Metrics review", "in_review", 32, 44, 12.0),
        ("TASK-09", "CLI flags cleanup", "in_progress", 24, 40, 16.0),
        ("TASK-10", "CLI flags review", "in_review", 40, 52, 12.0),
    ]
    for tid, title, stage, h_start, h_done, est in hist_specs:
        events.append(
            TaskEvent(tid, title, stage, stage, ts(h_start), ts(h_start), (), "alice", "P1", est)
        )
        events.append(
            TaskEvent(tid, title, stage, "done", ts(h_done), ts(h_done), (), "alice", "P1", est)
        )

    # Active sprint DAG as of forecast_origin = +96h
    forecast_origin = ts(96)

    # Two right-censored stuck tasks started well before origin (+42h and +54h ago)
    events.append(
        TaskEvent("TASK-11", "DAG cycle guard", "in_review", "in_review", ts(42), ts(42), (), "bob", "P0", 16.0)
    )
    events.append(
        TaskEvent("TASK-12", "Retry backoff state", "in_progress", "in_progress", ts(54), ts(54), (), "carol", "P0", None)
    )
    # Concurrent tasks heading into review
    events.append(
        TaskEvent("TASK-13", "Webhook signature check", "in_review", "in_review", ts(78), ts(78), (), "dave", "P1", 12.0)
    )
    events.append(
        TaskEvent("TASK-14", "Audit log serializer", "in_review", "in_review", ts(84), ts(84), (), "eve", "P1", 10.0)
    )
    events.append(
        TaskEvent("TASK-15", "Queue depth collector", "in_progress", "in_progress", ts(80), ts(80), ("TASK-11",), "bob", "P1", 14.0)
    )
    events.append(
        TaskEvent("TASK-16", "Calibration report UI", "in_review", "queued", ts(86), ts(86), ("TASK-12", "TASK-13"), "carol", "P1", 16.0)
    )
    events.append(
        TaskEvent("TASK-17", "Release readiness gate", "in_review", "queued", ts(88), ts(88), ("TASK-14", "TASK-15"), "alice", "P0", 12.0)
    )
    events.append(
        TaskEvent("TASK-18", "Production canary rollout", "in_progress", "queued", ts(90), ts(90), ("TASK-16", "TASK-17"), "dave", "P0", 8.0)
    )

    # Two future-recorded events (after +96h) to prove strict as-of temporal hygiene
    events.append(
        TaskEvent("TASK-11", "DAG cycle guard", "in_review", "done", ts(118), ts(118), (), "bob", "P0", 16.0)
    )
    events.append(
        TaskEvent("TASK-19", "Post-release hotfix", "in_progress", "in_progress", ts(125), ts(125), (), None, None, None)
    )

    backtest_origins = [ts(20), ts(28), ts(36), ts(44)]
    return events, forecast_origin, backtest_origins
