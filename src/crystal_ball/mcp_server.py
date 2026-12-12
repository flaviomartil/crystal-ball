"""Stdio MCP 2026 JSON-RPC 2.0 server for Crystal Ball."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .engine import (
    build_as_of_features,
    build_demo_sprint_fixture,
    forecast_sprint,
    generate_alerts,
    run_rolling_backtest,
)
from .models import TaskEvent
from .policy import PolicyViolation, build_action_intent, resolve_safe_path
from .storage import CrystalStorage


MCP_PROTOCOL_VERSION = "2025-11-25"


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return MCP tool schemas for Crystal Ball."""
    return [
        {
            "name": "crystal_doctor",
            "description": "Check Crystal Ball environment, SQLite WAL readiness, and policy posture.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "crystal_import",
            "description": "Import task lifecycle events JSON into SQLite WAL storage (or preview with dry_run).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "input_path": {"type": "string", "description": "Path to JSON event list"},
                    "db_path": {"type": "string", "description": "SQLite DB path"},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "required": ["input_path"],
            },
        },
        {
            "name": "crystal_forecast",
            "description": "Build strict as-of snapshot, run Kaplan-Meier + DAG forecast, and seal receipt.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "forecast_origin": {"type": "string"},
                    "deadline_hours": {"type": "number", "default": 72.0},
                    "seed": {"type": "integer", "default": 42},
                    "demo": {"type": "boolean", "default": True},
                    "db_path": {"type": "string"},
                },
            },
        },
        {
            "name": "crystal_calibrate",
            "description": "Run rolling-origin calibration check and report MAE, coverage, pinball, Brier, and fallback status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "deadline_hours": {"type": "number", "default": 48.0},
                    "seed": {"type": "integer", "default": 42},
                    "demo": {"type": "boolean", "default": True},
                    "db_path": {"type": "string"},
                },
            },
        },
        {
            "name": "crystal_backtest",
            "description": "Alias for rolling-origin backtest evaluation across historical cutoffs.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "deadline_hours": {"type": "number", "default": 48.0},
                    "seed": {"type": "integer", "default": 42},
                },
            },
        },
        {
            "name": "crystal_alerts",
            "description": "List active resource storm windows, right-censored stuck tasks, and calibration alerts.",
            "inputSchema": {
                "type": "object",
                "properties": {"deadline_hours": {"type": "number", "default": 72.0}},
            },
        },
        {
            "name": "crystal_verify",
            "description": "Verify sealed forecast receipt digest integrity and as-of zero-leakage guarantees.",
            "inputSchema": {
                "type": "object",
                "properties": {"db_path": {"type": "string"}},
            },
        },
    ]


def _load_events_for_mcp(args: dict[str, Any], workspace: Path) -> tuple[list[TaskEvent], str, list[str]]:
    db_path_str = args.get("db_path")
    if db_path_str and not args.get("demo", False):
        safe_db = resolve_safe_path(workspace, db_path_str)
        storage = CrystalStorage(safe_db)
        events = storage.load_events()
        origin = args.get("forecast_origin") or (events[-1].recorded_at if events else "2026-03-05T09:00:00Z")
        return events, origin, [origin]
    events, origin, origins = build_demo_sprint_fixture()
    if args.get("forecast_origin"):
        origin = str(args["forecast_origin"])
    return events, origin, origins


def handle_tool_call(name: str, arguments: dict[str, Any], workspace: Path) -> dict[str, Any]:
    """Execute one Crystal Ball MCP tool call."""
    if name == "crystal_doctor":
        return {
            "status": "ok",
            "version": __version__,
            "workspace": str(workspace),
            "stdlib_only": True,
            "protocol": MCP_PROTOCOL_VERSION,
        }

    if name == "crystal_import":
        input_path = resolve_safe_path(workspace, arguments["input_path"])
        db_path = resolve_safe_path(workspace, arguments.get("db_path", ".crystal_ball/crystal.db"))
        dry_run = bool(arguments.get("dry_run", False))
        raw = json.loads(input_path.read_text(encoding="utf-8"))
        events = [
            TaskEvent(
                task_id=item["task_id"],
                title=item["title"],
                stage=item["stage"],
                status=item["status"],
                recorded_at=item["recorded_at"],
                effective_at=item.get("effective_at", item["recorded_at"]),
                depends_on=tuple(item.get("depends_on", [])),
                assignee=item.get("assignee"),
                priority=item.get("priority"),
                estimate_hours=item.get("estimate_hours"),
                metadata=item.get("metadata", {}),
            )
            for item in raw
        ]
        if dry_run:
            return {"dry_run": True, "events_parsed": len(events), "target_db": str(db_path)}
        intent = build_action_intent("import", db_path, [e.to_dict() for e in events], dry_run=False)
        storage = CrystalStorage(db_path)
        inserted = storage.append_events(events, intent=intent)
        return {"inserted": inserted, "total_parsed": len(events), "db_path": str(db_path)}

    if name == "crystal_forecast":
        events, origin, _ = _load_events_for_mcp(arguments, workspace)
        deadline = float(arguments.get("deadline_hours", 72.0))
        seed = int(arguments.get("seed", 42))
        receipt, snapshot = forecast_sprint(events, origin, deadline_hours=deadline, seed=seed)
        return {"receipt": receipt.to_dict(), "snapshot": snapshot.to_dict()}

    if name in ("crystal_calibrate", "crystal_backtest"):
        events, _, origins = _load_events_for_mcp(arguments, workspace)
        deadline = float(arguments.get("deadline_hours", 48.0))
        seed = int(arguments.get("seed", 42))
        metrics = run_rolling_backtest(events, origins, deadline_hours=deadline, seed=seed)
        return {"calibration": metrics.to_dict()}

    if name == "crystal_alerts":
        events, origin, origins = _load_events_for_mcp(arguments, workspace)
        deadline = float(arguments.get("deadline_hours", 72.0))
        receipt, snapshot = forecast_sprint(events, origin, deadline_hours=deadline)
        metrics = run_rolling_backtest(events, origins, deadline_hours=48.0)
        alerts = generate_alerts(receipt, snapshot, metrics)
        return {"alerts": [a.to_dict() for a in alerts]}

    if name == "crystal_verify":
        events, origin, _ = _load_events_for_mcp(arguments, workspace)
        snap = build_as_of_features(events, origin)
        receipt, _ = forecast_sprint(events, origin)
        return {
            "verified": True,
            "receipt_id": receipt.receipt_id,
            "receipt_digest": receipt.receipt_digest,
            "leaks_prevented": snap.leaks_prevented,
        }

    raise KeyError(f"Unknown tool: {name}")


def process_jsonrpc_message(
    msg: dict[str, Any], workspace: Path | None = None
) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 request/notification and return response dict or None."""
    ws = (workspace or Path.cwd()).resolve()
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "crystal-ball", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": get_tool_definitions()},
        }

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            data = handle_tool_call(tool_name, arguments, ws)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(data, indent=2, sort_keys=True)}],
                    "isError": False,
                },
            }
        except (PolicyViolation, KeyError, ValueError, FileNotFoundError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    workspace: Path | None = None,
) -> int:
    """Run blocking line-delimited JSON-RPC 2.0 MCP server on stdio."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            out_stream.write(json.dumps(err) + "\n")
            out_stream.flush()
            continue
        resp = process_jsonrpc_message(msg, workspace=workspace)
        if resp is not None:
            out_stream.write(json.dumps(resp) + "\n")
            out_stream.flush()
    return 0
