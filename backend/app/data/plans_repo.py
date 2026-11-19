"""계획 저장소 (F3015, F3016).

시간 겹침: 각 계획을 [시작 일시, 종료 일시) 구간으로 본다. 종료 시각이 시작 시각보다 이르거나 같으면
다음 날 종료로 본다. 같은 날짜와 앞뒤 하루의 계획 중 구간이 겹치는 계획을 돌려준다. 겹쳐도 저장은 막지 않는다.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from ..events.schema import now_iso
from .db import Database

EDITABLE = ("play_date", "start_time", "end_time", "participant_count", "participants", "memo")


def interval(play_date: str, start: str, end: str) -> tuple[datetime, datetime]:
    d = date.fromisoformat(play_date)
    s = datetime.combine(d, datetime.strptime(start, "%H:%M").time())
    e = datetime.combine(d, datetime.strptime(end, "%H:%M").time())
    if e <= s:
        e += timedelta(days=1)
    return s, e


def _row(r) -> dict[str, Any]:
    d = dict(r)
    d["participants"] = json.loads(d.get("participants") or "[]")
    return d


class PlanRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, plan: dict[str, Any]) -> dict[str, Any]:
        ts = now_iso()
        row = {**plan, "participants": json.dumps(plan.get("participants") or [], ensure_ascii=False),
               "created_at": ts, "updated_at": ts}
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self.db.connect() as conn:
            cur = conn.execute(f"INSERT INTO plans ({cols}) VALUES ({marks})", row)
            plan_id = cur.lastrowid
        return self.get(plan_id)

    def get(self, plan_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
        return _row(r) if r else None

    def list(self, play_date: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM plans", ()
        if play_date:
            sql, args = sql + " WHERE play_date = ?", (play_date,)
        with self.db.connect() as conn:
            rows = conn.execute(sql + " ORDER BY play_date, start_time, plan_id", args).fetchall()
        return [_row(r) for r in rows]

    def update(self, plan_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        cur = self.get(plan_id)
        if cur is None:
            return None
        changes = {k: v for k, v in fields.items() if k in EDITABLE}
        if "participant_count" in changes:
            changes["total_cost_krw"] = cur["price_per_person_krw"] * changes["participant_count"]
        if "participants" in changes:
            changes["participants"] = json.dumps(changes["participants"] or [], ensure_ascii=False)
        if not changes:
            return cur
        changes["updated_at"] = now_iso()
        sets = ", ".join(f"{k} = :{k}" for k in changes)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE plans SET {sets} WHERE plan_id = :plan_id", {**changes, "plan_id": plan_id})
        return self.get(plan_id)

    def delete(self, plan_id: int) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM plans WHERE plan_id = ?", (plan_id,))
        return cur.rowcount > 0

    def overlaps(self, plan: dict[str, Any]) -> list[dict[str, Any]]:
        s, e = interval(plan["play_date"], plan["start_time"], plan["end_time"])
        d = date.fromisoformat(plan["play_date"])
        days = [(d + timedelta(days=k)).isoformat() for k in (-1, 0, 1)]
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT * FROM plans WHERE play_date IN ({','.join('?' * 3)})", days).fetchall()
        out = []
        for r in rows:
            if r["plan_id"] == plan.get("plan_id"):
                continue
            os_, oe = interval(r["play_date"], r["start_time"], r["end_time"])
            if s < oe and os_ < e:
                out.append({"plan_id": r["plan_id"], "game_name": r["game_name"], "play_date": r["play_date"],
                            "start_time": r["start_time"], "end_time": r["end_time"]})
        return out
