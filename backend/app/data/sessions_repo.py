"""세션 Memory 저장소 (Agent설계 10절). 조건·추천 요약·최근 대화만 저장하고 Tool 원본 응답은 두지 않는다."""
from __future__ import annotations

import json
from typing import Any

from ..events.schema import now_iso
from .db import Database


class SessionMemoryRepository:
    def __init__(self, db: Database):
        self.db = db

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT memory FROM session_memory WHERE session_id = ?", (session_id,)).fetchone()
        return json.loads(r["memory"]) if r else None

    def save(self, session_id: str, memory: dict[str, Any]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO session_memory (session_id, memory, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET memory = excluded.memory, updated_at = excluded.updated_at",
                (session_id, json.dumps(memory, ensure_ascii=False), now_iso()))
