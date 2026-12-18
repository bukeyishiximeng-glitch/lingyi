"""Local translation session history storage."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


def current_timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class HistoryStore:
    """Store one record per translation session in a local JSON file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._sessions: list[dict[str, Any]] | None = None

    def list_sessions(self) -> list[dict[str, Any]]:
        if self._sessions is None:
            self._sessions = self._load()
        return list(self._sessions)

    def create_session(
        self,
        *,
        my_language: str,
        other_language: str,
        started_at: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": uuid.uuid4().hex,
            "started_at": started_at or current_timestamp(),
            "ended_at": None,
            "my_language": my_language,
            "other_language": other_language,
            "entries": [],
        }

    def add_entry(
        self,
        session: dict[str, Any],
        *,
        speaker: str,
        session_time: float,
        original: str,
        translated: str,
        source_language: str,
        target_language: str,
    ) -> None:
        session["entries"].append(
            {
                "speaker": speaker,
                "session_time": round(float(session_time), 2),
                "original": original,
                "translated": translated,
                "source_language": source_language,
                "target_language": target_language,
            }
        )

    def finish_session(
        self,
        session: dict[str, Any],
        *,
        ended_at: str | None = None,
    ) -> dict[str, Any]:
        session["ended_at"] = ended_at or current_timestamp()
        self.list_sessions()
        assert self._sessions is not None
        self._sessions.append(session)
        self._persist()
        return session

    def _load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return []
        sessions = data.get("sessions") if isinstance(data, dict) else None
        if not isinstance(sessions, list):
            return []
        return [session for session in sessions if isinstance(session, dict)]

    def _persist(self) -> None:
        assert self._sessions is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = json.dumps(
            {"version": 1, "sessions": self._sessions},
            ensure_ascii=False,
            indent=2,
        )
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, self.path)
