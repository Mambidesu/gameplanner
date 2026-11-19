"""계획 저장 서비스. 대화의 plan_confirm과 화면의 저장 버튼(POST /api/plans)이 같은 함수를 쓴다.

게임 정보와 가격은 클라이언트나 LLM이 아니라 세션 Memory의 직전 추천 요약에서 읽는다 (조회 값을 지어내지 못하게 함).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from ..data.plans_repo import PlanRepository

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class PlanError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def validate_schedule(play_date: str, start_time: str, end_time: str) -> None:
    try:
        date.fromisoformat(play_date)
    except (TypeError, ValueError):
        raise PlanError("INVALID_REQUEST", "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).") from None
    for t in (start_time, end_time):
        if not isinstance(t, str) or not TIME_RE.match(t):
            raise PlanError("INVALID_REQUEST", "시각 형식이 올바르지 않습니다 (HH:MM).")
    if start_time == end_time:
        raise PlanError("INVALID_REQUEST", "시작 시각과 종료 시각이 같습니다.")


class PlanService:
    def __init__(self, repo: PlanRepository):
        self.repo = repo

    def create_from_recommendation(self, session_id: str, rec: dict[str, Any], conditions: dict[str, Any] | None,
                                   play_date: str, start_time: str, end_time: str,
                                   participants: list[dict] | None = None, memo: str | None = None,
                                   participant_count: int | None = None) -> tuple[dict, list[dict]]:
        validate_schedule(play_date, start_time, end_time)
        conditions = conditions or {}
        count = participant_count or conditions.get("party_size") or max(1, len(participants or []))
        plan = {
            "session_id": session_id,
            "game_name": rec["name"],
            "igdb_id": rec.get("igdb_id"),
            "steam_appid": rec["steam_appid"],
            "play_date": play_date,
            "start_time": start_time,
            "end_time": end_time,
            "participant_count": count,
            "participants": participants or [],
            "max_players": rec.get("max_players"),
            "player_basis": rec.get("player_basis"),
            "price_per_person_krw": rec["price_krw"],
            "total_cost_krw": rec["price_krw"] * count,
            "budget_krw": conditions.get("budget_krw"),
            "price_checked_at": rec.get("price_checked_at") or datetime.now().astimezone().isoformat(timespec="seconds"),
            "store_url": rec.get("store_url"),
            "memo": memo,
        }
        saved = self.repo.create(plan)
        return saved, self.repo.overlaps(saved)

    def update(self, plan_id: int, fields: dict[str, Any]) -> tuple[dict, list[dict]] | None:
        cur = self.repo.get(plan_id)
        if cur is None:
            return None
        merged = {**cur, **{k: v for k, v in fields.items() if v is not None}}
        validate_schedule(merged["play_date"], merged["start_time"], merged["end_time"])
        if "participant_count" in fields and fields["participant_count"] is not None and fields["participant_count"] < 1:
            raise PlanError("INVALID_REQUEST", "인원은 1명 이상이어야 합니다.")
        updated = self.repo.update(plan_id, {k: v for k, v in fields.items() if v is not None})
        return updated, self.repo.overlaps(updated)

    def list_with_overlaps(self, play_date: str | None = None) -> list[dict]:
        items = self.repo.list(play_date)
        for it in items:
            it["overlap_ids"] = [o["plan_id"] for o in self.repo.overlaps(it)]
        return items
