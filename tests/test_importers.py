"""Tests for the zero-dependency GitHub Projects and Linear CSV importers."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from crystal_ball.cli import main as cli_main
from crystal_ball.engine import build_as_of_features
from crystal_ball.importers import (
    load_events,
    parse_csv_events,
    parse_github_projects_csv,
    parse_json_events,
    parse_linear_csv,
)
from crystal_ball.storage import CrystalStorage


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORIGIN = "2026-02-04T00:00:00Z"


class TestCsvImporters(unittest.TestCase):
    def test_github_projects_history_import(self) -> None:
        events = load_events(FIXTURES / "github_projects_history.csv")
        self.assertEqual(len(events), 6)

        first = events[0]
        self.assertEqual(first.task_id, "101")
        self.assertEqual(first.title, "Build parser")
        self.assertEqual(first.status, "in_progress")
        self.assertEqual(first.stage, "in_progress")
        self.assertEqual(first.recorded_at, "2026-02-01T09:05:00Z")
        self.assertEqual(first.effective_at, "2026-02-01T09:00:00Z")
        self.assertEqual(first.assignee, "alice")
        self.assertEqual(first.priority, "P1")
        self.assertEqual(first.estimate_hours, 8.0)
        self.assertEqual(first.metadata["source"], "github")

        done = events[2]
        self.assertEqual(done.task_id, "101")
        self.assertEqual(done.status, "done")
        self.assertEqual(done.recorded_at, "2026-02-03T16:15:00Z")
        self.assertEqual(done.effective_at, "2026-02-03T16:00:00Z")

        blocked = events[3]
        self.assertEqual(blocked.task_id, "102")
        self.assertEqual(blocked.status, "queued")
        self.assertEqual(blocked.depends_on, ("101",))

    def test_linear_history_import(self) -> None:
        events = load_events(FIXTURES / "linear_history.csv")
        self.assertEqual(len(events), 6)

        first = events[0]
        self.assertEqual(first.task_id, "ENG-1")
        self.assertEqual(first.status, "in_progress")
        self.assertEqual(first.recorded_at, "2026-02-01T10:00:00Z")
        self.assertEqual(first.effective_at, "2026-02-01T10:00:00Z")
        self.assertEqual(first.priority, "P1")
        self.assertEqual(first.estimate_hours, 5.0)
        self.assertEqual(first.metadata["source"], "linear")

        done = events[2]
        self.assertEqual(done.status, "done")
        self.assertEqual(done.recorded_at, "2026-02-03T10:00:00Z")
        self.assertEqual(done.effective_at, "2026-02-03T10:00:00Z")

        queued = events[3]
        self.assertEqual(queued.task_id, "ENG-2")
        self.assertEqual(queued.status, "queued")
        self.assertEqual(queued.depends_on, ("ENG-1",))

    def test_csv_history_enforces_zero_lookahead(self) -> None:
        for fixture in ("github_projects_history.csv", "linear_history.csv"):
            with self.subTest(fixture=fixture):
                events = load_events(FIXTURES / fixture)
                snapshot = build_as_of_features(events, ORIGIN)
                self.assertEqual(snapshot.total_events_seen, 6)
                self.assertEqual(snapshot.leaks_prevented, 1)
                self.assertEqual(snapshot.completed_count, 1)
                self.assertEqual(snapshot.active_count, 1)
                self.assertEqual(
                    {task.task_id for task in snapshot.tasks},
                    {"101", "102"} if fixture.startswith("github") else {"ENG-1", "ENG-2"},
                )

    def test_generic_snake_case_headers(self) -> None:
        csv_text = (
            "task_id,title,status,stage,recorded_at,effective_at,depends_on\n"
            "T1,Demo task,Done,done,2026-01-01T00:00:00Z,2026-01-01T00:00:00Z,\n"
        )
        events = parse_csv_events(csv_text)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].task_id, "T1")
        self.assertEqual(events[0].status, "done")
        self.assertEqual(events[0].recorded_at, "2026-01-01T00:00:00Z")

    def test_source_specific_helpers(self) -> None:
        github = parse_github_projects_csv(FIXTURES / "github_projects_history.csv")
        linear = parse_linear_csv(FIXTURES / "linear_history.csv")
        self.assertEqual(github[0].metadata["source"], "github")
        self.assertEqual(linear[0].metadata["source"], "linear")

    def test_invalid_timestamp_rejected(self) -> None:
        csv_text = "Issue,Title,Status,Updated At\n1,X,Done,not-a-date\n"
        with self.assertRaisesRegex(ValueError, "Row 2: invalid recorded_at timestamp"):
            parse_csv_events(csv_text, source="github")

    def test_json_loader_still_supported(self) -> None:
        payload = [
            {
                "task_id": "J1",
                "title": "JSON task",
                "stage": "in_progress",
                "status": "in_progress",
                "recorded_at": "2026-01-01T00:00:00Z",
                "effective_at": "2026-01-01T00:00:00Z",
            }
        ]
        events = parse_json_events(json.dumps(payload))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].task_id, "J1")

    def test_cli_import_csv_into_storage(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            shutil.copy(FIXTURES / "github_projects_history.csv", root / "history.csv")
            previous = Path.cwd()
            os.chdir(root)
            try:
                rc = cli_main(["--no-color", "import", "history.csv", "--db", "events.db", "--quiet"])
            finally:
                os.chdir(previous)

            self.assertEqual(rc, 0)
            stored = CrystalStorage(root / "events.db").load_events()
            self.assertEqual(len(stored), 6)
            self.assertEqual(stored[0].task_id, "101")


if __name__ == "__main__":
    unittest.main()
