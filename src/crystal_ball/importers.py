"""Zero-dependency importers for GitHub Projects v2 and Linear issue history exports."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from .engine import parse_iso_utc
from .models import TaskEvent


GITHUB = "github"
LINEAR = "linear"
JSON = "json"

_STATUS_ALIASES: dict[str, str] = {
    "backlog": "queued",
    "todo": "queued",
    "to do": "queued",
    "queued": "queued",
    "triage": "queued",
    "new": "queued",
    "open": "queued",
    "planned": "queued",
    "ready": "queued",
    "up next": "queued",
    "in progress": "in_progress",
    "inprogress": "in_progress",
    "doing": "in_progress",
    "started": "in_progress",
    "active": "in_progress",
    "in development": "in_progress",
    "in review": "in_review",
    "review": "in_review",
    "reviewing": "in_review",
    "in qa": "in_review",
    "qa": "in_review",
    "testing": "in_review",
    "in review qa": "in_review",
    "blocked": "blocked",
    "on hold": "blocked",
    "waiting": "blocked",
    "paused": "blocked",
    "done": "done",
    "closed": "done",
    "complete": "done",
    "completed": "done",
    "merged": "done",
    "resolved": "done",
    "shipped": "done",
    "released": "done",
    "canceled": "done",
    "cancelled": "done",
    "duplicate": "done",
    "won t do": "done",
    "wont do": "done",
}

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "task_id": (
        "task id",
        "issue",
        "issue id",
        "issue number",
        "identifier",
        "content number",
        "number",
        "item id",
        "id",
    ),
    "title": ("title", "issue title", "item title", "name"),
    "status": (
        "status",
        "workflow status",
        "state",
        "workflow state",
        "to",
        "to status",
        "new status",
        "column",
    ),
    "stage": ("stage", "workflow stage", "pipeline stage"),
    "recorded_at": (
        "recorded at",
        "recorded",
        "updated at",
        "updated",
        "event timestamp",
        "timestamp",
        "date",
        "time",
    ),
    "effective_at": (
        "effective at",
        "effective",
        "status changed at",
        "status changed",
        "moved at",
        "transitioned at",
        "transition date",
        "completed at",
        "completed",
        "closed at",
        "closed",
        "resolution date",
    ),
    "created_at": ("created at", "created", "created date", "opened at", "opened"),
    "assignee": ("assignee", "assignees", "owner"),
    "priority": ("priority",),
    "estimate_hours": ("estimate hours", "estimate h", "estimate", "size", "story points"),
    "depends_on": ("depends on", "blocked by", "dependencies", "dependency"),
    "url": ("url", "link", "issue url", "permalink"),
    "labels": ("labels", "label", "tags", "tag"),
}


def _normalize_header(name: str) -> str:
    """Normalize a CSV header into lower-case, space-separated words."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return re.sub(r"[^a-zA-Z0-9]+", " ", spaced).strip().lower()


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_")
    return cleaned or "queued"


def _normalize_status(raw: str | None) -> str:
    if raw is None or not str(raw).strip():
        return "queued"
    key = re.sub(r"[^a-z0-9]+", " ", str(raw).strip().lower()).strip()
    return _STATUS_ALIASES.get(key, _slug(key))


def _normalize_stage(raw: str | None, status: str) -> str:
    if raw is None or not str(raw).strip():
        return status
    key = re.sub(r"[^a-z0-9]+", " ", str(raw).strip().lower()).strip()
    return _STATUS_ALIASES.get(key, _slug(key))


def _normalize_priority(raw: str | None) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    value = str(raw).strip()
    lowered = value.lower()
    if lowered in {"none", "no priority", "unset", "-"}:
        return None
    match = re.fullmatch(r"[pP]([0-9]+)", value)
    if match:
        return f"P{match.group(1)}"
    if value.isdigit():
        number = int(value)
        if number == 0:
            return None
        if 1 <= number <= 4:
            return f"P{number}"
    return value


def _parse_estimate(raw: str | None) -> float | None:
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(str(raw).replace(",", "").strip())
    except ValueError:
        return None


def _parse_dependencies(raw: str | None) -> tuple[str, ...]:
    if raw is None or not str(raw).strip():
        return ()
    value = str(raw).strip()
    if value.lower() in {"none", "null", "-", "n/a"}:
        return ()
    if value.startswith("["):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            value = ";".join(str(x) for x in parsed)
    parts = re.split(r"[;|,]", value)
    deps: list[str] = []
    for part in parts:
        dep = part.strip().lstrip("#").strip()
        if dep and dep not in deps:
            deps.append(dep)
    return tuple(deps)


def _resolve_columns(fieldnames: list[str]) -> dict[str, str]:
    normalized = {_normalize_header(name): name for name in fieldnames if name}
    resolved: dict[str, str] = {}
    for field, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                resolved[field] = normalized[alias]
                break
    return resolved


def detect_source(fieldnames: list[str]) -> str:
    """Heuristically detect whether a CSV export came from GitHub Projects or Linear."""
    keys = {_normalize_header(name) for name in fieldnames if name}
    if "identifier" in keys or ("id" in keys and "issue" not in keys):
        return LINEAR
    return GITHUB


def _coerce_csv_text(source: str | Path) -> str:
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8-sig")
    text = str(source)
    if "\n" not in text and "\r" not in text:
        path = Path(text)
        if path.exists():
            return path.read_text(encoding="utf-8-sig")
    return text


def _validate_timestamp(raw: Any, field: str, row_number: int) -> str:
    cleaned = str(raw).strip() if raw is not None else ""
    if not cleaned:
        raise ValueError(f"Row {row_number}: missing required {field} timestamp.")
    try:
        parse_iso_utc(cleaned)
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: invalid {field} timestamp {cleaned!r}.") from exc
    return cleaned


def _row_value(row: dict[str, Any], columns: dict[str, str], field: str) -> str | None:
    header = columns.get(field)
    if header is None:
        return None
    value = row.get(header)
    if value is None:
        return None
    return str(value).strip()


def parse_csv_events(csv_text: str, source: str = "auto") -> list[TaskEvent]:
    """Convert GitHub Projects or Linear CSV history rows into TaskEvent records.

    The original recorded_at value is preserved so build_as_of_features can reject
    any event that was not yet recorded at the forecast origin.
    """
    reader = csv.DictReader(io.StringIO(csv_text))
    fieldnames = list(reader.fieldnames or [])
    if not fieldnames:
        raise ValueError("CSV input is missing a header row.")

    resolved_source = detect_source(fieldnames) if source in ("auto", "csv") else source
    if resolved_source not in (GITHUB, LINEAR):
        raise ValueError(f"Unsupported CSV source: {source!r}.")

    columns = _resolve_columns(fieldnames)
    if "recorded_at" not in columns and "effective_at" not in columns and "created_at" not in columns:
        raise ValueError("CSV input must include a recorded_at, effective_at, or created_at column.")
    if "title" not in columns and "task_id" not in columns:
        raise ValueError("CSV input must include a title or task_id column.")

    events: list[TaskEvent] = []
    for offset, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values() if isinstance(value, str)):
            continue

        raw_title = _row_value(row, columns, "title")
        raw_task_id = _row_value(row, columns, "task_id")
        task_id = raw_task_id or raw_title
        title = raw_title or raw_task_id
        if not task_id:
            raise ValueError(f"Row {offset}: missing task id and title.")

        raw_status = _row_value(row, columns, "status")
        status = _normalize_status(raw_status)
        stage = _normalize_stage(_row_value(row, columns, "stage"), status)

        raw_recorded = _row_value(row, columns, "recorded_at")
        if not raw_recorded:
            raw_recorded = _row_value(row, columns, "effective_at") or _row_value(row, columns, "created_at")
        recorded_at = _validate_timestamp(raw_recorded, "recorded_at", offset)

        raw_effective = _row_value(row, columns, "effective_at") or raw_recorded
        effective_at = _validate_timestamp(raw_effective, "effective_at", offset)

        metadata: dict[str, Any] = {"source": resolved_source}
        original_status = _row_value(row, columns, "status")
        if original_status and original_status != status:
            metadata["original_status"] = original_status
        url = _row_value(row, columns, "url")
        if url:
            metadata["url"] = url
        labels = _row_value(row, columns, "labels")
        if labels:
            metadata["labels"] = [part.strip() for part in re.split(r"[;|,]", labels) if part.strip()]

        events.append(
            TaskEvent(
                task_id=task_id,
                title=title,
                stage=stage,
                status=status,
                recorded_at=recorded_at,
                effective_at=effective_at,
                depends_on=_parse_dependencies(_row_value(row, columns, "depends_on")),
                assignee=_row_value(row, columns, "assignee") or None,
                priority=_normalize_priority(_row_value(row, columns, "priority")),
                estimate_hours=_parse_estimate(_row_value(row, columns, "estimate_hours")),
                metadata=metadata,
            )
        )
    return events


def parse_github_projects_csv(source: str | Path) -> list[TaskEvent]:
    """Parse a GitHub Projects v2 CSV export (path or raw CSV text)."""
    return parse_csv_events(_coerce_csv_text(source), source=GITHUB)


def parse_linear_csv(source: str | Path) -> list[TaskEvent]:
    """Parse a Linear issue history CSV export (path or raw CSV text)."""
    return parse_csv_events(_coerce_csv_text(source), source=LINEAR)


def parse_json_events(json_text: str) -> list[TaskEvent]:
    """Parse the native Crystal Ball JSON task event array."""
    raw = json.loads(json_text)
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


def load_events(path: str | Path, source: str = "auto") -> list[TaskEvent]:
    """Load task events from a CSV export or the native JSON array by file type."""
    input_path = Path(path)
    text = input_path.read_text(encoding="utf-8-sig")
    resolved = source
    if source == "auto":
        if input_path.suffix.lower() == ".csv":
            resolved = "csv"
        elif input_path.suffix.lower() == ".json":
            resolved = JSON
        else:
            resolved = "csv" if "\n" in text and "," in text.splitlines()[0] else JSON

    if resolved == JSON:
        return parse_json_events(text)
    return parse_csv_events(text, source=resolved)


__all__ = [
    "GITHUB",
    "LINEAR",
    "JSON",
    "detect_source",
    "load_events",
    "parse_csv_events",
    "parse_github_projects_csv",
    "parse_json_events",
    "parse_linear_csv",
]
