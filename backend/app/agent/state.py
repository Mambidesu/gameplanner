"""단계 사이에 전달하는 상태(AgentState)와 실행 컨텍스트(RunContext). Agent설계 3절."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypedDict

from ..config import Settings
from ..events.bus import EventPublisher
from ..services.plans import PlanService
from ..tools.registry import ToolRegistry
from .cache import SessionCache
from .llm import LLMClient

# 후속 요청에서 이어받는 조건 (선택 순번, 게임 이름, 메모는 이어받지 않음)
CARRY_FIELDS = ("play_date", "start_time", "end_time", "duration_minutes", "party_size", "party_basis",
                "budget_krw", "budget_basis", "budget_per_person_krw", "game_mode", "mode_strict",
                "genres", "genre_strict", "platform")


class AgentState(TypedDict, total=False):
    session_id: str
    run_id: str
    user_message: str
    # analyze
    intent: str
    intent_reason: str
    conditions: dict[str, Any]
    analysis: dict[str, Any]          # dropped_fields, defaults_applied, changed_fields
    clarify: dict[str, Any] | None    # {kind: clarify|notice, missing, question}
    route: str
    failure: dict[str, Any] | None    # 분석 실패, 노드 예외
    # plan / execute
    plan: dict[str, Any]
    phase: str                        # collect | enrich
    candidates: list[dict]            # 회차를 거치며 모은 IGDB 후보 (igdb_id 중복 없음)
    round_items: list[dict]           # 이번 회차의 검색 결과
    ambiguous: list[str]
    details: dict[str, dict]          # Steam AppID(str) → 상세 항목
    deals: dict[str, dict]            # Steam AppID(str) → 할인 항목
    deals_error: str | None
    tool_calls: list[dict]            # 호출 기록 요약
    errors: list[dict]
    fatal: dict[str, Any] | None
    search_status: str | None         # ok | no_result | ambiguous | failed
    # judge
    evaluation: dict[str, Any]
    decision: str                     # replan | enrich | respond
    replan: dict[str, Any]
    limit_reached: bool
    # respond
    reply: dict[str, Any]
    status: str


@dataclass
class RunContext:
    session_id: str
    run_id: str
    pub: EventPublisher
    registry: ToolRegistry
    llm: LLMClient | None
    llm_error: str | None
    cache: SessionCache
    memory: dict[str, Any]
    plans: PlanService
    settings: Settings
    now: datetime
    last_inspection: dict[str, Any] | None = None    # 심화 F3020: 같은 세션 직전 실행의 이상 징후 판정
    stats: dict[str, int] = field(default_factory=lambda: {"llm_calls": 0, "tool_calls": 0, "cache_hits": 0})
