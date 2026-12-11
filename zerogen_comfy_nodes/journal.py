"""The run journal: what decides whether queuing a request again spends again (design section 5).

ComfyUI's cache forgets under memory pressure, on a restart and on `/free`, so the pack keeps its
own record, per ComfyUI user and API address, in `user/__zerogen/<user>/<address>/journal.json`.
Entries are keyed by `body.request_key`: the request and its variation.

- A run that succeeded, or partly succeeded, is reused for the same request and variation.
- A run still in flight, after a restart or a "let it finish" Cancel, is waited on again.
- A create whose response was lost is sent again with the same idempotency key, so the API
  returns the run it started instead of starting another.
- Runs that failed or were cancelled, and creates the API refused, are never reused: the next
  queue creates afresh with a new key. Never derive a key from the request: the API replays a
  key's first outcome for 24 hours, failures included.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .credentials import write_private

REUSED = ("succeeded", "partial")
IN_FLIGHT = ("queued", "running")
KEEP_SECONDS = 30 * 24 * 3600
KEEP_ENTRIES = 2000

_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def _lock(path: Path) -> threading.Lock:
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(path, threading.Lock())


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _lock(path)

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._load().get(key)
        return dict(entry) if entry else None

    def begin(self, key: str, model: str) -> str:
        """Records a create about to be sent, and returns its idempotency key: the key of a
        create whose outcome was never recorded, or a new one."""
        with self._lock:
            runs = self._load()
            entry = runs.get(key)
            if entry and entry.get("status") == "creating" and not entry.get("run_id"):
                idempotency_key = entry["idempotency_key"]
            else:
                idempotency_key = str(uuid.uuid4())
            runs[key] = {
                "idempotency_key": idempotency_key,
                "run_id": None,
                "status": "creating",
                "model": model,
                "created_at": time.time(),
                "updated_at": time.time(),
            }
            self._save(runs)
        return idempotency_key

    def started(self, key: str, run_id: str, status: str) -> None:
        self._update(key, run_id=run_id, status=status)

    def refused(self, key: str, code: str) -> None:
        """The API refused the create: nothing started, and the next queue uses a new key."""
        self._update(key, status="refused", error=code, idempotency_key=None)

    def status(self, run_id: str, status: str) -> None:
        with self._lock:
            runs = self._load()
            changed = False
            for entry in runs.values():
                if entry.get("run_id") == run_id and entry.get("status") != status:
                    entry["status"] = status
                    entry["updated_at"] = time.time()
                    changed = True
            if changed:
                self._save(runs)

    def forget(self, key: str) -> None:
        with self._lock:
            runs = self._load()
            if runs.pop(key, None) is not None:
                self._save(runs)

    # ------------------------------------------------------------------ storage
    def _update(self, key: str, **fields: Any) -> None:
        with self._lock:
            runs = self._load()
            entry = runs.setdefault(key, {"created_at": time.time()})
            entry.update(fields, updated_at=time.time())
            self._save(runs)

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        runs = data.get("runs") if isinstance(data, dict) else None
        return runs if isinstance(runs, dict) else {}

    def _save(self, runs: dict[str, dict[str, Any]]) -> None:
        cutoff = time.time() - KEEP_SECONDS
        kept = sorted(
            ((k, e) for k, e in runs.items() if e.get("updated_at", 0) >= cutoff),
            key=lambda item: item[1].get("updated_at", 0),
        )[-KEEP_ENTRIES:]
        write_private(self.path, json.dumps({"version": 1, "runs": dict(kept)}))
