"""API 요청·응답 모델 (F3017, API명세서)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DATE = r"^\d{4}-\d{2}-\d{2}$"
TIME = r"^([01]\d|2[0-3]):[0-5]\d$"
SESSION = r"^[A-Za-z0-9_-]{1,64}$"


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


# ------------------------------------------------------------------ 대화
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(None, pattern=SESSION, description="없으면 서버가 새로 만든다")
    message: str = Field(min_length=1, max_length=1000)


class Deal(BaseModel):
    title: str | None = None
    cheapest_now_usd: float | None = None
    retail_usd: float | None = None
    savings_pct: int | None = None
    cheapest_store: str | None = None
    deal_url: str | None = None
    cheapest_ever_usd: float | None = None
    cheapest_ever_date: str | None = None


class Recommendation(BaseModel):
    rank: int
    igdb_id: int | None = None
    steam_appid: int
    name: str
    store_name: str | None = None
    header_image: str | None = None
    genres: list[str] = []
    required_age: int | None = None
    max_players: int
    player_basis: str
    player_estimated: bool = False
    price_krw: int
    initial_krw: int | None = None
    is_free: bool = False
    discount_pct: int | None = 0
    total_cost_krw: int
    budget_krw: int | None = None
    store_url: str | None = None
    price_checked_at: str | None = None
    deal_status: str | None = None
    deal: Deal | None = None


class Excluded(BaseModel):
    name: str | None = None
    steam_appid: int | None = None
    reason_code: str
    reason: str


class ReverseCriterion(BaseModel):
    kind: str
    value: int | None = None
    text: str


class Evidence(BaseModel):
    tool: str
    source: str | None = None
    calls: int = 0
    cache_hits: int = 0
    failed: int = 0
    checked_at: str | None = None


class Overlap(BaseModel):
    plan_id: int
    game_name: str
    play_date: str
    start_time: str
    end_time: str


class Participant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=30)


class Plan(BaseModel):
    plan_id: int
    session_id: str
    game_name: str
    igdb_id: int | None = None
    steam_appid: int
    play_date: str
    start_time: str
    end_time: str
    participant_count: int
    participants: list[Participant] = []
    max_players: int | None = None
    player_basis: str | None = None
    price_per_person_krw: int
    total_cost_krw: int
    budget_krw: int | None = None
    price_checked_at: str
    store_url: str | None = None
    memo: str | None = None
    created_at: str
    updated_at: str
    overlap_ids: list[int] | None = Field(None, description="목록 조회에서 시간이 겹치는 계획 id")


class Reply(BaseModel):
    kind: Literal["recommendation", "fact", "clarify", "plan_saved", "chitchat", "notice"]
    text: str
    recommendations: list[Recommendation] = []
    excluded: list[Excluded] = []
    criteria: dict[str, Any] | None = None
    reverse_criteria: list[ReverseCriterion] = []
    evidence: list[Evidence] = []
    notices: list[str] = []
    fact: dict[str, Any] | None = None
    candidates: list[str] = []
    saved_plan: Plan | None = None
    overlaps: list[Overlap] = []


class ReplanItem(BaseModel):
    round: int
    change: str
    reason: str


class TraceItem(BaseModel):
    seq: int
    ts: str
    type: str
    node: str | None = None
    round: int | None = None
    summary: str
    payload: dict[str, Any] = {}


class InspectionRule(BaseModel):
    code: Literal["REPEATED_CALL", "EXCESSIVE_REPLAN", "UNPLANNED_TOOL"]
    label: str
    status: Literal["ok", "warning", "indeterminate"]
    detail: str
    evidence: list[int] = []


class Inspection(BaseModel):
    """심화 F3020: 로깅 Agent의 규칙 판정 (LLM 없음)."""
    run_id: str
    session_id: str
    verdict: Literal["normal", "anomaly", "indeterminate"]
    warning_count: int
    rules: list[InspectionRule]
    checked_at: str


class Diagnosis(BaseModel):
    """심화 F3020: 이상으로 판정한 실행에만 붙는 LLM 진단. 판정과 따로 저장한다."""
    status: Literal["done", "failed"]
    text: str | None = None
    reason: str | None = None
    model: str | None = None
    created_at: str


class ChatResponse(BaseModel):
    session_id: str
    run_id: str
    status: Literal["ok", "clarify", "limit_reached", "error"]
    reply: Reply
    replans: list[ReplanItem] = []
    trace: list[TraceItem] = []
    elapsed_ms: int
    inspection: Inspection | None = Field(None, description="이번 실행의 이상 징후 판정 (로깅 Agent가 꺼져 있으면 null)")


# ------------------------------------------------------------------ 계획
class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=SESSION)
    recommendation_rank: int = Field(ge=1, le=3)
    play_date: str = Field(pattern=DATE)
    start_time: str = Field(pattern=TIME)
    end_time: str = Field(pattern=TIME)
    participant_count: int | None = Field(None, ge=1, le=64)
    participants: list[Participant] = Field(default_factory=list, max_length=64)
    memo: str | None = Field(None, max_length=200)


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    play_date: str | None = Field(None, pattern=DATE)
    start_time: str | None = Field(None, pattern=TIME)
    end_time: str | None = Field(None, pattern=TIME)
    participant_count: int | None = Field(None, ge=1, le=64)
    participants: list[Participant] | None = Field(None, max_length=64)
    memo: str | None = Field(None, max_length=200)


class PlanSaveResult(BaseModel):
    plan: Plan
    overlaps: list[Overlap] = []


class PlanList(BaseModel):
    items: list[Plan]


# ------------------------------------------------------------------ 실행 로그
class LogSession(BaseModel):
    session_id: str
    title: str | None = None
    started_at: str
    last_event_at: str
    run_count: int
    event_count: int


class LogSessionList(BaseModel):
    items: list[LogSession]


class LogEvent(BaseModel):
    seq: int
    ts: str
    type: str
    node: str | None = None
    payload: dict[str, Any]


class LogRun(BaseModel):
    run_id: str
    started_at: str
    status: str | None = None
    replan_count: int = 0
    events: list[LogEvent]
    inspection: Inspection | None = None
    diagnosis: Diagnosis | None = Field(None, description="anomaly인데 null이면 진단 중")


class LogDetail(BaseModel):
    session_id: str
    runs: list[LogRun]


# ------------------------------------------------------------------ 상태
class ReadyState(BaseModel):
    ready: bool
    missing: list[str] = []


class LLMState(ReadyState):
    model: str


class Health(BaseModel):
    status: Literal["ok"]
    llm: LLMState
    tools: dict[str, ReadyState]
    logging_agent: Literal["on", "off"]


class ToolSpec(BaseModel):
    name: str
    category: str
    source: str
    requirement: str
    description: str
    input_schema: dict[str, Any]
