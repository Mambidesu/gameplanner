"""이상 징후 판정·진단 저장소 (심화 F3020).

판정(run_inspections)과 진단(run_diagnoses)을 다른 테이블에 둔다. 진단은 판정을 고치지 않고 경고 수에도 섞이지 않는다.
메인 Agent는 latest_for_session()으로 같은 세션의 직전 판정을 참조한다.
"""
from __future__ import annotations

import json
from typing import Any

from ..events.schema import now_iso
from .db import Database


class InspectionRepository:
    def __init__(self, db: Database):
        self.db = db

    def save_inspection(self, ins: dict[str, Any]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO run_inspections (run_id, session_id, verdict, warning_count, rules, checked_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (ins["run_id"], ins["session_id"], ins["verdict"], ins["warning_count"],
                 json.dumps(ins["rules"], ensure_ascii=False), ins["checked_at"]))

    def save_diagnosis(self, run_id: str, session_id: str, status: str, text: str | None = None,
                       reason: str | None = None, model: str | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO run_diagnoses (run_id, session_id, status, text, reason, model, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (run_id, session_id, status, text, reason, model, now_iso()))

    @staticmethod
    def _ins(r) -> dict[str, Any]:
        d = dict(r)
        d["rules"] = json.loads(d["rules"])
        return d

    def get_inspection(self, run_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM run_inspections WHERE run_id = ?", (run_id,)).fetchone()
        return self._ins(r) if r else None

    def get_diagnosis(self, run_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM run_diagnoses WHERE run_id = ?", (run_id,)).fetchone()
        return dict(r) if r else None

    def latest_for_session(self, session_id: str) -> dict[str, Any] | None:
        """메인 Agent가 참조하는 형식: 직전 실행의 판정과 경고 코드."""
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM run_inspections WHERE session_id = ? ORDER BY checked_at DESC LIMIT 1",
                             (session_id,)).fetchone()
        if not r:
            return None
        ins = self._ins(r)
        ins["warning_codes"] = [x["code"] for x in ins["rules"] if x["status"] == "warning"]
        return ins

    def for_session(self, session_id: str) -> dict[str, dict[str, Any]]:
        with self.db.connect() as conn:
            ins = conn.execute("SELECT * FROM run_inspections WHERE session_id = ?", (session_id,)).fetchall()
            dia = conn.execute("SELECT * FROM run_diagnoses WHERE session_id = ?", (session_id,)).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in ins:
            out.setdefault(r["run_id"], {})["inspection"] = self._ins(r)
        for r in dia:
            out.setdefault(r["run_id"], {})["diagnosis"] = dict(r)
        return out

    def delete_session(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM run_inspections WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM run_diagnoses WHERE session_id = ?", (session_id,))
