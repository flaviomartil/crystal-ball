"""Report formatters: terminal text, JSON, JSON-LD, Markdown, and dark-mode HTML Dossier."""

from __future__ import annotations

import html
import json
from typing import Any

from .models import AlertItem, AsOfSnapshot, BacktestMetrics, ForecastReceipt
from .storage import to_canonical_jsonld


def _c(text: str, code: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"\033[{code}m{text}\033[0m"


def format_text_report(
    receipt: ForecastReceipt | None = None,
    snapshot: AsOfSnapshot | None = None,
    metrics: BacktestMetrics | None = None,
    alerts: list[AlertItem] | None = None,
    use_color: bool = True,
) -> str:
    """Render a crisp, dry-humored terminal report."""
    lines: list[str] = []
    lines.append(_c("CRYSTAL BALL // AS-OF FORECAST & CALIBRATION AUTOPSY", "1;36", use_color))
    lines.append("=" * 64)

    if snapshot is not None:
        lines.append(
            f"Origin: {snapshot.forecast_origin} | "
            f"Completed: {snapshot.completed_count} | "
            f"Active: {snapshot.active_count} ({snapshot.censored_count} right-censored) | "
            f"Leaks Blocked: {_c(str(snapshot.leaks_prevented), '1;32', use_color)}"
        )

    if receipt is not None:
        lines.append("")
        lines.append(_c("1. Sealed Forecast Receipt", "1;35", use_color))
        lines.append(f"  Receipt ID   : {receipt.receipt_id}")
        lines.append(f"  Digest       : {receipt.receipt_digest[:24]}...")
        lines.append(f"  Model Mode   : {receipt.model_mode}")
        if receipt.fallback_reason:
            lines.append(f"  Fallback Why : {_c(receipt.fallback_reason, '33', use_color)}")
        lines.append(
            f"  Project ETA  : p10={receipt.project_p10_hours}h | "
            f"p50={_c(str(receipt.project_p50_hours) + 'h', '1;33', use_color)} | "
            f"p80={receipt.project_p80_hours}h | p90={receipt.project_p90_hours}h"
        )
        ontime_str = f"{receipt.project_on_time_prob:.1%}"
        ontime_col = "1;32" if receipt.project_on_time_prob >= 0.7 else "1;31"
        lines.append(
            f"  On-Time Prob : {_c(ontime_str, ontime_col, use_color)} (deadline={receipt.deadline_hours}h)"
        )

        if receipt.task_forecasts:
            lines.append("")
            lines.append(_c("2. Task Fan Bands (hours from origin)", "1;35", use_color))
            lines.append(
                f"  {'Task':<9} {'Stage':<12} {'Age':>6} {'p10':>6} {'p50':>6} {'p80':>6} {'p90':>6} {'OnTime':>7}"
            )
            lines.append("  " + "-" * 62)
            for tf in receipt.task_forecasts:
                lines.append(
                    f"  {tf.task_id:<9} {tf.stage:<12} {tf.censored_age_hours:>5.1f}h "
                    f"{tf.p10_hours:>5.1f}h {tf.p50_hours:>5.1f}h {tf.p80_hours:>5.1f}h "
                    f"{tf.p90_hours:>5.1f}h {tf.on_time_prob:>6.0%}"
                )

        if receipt.storm_windows:
            lines.append("")
            lines.append(_c("3. Resource Storm Windows", "1;33", use_color))
            for sw in receipt.storm_windows[:6]:
                tag = _c(f"[{sw.severity.upper()}]", "1;31" if sw.severity == "critical" else "33", use_color)
                lines.append(f"  {tag} {sw.summary}")

    if metrics is not None:
        lines.append("")
        lines.append(_c("4. Rolling-Origin Backtest Autopsy", "1;35", use_color))
        lines.append(
            f"  Origins={metrics.origins_evaluated} | Samples={metrics.sample_count} | "
            f"MAE={metrics.mae_hours}h (baseline={metrics.baseline_mae_hours}h)"
        )
        lines.append(
            f"  Coverage: 80%={metrics.coverage_80:.1%}, 90%={metrics.coverage_90:.1%} | "
            f"Brier={metrics.brier_score:.4f}"
        )
        lines.append(
            f"  Pinball Loss: p10={metrics.pinball_p10}, p50={metrics.pinball_p50}, "
            f"p80={metrics.pinball_p80}, p90={metrics.pinball_p90}"
        )
        fb_str = _c("TRIGGERED", "1;31", use_color) if metrics.fallback_triggered else _c("OK (calibrated)", "1;32", use_color)
        lines.append(f"  Baseline Fallback: {fb_str}")

    if alerts:
        lines.append("")
        lines.append(_c("5. Active Alerts", "1;31", use_color))
        for al in alerts:
            sev = _c(f"[{al.severity.upper()}]", "1;31" if al.severity == "critical" else "33", use_color)
            lines.append(f"  {sev} {al.code} ({al.target}): {al.message}")
            lines.append(f"         -> {al.recommended_action}")

    return "\n".join(lines)


def format_markdown_report(
    receipt: ForecastReceipt | None = None,
    snapshot: AsOfSnapshot | None = None,
    metrics: BacktestMetrics | None = None,
    alerts: list[AlertItem] | None = None,
) -> str:
    """Render a clean Markdown report."""
    lines = ["# Crystal Ball Forecast & Calibration Dossier", ""]
    if snapshot is not None:
        lines.extend(
            [
                f"- **Forecast Origin**: `{snapshot.forecast_origin}`",
                f"- **Completed / Active / Right-Censored**: {snapshot.completed_count} / {snapshot.active_count} / {snapshot.censored_count}",
                f"- **Look-Ahead Leaks Prevented**: {snapshot.leaks_prevented}",
                "",
            ]
        )
    if receipt is not None:
        lines.extend(
            [
                "## Sealed Forecast Receipt",
                f"- **Receipt ID**: `{receipt.receipt_id}` (`{receipt.receipt_digest[:16]}...`)",
                f"- **Model Mode**: `{receipt.model_mode}`",
                f"- **Project Completion**: p10={receipt.project_p10_hours}h, p50={receipt.project_p50_hours}h, p80={receipt.project_p80_hours}h, p90={receipt.project_p90_hours}h",
                f"- **On-Time Probability ({receipt.deadline_hours}h)**: {receipt.project_on_time_prob:.1%}",
                "",
                "### Task Fan Bands",
                "| Task | Stage | Age | p10 | p50 | p80 | p90 | On-Time |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for tf in receipt.task_forecasts:
            lines.append(
                f"| `{tf.task_id}` | {tf.stage} | {tf.censored_age_hours:.1f}h | "
                f"{tf.p10_hours:.1f}h | {tf.p50_hours:.1f}h | {tf.p80_hours:.1f}h | "
                f"{tf.p90_hours:.1f}h | {tf.on_time_prob:.0%} |"
            )
        lines.append("")
        if receipt.storm_windows:
            lines.append("### Resource Storm Windows")
            for sw in receipt.storm_windows:
                lines.append(f"- **[{sw.severity.upper()}]** {sw.summary}")
            lines.append("")

    if metrics is not None:
        lines.extend(
            [
                "## Rolling-Origin Calibration Autopsy",
                f"- **Origins / Samples**: {metrics.origins_evaluated} / {metrics.sample_count}",
                f"- **MAE**: {metrics.mae_hours}h (baseline {metrics.baseline_mae_hours}h)",
                f"- **Coverage**: 80%={metrics.coverage_80:.1%}, 90%={metrics.coverage_90:.1%}",
                f"- **Brier Score**: {metrics.brier_score:.4f}",
                f"- **Fallback Triggered**: `{metrics.fallback_triggered}`",
                "",
            ]
        )

    if alerts:
        lines.append("## Alerts")
        for al in alerts:
            lines.append(f"- **[{al.severity.upper()}] {al.code}** (`{al.target}`): {al.message} — *{al.recommended_action}*")
        lines.append("")

    return "\n".join(lines)


def format_html_dossier(
    receipt: ForecastReceipt | None = None,
    snapshot: AsOfSnapshot | None = None,
    metrics: BacktestMetrics | None = None,
    alerts: list[AlertItem] | None = None,
) -> str:
    """Render a self-contained dark-mode HTML Fan-Chart & Calibration Dossier."""
    receipt_id = html.escape(receipt.receipt_id if receipt else "none")
    origin = html.escape(
        receipt.forecast_origin if receipt else (snapshot.forecast_origin if snapshot else "unknown")
    )
    model_mode = html.escape(receipt.model_mode if receipt else "n/a")
    p10 = receipt.project_p10_hours if receipt else 0.0
    p50 = receipt.project_p50_hours if receipt else 0.0
    p80 = receipt.project_p80_hours if receipt else 0.0
    p90 = receipt.project_p90_hours if receipt else 0.0
    ontime = f"{receipt.project_on_time_prob:.1%}" if receipt else "n/a"
    deadline = receipt.deadline_hours if receipt else 72.0
    leaks = snapshot.leaks_prevented if snapshot else (receipt.leaks_prevented if receipt else 0)

    # Build inline SVG horizontal fan chart for tasks
    svg_rows: list[str] = []
    tasks = receipt.task_forecasts if receipt else []
    max_scale = max([p90, deadline] + [t.p90_hours for t in tasks] + [10.0]) * 1.08
    chart_w = 720
    left_pad = 110
    plot_w = chart_w - left_pad - 30
    row_h = 30
    svg_h = max(140, len(tasks) * row_h + 55)

    def x_pos(val: float) -> float:
        return left_pad + (val / max_scale) * plot_w

    for idx, tf in enumerate(tasks):
        y = 26 + idx * row_h
        x10 = x_pos(tf.p10_hours)
        x50 = x_pos(tf.p50_hours)
        x80 = x_pos(tf.p80_hours)
        x90 = x_pos(tf.p90_hours)
        svg_rows.append(
            f'<text x="10" y="{y + 14}" fill="#cbd5e1" font-size="12" font-family="monospace">{html.escape(tf.task_id)}</text>'
            f'<rect x="{x10:.1f}" y="{y + 4}" width="{max(2.0, x90 - x10):.1f}" height="12" rx="4" fill="#6366f1" fill-opacity="0.28"/>'
            f'<rect x="{x10:.1f}" y="{y + 4}" width="{max(2.0, x80 - x10):.1f}" height="12" rx="4" fill="#818cf8" fill-opacity="0.48"/>'
            f'<circle cx="{x50:.1f}" cy="{y + 10}" r="4.5" fill="#fbbf24"/>'
            f'<text x="{x90 + 6:.1f}" y="{y + 14}" fill="#94a3b8" font-size="11" font-family="monospace">p50={tf.p50_hours:.0f}h / p90={tf.p90_hours:.0f}h</text>'
        )

    dl_x = x_pos(deadline)
    deadline_line = (
        f'<line x1="{dl_x:.1f}" y1="12" x2="{dl_x:.1f}" y2="{svg_h - 24}" '
        f'stroke="#f43f5e" stroke-width="2" stroke-dasharray="5,4"/>'
        f'<text x="{dl_x + 4:.1f}" y="18" fill="#fb7185" font-size="11" font-family="monospace">Deadline {deadline:.0f}h</text>'
    )

    task_rows_html = "\n".join(
        f"<tr>"
        f"<td><code>{html.escape(tf.task_id)}</code></td>"
        f"<td>{html.escape(tf.title)}</td>"
        f"<td><span class='pill'>{html.escape(tf.stage)}</span></td>"
        f"<td>{tf.censored_age_hours:.1f}h</td>"
        f"<td>{tf.p10_hours:.1f}h</td>"
        f"<td><b>{tf.p50_hours:.1f}h</b></td>"
        f"<td>{tf.p80_hours:.1f}h</td>"
        f"<td>{tf.p90_hours:.1f}h</td>"
        f"<td>{tf.on_time_prob:.0%}</td>"
        f"</tr>"
        for tf in tasks
    )

    storm_html = ""
    if receipt and receipt.storm_windows:
        items = "".join(
            f"<div class='alert {html.escape(sw.severity)}'><b>[{html.escape(sw.severity.upper())}]</b> {html.escape(sw.summary)}</div>"
            for sw in receipt.storm_windows[:6]
        )
        storm_html = f"<section class='card'><h2>Resource Storm Windows</h2>{items}</section>"

    cal_html = ""
    if metrics is not None:
        cal_html = f"""
        <section class='card'>
          <h2>Rolling-Origin Calibration Autopsy</h2>
          <div class='kpis'>
            <div class='kpi'><div class='lbl'>MAE (p50)</div><div class='val'>{metrics.mae_hours}h</div></div>
            <div class='kpi'><div class='lbl'>Baseline MAE</div><div class='val'>{metrics.baseline_mae_hours}h</div></div>
            <div class='kpi'><div class='lbl'>80% Coverage</div><div class='val'>{metrics.coverage_80:.1%}</div></div>
            <div class='kpi'><div class='lbl'>90% Coverage</div><div class='val'>{metrics.coverage_90:.1%}</div></div>
            <div class='kpi'><div class='lbl'>Brier Score</div><div class='val'>{metrics.brier_score:.4f}</div></div>
            <div class='kpi'><div class='lbl'>Fallback</div><div class='val'>{'ACTIVE' if metrics.fallback_triggered else 'OFF'}</div></div>
          </div>
        </section>
        """

    alerts_html = ""
    if alerts:
        al_items = "".join(
            f"<div class='alert {html.escape(a.severity)}'><b>{html.escape(a.code)}</b> ({html.escape(a.target)}): "
            f"{html.escape(a.message)} <span class='muted'>&rarr; {html.escape(a.recommended_action)}</span></div>"
            for a in alerts
        )
        alerts_html = f"<section class='card'><h2>Operational &amp; Calibration Alerts</h2>{al_items}</section>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Crystal Ball — Fan-Chart &amp; Calibration Dossier</title>
<style>
  :root {{ --bg:#0b1020; --card:#131a2e; --border:#25304d; --text:#e2e8f0; --muted:#94a3b8; --accent:#818cf8; --gold:#fbbf24; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font-family:system-ui,-apple-system,sans-serif; }}
  .wrap {{ max-width:1060px; margin:0 auto; }}
  header {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; margin-bottom:18px; }}
  h1 {{ margin:0; font-size:1.5rem; color:#f8fafc; }}
  h2 {{ margin:0 0 12px 0; font-size:1.08rem; color:#c7d2fe; }}
  .sub {{ color:var(--muted); font-size:0.9rem; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:16px 18px; margin-bottom:16px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:12px; }}
  .kpi {{ background:#0f1628; border:1px solid #1f2a44; border-radius:8px; padding:10px 12px; }}
  .lbl {{ font-size:0.76rem; color:var(--muted); text-transform:uppercase; letter-spacing:0.04em; }}
  .val {{ font-size:1.25rem; font-weight:700; color:var(--gold); margin-top:4px; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.9rem; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid #1f2a44; }}
  th {{ color:#a5b4fc; font-weight:600; }}
  .pill {{ background:#1e293b; border:1px solid #334155; border-radius:999px; padding:2px 8px; font-size:0.78rem; }}
  .alert {{ padding:8px 12px; border-radius:8px; margin-bottom:8px; background:#0f1628; border-left:4px solid #6366f1; font-size:0.9rem; }}
  .alert.warn, .alert.storm {{ border-left-color:#f59e0b; }}
  .alert.critical {{ border-left-color:#f43f5e; }}
  .muted {{ color:var(--muted); }}
  input.filter {{ background:#0f1628; color:var(--text); border:1px solid var(--border); border-radius:6px; padding:6px 10px; margin-bottom:10px; width:260px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Crystal Ball &mdash; Fan-Chart &amp; Calibration Dossier</h1>
      <div class="sub">Origin: <code>{origin}</code> &bull; Receipt: <code>{receipt_id}</code> &bull; Mode: <code>{model_mode}</code></div>
    </div>
    <div class="pill">Leaks Prevented: {leaks}</div>
  </header>

  <section class="card">
    <div class="kpis">
      <div class="kpi"><div class="lbl">Project p10</div><div class="val">{p10:.1f}h</div></div>
      <div class="kpi"><div class="lbl">Project p50 (ETA)</div><div class="val">{p50:.1f}h</div></div>
      <div class="kpi"><div class="lbl">Project p80</div><div class="val">{p80:.1f}h</div></div>
      <div class="kpi"><div class="lbl">Project p90</div><div class="val">{p90:.1f}h</div></div>
      <div class="kpi"><div class="lbl">On-Time Prob</div><div class="val">{ontime}</div></div>
    </div>
  </section>

  <section class="card">
    <h2>Task Uncertainty Fan Chart (p10&ndash;p90 bands, p50 marker)</h2>
    <svg viewBox="0 0 {chart_w} {svg_h}" width="100%" height="{svg_h}">
      {deadline_line}
      {''.join(svg_rows)}
    </svg>
  </section>

  {storm_html}
  {cal_html}
  {alerts_html}

  <section class="card">
    <h2>Active DAG Task Forecasts</h2>
    <input class="filter" type="text" placeholder="Filter tasks by ID or stage..." oninput="filterTasks(this.value)"/>
    <table id="taskTable">
      <thead><tr><th>ID</th><th>Title</th><th>Stage</th><th>Age</th><th>p10</th><th>p50</th><th>p80</th><th>p90</th><th>On-Time</th></tr></thead>
      <tbody>{task_rows_html}</tbody>
    </table>
  </section>
</div>
<script>
function filterTasks(q) {{
  const term = q.toLowerCase();
  const rows = document.querySelectorAll('#taskTable tbody tr');
  rows.forEach(r => {{
    r.style.display = r.innerText.toLowerCase().includes(term) ? '' : 'none';
  }});
}}
</script>
</body>
</html>"""


def render_output(
    fmt: str,
    receipt: ForecastReceipt | None = None,
    snapshot: AsOfSnapshot | None = None,
    metrics: BacktestMetrics | None = None,
    alerts: list[AlertItem] | None = None,
    use_color: bool = True,
    events_count: int = 0,
) -> str:
    """Dispatch output rendering across {text, json, jsonld, markdown, html}."""
    if fmt == "json":
        payload: dict[str, Any] = {}
        if snapshot is not None:
            payload["snapshot"] = snapshot.to_dict()
        if receipt is not None:
            payload["receipt"] = receipt.to_dict()
        if metrics is not None:
            payload["calibration"] = metrics.to_dict()
        if alerts is not None:
            payload["alerts"] = [a.to_dict() for a in alerts]
        return json.dumps(payload, indent=2, sort_keys=True)
    if fmt == "jsonld":
        return json.dumps(
            to_canonical_jsonld(receipt=receipt, metrics=metrics, events_count=events_count),
            indent=2,
            sort_keys=True,
        )
    if fmt == "markdown":
        return format_markdown_report(receipt=receipt, snapshot=snapshot, metrics=metrics, alerts=alerts)
    if fmt == "html":
        return format_html_dossier(receipt=receipt, snapshot=snapshot, metrics=metrics, alerts=alerts)
    return format_text_report(
        receipt=receipt, snapshot=snapshot, metrics=metrics, alerts=alerts, use_color=use_color
    )
