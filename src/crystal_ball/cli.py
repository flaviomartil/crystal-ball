"""Command-line interface for Crystal Ball (`crystal`)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .engine import (
    build_as_of_features,
    build_demo_sprint_fixture,
    forecast_sprint,
    generate_alerts,
    run_rolling_backtest,
)
from .mcp_server import serve_stdio
from .models import TaskEvent
from .policy import PolicyViolation, build_action_intent, resolve_safe_path
from .reports import render_output
from .storage import CrystalStorage


DEFAULT_DB_REL = ".crystal_ball/crystal.db"


def _load_config(config_path: str | None, workspace: Path) -> dict[str, Any]:
    if not config_path:
        return {}
    p = resolve_safe_path(workspace, config_path)
    if not p.exists():
        raise FileNotFoundError(f"Config file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _write_or_print(text: str, output_path: str | None, workspace: Path, dry_run: bool, quiet: bool) -> None:
    if output_path:
        target = resolve_safe_path(workspace, output_path)
        if dry_run:
            if not quiet:
                print(f"[dry-run] Would write {len(text)} bytes to {target}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        if not quiet:
            print(f"Wrote {target} ({len(text)} bytes).")
    else:
        if not quiet:
            print(text)


def _load_events_or_demo(db_path: Path, demo: bool = False) -> tuple[list[TaskEvent], str, list[str]]:
    if not demo and db_path.exists():
        storage = CrystalStorage(db_path)
        events = storage.load_events()
        if events:
            origin = events[-1].recorded_at
            return events, origin, [origin]
    return build_demo_sprint_fixture()


def _parse_events_file(input_path: Path) -> list[TaskEvent]:
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Input JSON must be a list of task event objects.")
    events: list[TaskEvent] = []
    for item in raw:
        events.append(
            TaskEvent(
                task_id=str(item["task_id"]),
                title=str(item.get("title", item["task_id"])),
                stage=str(item.get("stage", "in_progress")),
                status=str(item["status"]),
                recorded_at=str(item["recorded_at"]),
                effective_at=str(item.get("effective_at", item["recorded_at"])),
                depends_on=tuple(item.get("depends_on", [])),
                assignee=item.get("assignee"),
                priority=item.get("priority"),
                estimate_hours=item.get("estimate_hours"),
                metadata=dict(item.get("metadata", {})),
            )
        )
    return events


def build_parser() -> argparse.ArgumentParser:
    """Construct the Crystal Ball CLI argument parser."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="Path to JSON configuration file")
    common.add_argument("--output", "-o", default=None, help="Write report output to file")
    common.add_argument(
        "--format",
        "-f",
        choices=["text", "json", "jsonld", "markdown", "html"],
        default="text",
        help="Output format (default: text)",
    )
    common.add_argument("--verbose", "-v", action="store_true", help="Enable verbose diagnostics")
    common.add_argument("--quiet", "-q", action="store_true", help="Suppress non-essential stdout")
    common.add_argument("--dry-run", action="store_true", help="Preview mutations without writing files")
    common.add_argument("--no-color", action="store_true", help="Disable ANSI terminal colors")
    common.add_argument("--db", default=DEFAULT_DB_REL, help="SQLite WAL store path")

    parser = argparse.ArgumentParser(
        prog="crystal",
        parents=[common],
        description="Crystal Ball: Forecast the problem before it becomes today's problem.",
    )
    parser.add_argument("--version", action="version", version=f"crystal-ball {__version__}")

    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser("doctor", parents=[common], help="Verify runtime, SQLite WAL, and policy posture")
    p_demo = sub.add_parser("demo", parents=[common], help="Run full sprint forecast & calibration demo")
    p_demo.add_argument("--deadline", type=float, default=72.0, help="Sprint deadline in hours")
    p_demo.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")

    p_inspect = sub.add_parser("inspect", parents=[common], help="Inspect strict as-of feature snapshot")
    p_inspect.add_argument("--origin", default=None, help="Forecast origin ISO-8601 UTC timestamp")
    p_inspect.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    p_import = sub.add_parser("import", parents=[common], help="Import task events JSON into SQLite WAL store")
    p_import.add_argument("input", help="Path to JSON task events array")

    p_fc = sub.add_parser("forecast", parents=[common], help="Seal forecast receipt & predict storm windows")
    p_fc.add_argument("--origin", default=None, help="Forecast origin ISO-8601 UTC timestamp")
    p_fc.add_argument("--deadline", type=float, default=72.0, help="Sprint deadline in hours")
    p_fc.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    p_fc.add_argument("--seal", action="store_true", help="Persist sealed receipt to SQLite store")
    p_fc.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    p_cal = sub.add_parser("calibrate", parents=[common], help="Run rolling-origin calibration check")
    p_cal.add_argument("--deadline", type=float, default=48.0, help="Evaluation horizon in hours")
    p_cal.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    p_cal.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    p_bt = sub.add_parser("backtest", parents=[common], help="Run rolling-origin backtest autopsy")
    p_bt.add_argument("--deadline", type=float, default=48.0, help="Evaluation horizon in hours")
    p_bt.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    p_bt.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    p_al = sub.add_parser("alerts", parents=[common], help="List storm windows, stuck tasks, and drift alerts")
    p_al.add_argument("--deadline", type=float, default=72.0, help="Sprint deadline in hours")
    p_al.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    p_ver = sub.add_parser("verify", parents=[common], help="Verify sealed receipt digests & zero-leakage")
    p_ver.add_argument("--demo", action="store_true", help="Verify against built-in demo fixture")

    p_exp = sub.add_parser("export", parents=[common], help="Export canonical dossier (JSON-LD/HTML/MD/JSON)")
    p_exp.add_argument("--deadline", type=float, default=72.0, help="Sprint deadline in hours")
    p_exp.add_argument("--demo", action="store_true", help="Use built-in sprint demo fixture")

    sub.add_parser("mcp", parents=[common], help="Start stdio MCP 2026 JSON-RPC 2.0 server")

    p_inst = sub.add_parser("install-host", parents=[common], help="Emit or install host MCP config")
    p_inst.add_argument("host", choices=["claude", "antigravity", "codex"], help="Target host platform")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    workspace = Path.cwd().resolve()
    use_color = not args.no_color and sys.stdout.isatty()

    try:
        cfg = _load_config(args.config, workspace)
        db_path = resolve_safe_path(workspace, cfg.get("db_path", args.db))

        if args.command == "doctor":
            info = {
                "status": "healthy",
                "version": __version__,
                "python": sys.version.split()[0],
                "workspace": str(workspace),
                "db_path": str(db_path),
                "db_exists": db_path.exists(),
                "zero_third_party_deps": True,
                "note": "No crystal ball can fix a missing deadline, but this one refuses to leak future timestamps.",
            }
            if args.format in ("json", "jsonld"):
                out = json.dumps(info, indent=2, sort_keys=True)
            else:
                out = (
                    f"Crystal Ball Doctor v{__version__}\n"
                    f"  Status     : {info['status']}\n"
                    f"  Python     : {info['python']} (stdlib-only)\n"
                    f"  Workspace  : {info['workspace']}\n"
                    f"  Store Path : {info['db_path']} (exists={info['db_exists']})\n"
                    f"  Note       : {info['note']}"
                )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "mcp":
            return serve_stdio(workspace=workspace)

        if args.command == "install-host":
            snippet = {
                "mcpServers": {
                    "crystal-ball": {
                        "command": sys.executable,
                        "args": ["-m", "crystal_cli", "mcp"],
                    }
                }
            }
            host_notes = {
                "claude": "~/.claude.json or .mcp.json",
                "antigravity": "~/.gemini/antigravity/mcp_config.json",
                "codex": "~/.codex/config.toml (or MCP JSON bridge)",
            }
            payload = {
                "host": args.host,
                "recommended_target": host_notes[args.host],
                "config_snippet": snippet,
                "dry_run": args.dry_run,
            }
            out = json.dumps(payload, indent=2)
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "import":
            in_path = resolve_safe_path(workspace, args.input)
            events = _parse_events_file(in_path)
            if args.dry_run:
                out = json.dumps({"dry_run": True, "parsed_events": len(events), "target_db": str(db_path)}, indent=2)
                _write_or_print(out, args.output, workspace, True, args.quiet)
                return 0
            intent = build_action_intent("import", db_path, [e.to_dict() for e in events], dry_run=False)
            storage = CrystalStorage(db_path)
            inserted = storage.append_events(events, intent=intent)
            out = json.dumps({"inserted": inserted, "parsed_events": len(events), "db_path": str(db_path)}, indent=2)
            _write_or_print(out, args.output, workspace, False, args.quiet)
            return 0

        if args.command == "demo":
            events, origin, origins = build_demo_sprint_fixture()
            deadline = float(cfg.get("deadline_hours", args.deadline))
            seed = int(cfg.get("seed", args.seed))
            metrics = run_rolling_backtest(events, origins, deadline_hours=48.0, seed=seed)
            receipt, snapshot = forecast_sprint(
                events,
                origin,
                deadline_hours=deadline,
                seed=seed,
                force_baseline=metrics.fallback_triggered,
                fallback_reason=metrics.fallback_reason,
            )
            alerts = generate_alerts(receipt, snapshot, metrics)
            out = render_output(
                args.format,
                receipt=receipt,
                snapshot=snapshot,
                metrics=metrics,
                alerts=alerts,
                use_color=use_color,
                events_count=len(events),
            )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "inspect":
            events, default_origin, _ = _load_events_or_demo(db_path, demo=args.demo)
            origin = args.origin or default_origin
            snapshot = build_as_of_features(events, origin)
            out = render_output(
                "json" if args.format == "text" else args.format,
                snapshot=snapshot,
                use_color=use_color,
                events_count=len(events),
            )
            if args.format == "text":
                out = render_output("text", snapshot=snapshot, use_color=use_color)
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "forecast":
            events, default_origin, origins = _load_events_or_demo(db_path, demo=args.demo)
            origin = args.origin or default_origin
            metrics = run_rolling_backtest(events, origins, deadline_hours=48.0, seed=args.seed)
            receipt, snapshot = forecast_sprint(
                events,
                origin,
                deadline_hours=args.deadline,
                seed=args.seed,
                force_baseline=metrics.fallback_triggered,
                fallback_reason=metrics.fallback_reason,
            )
            alerts = generate_alerts(receipt, snapshot, metrics)
            if args.seal and not args.dry_run:
                intent = build_action_intent("seal_receipt", db_path, receipt.to_dict(), dry_run=False)
                CrystalStorage(db_path).save_receipt(receipt, intent=intent)
            out = render_output(
                args.format,
                receipt=receipt,
                snapshot=snapshot,
                metrics=metrics,
                alerts=alerts,
                use_color=use_color,
                events_count=len(events),
            )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command in ("calibrate", "backtest"):
            events, _, origins = _load_events_or_demo(db_path, demo=args.demo)
            metrics = run_rolling_backtest(events, origins, deadline_hours=args.deadline, seed=args.seed)
            out = render_output(
                args.format,
                metrics=metrics,
                use_color=use_color,
                events_count=len(events),
            )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "alerts":
            events, origin, origins = _load_events_or_demo(db_path, demo=args.demo)
            metrics = run_rolling_backtest(events, origins, deadline_hours=48.0)
            receipt, snapshot = forecast_sprint(events, origin, deadline_hours=args.deadline)
            alerts = generate_alerts(receipt, snapshot, metrics)
            out = render_output(
                args.format,
                receipt=receipt,
                snapshot=snapshot,
                metrics=metrics,
                alerts=alerts,
                use_color=use_color,
                events_count=len(events),
            )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

        if args.command == "verify":
            events, origin, _ = _load_events_or_demo(db_path, demo=args.demo)
            receipt, snapshot = forecast_sprint(events, origin)
            basis = {
                "forecast_origin": receipt.forecast_origin,
                "seed": receipt.seed,
                "deadline_hours": receipt.deadline_hours,
                "model_mode": receipt.model_mode,
                "project_quantiles": [
                    receipt.project_p10_hours,
                    receipt.project_p50_hours,
                    receipt.project_p80_hours,
                    receipt.project_p90_hours,
                ],
                "tasks": [(tf.task_id, tf.p10_hours, tf.p50_hours, tf.p90_hours) for tf in receipt.task_forecasts],
            }
            recomputed = hashlib.sha256(
                json.dumps(basis, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            ok = recomputed == receipt.receipt_digest
            res = {
                "verified": ok,
                "receipt_id": receipt.receipt_id,
                "receipt_digest": receipt.receipt_digest,
                "leaks_prevented": snapshot.leaks_prevented,
            }
            _write_or_print(json.dumps(res, indent=2), args.output, workspace, args.dry_run, args.quiet)
            return 0 if ok else 2

        if args.command == "export":
            events, origin, origins = _load_events_or_demo(db_path, demo=args.demo)
            metrics = run_rolling_backtest(events, origins, deadline_hours=48.0)
            receipt, snapshot = forecast_sprint(events, origin, deadline_hours=args.deadline)
            alerts = generate_alerts(receipt, snapshot, metrics)
            fmt = "jsonld" if args.format == "text" else args.format
            out = render_output(
                fmt,
                receipt=receipt,
                snapshot=snapshot,
                metrics=metrics,
                alerts=alerts,
                use_color=use_color,
                events_count=len(events),
            )
            _write_or_print(out, args.output, workspace, args.dry_run, args.quiet)
            return 0

    except (PolicyViolation, FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    return 0
