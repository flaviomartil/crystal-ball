"""Security & execution policy: read-only defaults, path containment, and digest-bound intents."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ActionIntent


class PolicyViolation(PermissionError):
    """Raised when an operation violates path containment or write policy."""


def resolve_safe_path(base_dir: Path, target: str | Path) -> Path:
    """Resolve target path and ensure it stays contained within base_dir."""
    base_resolved = Path(base_dir).resolve()
    candidate = Path(target)
    if not candidate.is_absolute():
        candidate = (base_resolved / candidate).resolve()
    else:
        candidate = candidate.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise PolicyViolation(
            f"Path containment blocked: '{candidate}' escapes workspace root '{base_resolved}'."
        ) from exc
    return candidate


def compute_payload_digest(payload: Any) -> str:
    """Compute canonical SHA-256 hex digest for any JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_action_intent(
    action: str,
    target_path: Path,
    payload: Any,
    dry_run: bool = False,
    approved: bool = True,
) -> ActionIntent:
    """Create a digest-bound ActionIntent for mutating operations."""
    return ActionIntent(
        action=action,
        target_path=str(target_path),
        payload_digest=compute_payload_digest(payload),
        dry_run=dry_run,
        approved=approved and not dry_run,
        created_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    )


def verify_action_intent(intent: ActionIntent, payload: Any) -> None:
    """Verify that an ActionIntent matches the payload digest and is authorized to execute."""
    if intent.dry_run:
        raise PolicyViolation(f"Dry-run active: '{intent.action}' cannot mutate '{intent.target_path}'.")
    if not intent.approved:
        raise PolicyViolation(f"Unapproved intent for '{intent.action}'.")
    actual_digest = compute_payload_digest(payload)
    if actual_digest != intent.payload_digest:
        raise PolicyViolation(
            f"Intent digest mismatch for '{intent.action}': expected {intent.payload_digest[:12]}, got {actual_digest[:12]}."
        )
