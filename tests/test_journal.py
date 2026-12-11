from __future__ import annotations

import json
import time
from pathlib import Path

from zerogen_comfy_nodes import journal as journal_module
from zerogen_comfy_nodes.journal import Journal


def test_a_lost_create_keeps_its_key_and_a_refusal_drops_it(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.json")
    first = journal.begin("k", "stub/still-1/generate")
    assert journal.begin("k", "stub/still-1/generate") == first  # no outcome recorded yet
    journal.refused("k", "insufficient_balance")
    assert journal.get("k")["status"] == "refused"
    assert journal.begin("k", "stub/still-1/generate") != first


def test_a_started_run_takes_a_new_key_next_time(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.json")
    first = journal.begin("k", "m")
    journal.started("k", "run_1", "running")
    journal.status("run_1", "failed")
    assert journal.get("k") | {"run_id": "run_1", "status": "failed"} == journal.get("k")
    assert journal.begin("k", "m") != first


def test_entries_survive_a_restart_and_old_ones_go(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "journal.json"
    Journal(path).begin("old", "m")
    stored = json.loads(path.read_text("utf-8"))
    stored["runs"]["old"]["updated_at"] = time.time() - journal_module.KEEP_SECONDS - 1
    path.write_text(json.dumps(stored), "utf-8")
    Journal(path).begin("new", "m")
    reopened = Journal(path)
    assert reopened.get("old") is None and reopened.get("new") is not None
    monkeypatch.setattr(journal_module, "KEEP_ENTRIES", 2)
    for key in ("a", "b", "c"):
        reopened.begin(key, "m")
    assert [reopened.get(k) is not None for k in ("new", "a", "b", "c")] == [
        False,
        False,
        True,
        True,
    ]


def test_a_damaged_journal_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "journal.json"
    path.write_text("{not json", "utf-8")
    assert Journal(path).get("k") is None
    Journal(path).begin("k", "m")
    assert Journal(path).get("k")["status"] == "creating"
