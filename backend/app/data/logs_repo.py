"""실행 로그 저장소 (F3013, F3014).

덧붙이기(INSERT)와 세션 단위 삭제(DELETE)만 한다. UPDATE 문은 두지 않는다 (로그는 수정할 수 없음).
세션 목록은 log_events를 session_id로 묶어 계산한다.
"""
from __future__ import annotations

import json
from typing import Any

from ..events.schema import Event
from .db import Database


class LogRepository:
    def __init__(self, db: Database):
        self.db = db

    def append(self, e: Event) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO log_events (event_id, session_id, run_id, seq, ts, type, node, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (e.event_id, e.session_id, e.run_id, e.seq, e.ts, e.type, e.node,
                 json.dumps(e.payload, ensure_ascii=False, default=str)))

    def list_sessions(self) -> list[dict[str, Any]]:
        sql = """
        SELECT s.session_id, MIN(s.ts) AS started_at, MAX(s.ts) AS last_event_at,
               COUNT(DISTINCT s.run_id) AS run_count, COUNT(*) AS event_count,
               (SELECT json_extract(f.payload, '$.user_message') FROM log_events f
                 WHERE f.session_id = s.session_id AND f.type = 'run_started' ORDER BY f.ts LIMIT 1) AS title
          FROM log_events s GROUP BY s.session_id ORDER BY last_event_at DESC
        """
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def get_session(self, session_id: str, run_id: str | None = None) -> dict[str, Any] | None:
        sql, args = "SELECT * FROM log_events WHERE session_id = ?", [session_id]
        if run_id:
            sql, args = sql + " AND run_id = ?", args + [run_id]
        with self.db.connect() as conn:
            rows = conn.execute(sql + " ORDER BY ts, run_id, seq", args).fetchall()
        if not rows:
            return None
        runs: dict[str, dict[str, Any]] = {}
        for r in rows:
            run = runs.setdefault(r["run_id"], {"run_id": r["run_id"], "started_at": r["ts"], "status": None,
                                                "replan_count": 0, "events": []})
            payload = json.loads(r["payload"])
            if r["type"] == "run_finished":
                run["status"] = payload.get("status")
                run["replan_count"] = payload.get("replan_count", 0)
            run["events"].append({"seq": r["seq"], "ts": r["ts"], "type": r["type"], "node": r["node"],
                                  "payload": payload})
        for run in runs.values():
            run["events"].sort(key=lambda x: x["seq"])
        return {"session_id": session_id, "runs": list(runs.values())}

    def delete_session(self, session_id: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM log_events WHERE session_id = ?", (session_id,))
        return cur.rowcount > 0
