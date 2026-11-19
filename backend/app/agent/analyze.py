"""의도 분석 노드 (F3005, Agent설계 4절).

1) LLM 구조화 출력으로 의도와 조건(근거 문구 포함)을 받는다.
2) 규칙으로 다시 확인한다: 근거 문구가 원문에 없으면 버림, 본인 포함 여부·고정 여부는 문구에 규칙 적용.
3) 후속 요청이면 직전 조건에 바뀐 값만 덮어쓴다 (F3010).
4) 되묻기·범위 밖 여부를 규칙으로 정한다.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..tools.genres import GenreKey
from .prompts import ANALYZE_SYSTEM
from .state import CARRY_FIELDS, AgentState, RunContext

Intent = Literal["plan_create", "fact_query", "plan_confirm", "calendar_register", "chitchat"]
MAX_PARTY, MAX_BUDGET = 64, 1_000_000


class AnalysisResult(BaseModel):
    intent: Intent
    intent_reason: str = Field(description="이 의도로 분류한 이유 한 문장")
    is_followup: bool = Field(description="직전 조건을 이어받아 일부만 바꾸는 요청이면 true")
    play_date: str | None = Field(None, description="YYYY-MM-DD")
    date_text: str | None = Field(None, description="날짜 근거 문구(원문 그대로)")
    start_time: str | None = Field(None, description="HH:MM 24시간제")
    end_time: str | None = Field(None, description="HH:MM, 종료 시각을 직접 말했을 때만")
    duration_minutes: int | None = None
    time_text: str | None = Field(None, description="시각·시간 근거 문구(원문 그대로)")
    party_size: int | None = Field(None, description="요청에 나온 인원 숫자 그대로")
    party_basis: Literal["total", "friends_only", "ambiguous"] | None = Field(
        None, description="total: 본인 포함 인원, friends_only: 본인을 뺀 친구 수, ambiguous: 판단 불가")
    party_text: str | None = None
    budget_krw: int | None = None
    budget_basis: Literal["total", "per_person"] | None = None
    budget_text: str | None = None
    game_mode: Literal["coop", "multiplayer"] | None = None
    mode_text: str | None = None
    mode_strict: bool | None = Field(None, description="'협동만'처럼 다른 게임 유형을 원하지 않으면 true")
    mode_strict_text: str | None = Field(None, description="mode_strict=true의 근거 문구(원문 그대로, '만' 같은 한정 표현 포함)")
    genres: list[GenreKey] = Field(default_factory=list)
    genre_text: str | None = None
    genre_strict: bool | None = Field(None, description="'퍼즐 게임만'처럼 다른 장르를 원하지 않으면 true")
    genre_strict_text: str | None = Field(None, description="genre_strict=true의 근거 문구(원문 그대로)")
    platform: Literal["pc", "console", "mobile"] | None = None
    platform_text: str | None = None
    game_name: str | None = Field(None, description="게임 공식 영어 제목")
    game_name_text: str | None = None
    exclude_previous: bool | None = Field(None, description="'다른 게임으로', '○○ 말고'처럼 직전 추천을 빼고 다시 찾아 달라면 true")
    exclude_text: str | None = Field(None, description="exclude_previous=true의 근거 문구(원문 그대로)")
    selection_rank: int | None = Field(None, description="plan_confirm에서 고른 추천 순번")
    selection_text: str | None = None
    memo: str | None = None


PAIRS = [("play_date", "date_text"), ("start_time", "time_text"), ("end_time", "time_text"),
         ("duration_minutes", "time_text"), ("party_size", "party_text"), ("budget_krw", "budget_text"),
         ("game_mode", "mode_text"), ("genres", "genre_text"), ("platform", "platform_text"),
         ("game_name", "game_name_text")]
ORDINALS = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}


def rank_in_message(msg: str, rank: int | None) -> bool:
    """추천 순번은 원문의 'N번', 'N위', '첫/두/세 번째'로 확인한다 (LLM 근거 문구에 의존하지 않음)."""
    if rank is None:
        return False
    t = norm(msg)
    if re.search(rf"(?<!\d){rank}(번|위|등)", t):
        return True
    return any(v == rank and re.search(rf"{k}(번째|번)", t) for k, v in ORDINALS.items())
LIMIT_MARK = re.compile(r"(?<![0-9])만(?!\s*원)|only|말고는|외에는", re.I)
EXCLUDE_MARK = re.compile(r"다른|말고|제외|빼고")
# LLM이 표시하지 않아도 원문에 이런 표현이 있으면 직전 추천을 빼 달라는 요청으로 본다
EXCLUDE_REQUEST = re.compile(r"다른\s*(게임|거|걸|것|추천|후보|작품)|말고|빼고|제외하고")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def norm(s: str) -> str:
    return "".join(str(s).split()).lower()


def party_basis_rule(party_text: str | None, llm_basis: str | None) -> str:
    """기획 3.3절 인원 해석 규칙을 근거 문구에 먼저 적용하고, 정할 수 없을 때만 LLM 판단을 쓴다."""
    t = norm(party_text or "")
    if "포함" in t:
        return "total"
    if re.search(r"친구\d+명(이랑|과|하고|와)", t):
        return "friends_only"
    if re.search(r"친구\d+명이서", t):
        return "ambiguous"
    if re.search(r"\d+명(이서|이|에서|끼리)", t):
        return "total"
    return llm_basis or "ambiguous"


def strict_rule(msg: str, flag: bool | None, text: str | None) -> bool:
    """LLM이 고정이라고 했고, 근거 문구가 원문에 있으며, 한정 표현('만', 'only')이 있을 때만 고정한다."""
    return bool(flag and text and norm(text) in norm(msg) and LIMIT_MARK.search(text))


def _add_minutes(hhmm: str, minutes: int) -> str:
    h, m = map(int, hhmm.split(":"))
    return (datetime(2000, 1, 1, h, m) + timedelta(minutes=minutes)).strftime("%H:%M")


def apply_rules(msg: str, a: AnalysisResult, memory: dict[str, Any] | None) -> dict[str, Any]:
    memory = memory or {}
    raw = a.model_dump()
    dropped: list[str] = []
    for value_f, text_f in PAIRS:
        v, t = raw.get(value_f), raw.get(text_f)
        if v in (None, [], ""):
            continue
        if not t or norm(t) not in norm(msg):
            dropped.append(value_f)
            raw[value_f] = [] if value_f == "genres" else None
    if raw.get("selection_rank") is not None and not rank_in_message(msg, raw["selection_rank"]):
        dropped.append("selection_rank")
        raw["selection_rank"] = None
    for f in ("start_time", "end_time"):
        if raw.get(f) and not HHMM.match(raw[f]):
            dropped.append(f)
            raw[f] = None
    if raw.get("play_date"):
        try:
            datetime.strptime(raw["play_date"], "%Y-%m-%d")
        except ValueError:
            dropped.append("play_date")
            raw["play_date"] = None

    intent = a.intent
    prev = memory.get("conditions") or {}
    shown = memory.get("shown_igdb_ids") or [r["igdb_id"] for r in memory.get("last_recommendations") or [] if r.get("igdb_id")]
    llm_says = bool(a.exclude_previous and a.exclude_text and norm(a.exclude_text) in norm(msg)
                    and EXCLUDE_MARK.search(a.exclude_text))
    exclude_prev = intent == "plan_create" and bool(shown) and (llm_says or bool(EXCLUDE_REQUEST.search(msg)))
    inherit = (a.is_followup or intent == "plan_confirm" or exclude_prev) and bool(prev)
    cond: dict[str, Any] = {k: prev[k] for k in CARRY_FIELDS if k in prev} if inherit else {}
    changed: list[str] = []

    def setv(k: str, v: Any) -> None:
        if cond.get(k) != v:
            changed.append(k)
        cond[k] = v

    for k in ("play_date", "start_time", "end_time", "duration_minutes", "platform", "game_name", "selection_rank", "memo"):
        if raw.get(k) not in (None, [], ""):
            setv(k, raw[k])
    if raw.get("start_time") and not raw.get("end_time"):
        cond.pop("end_time", None)
    if raw.get("end_time") and not raw.get("duration_minutes"):
        cond.pop("duration_minutes", None)
    if raw.get("game_mode"):
        setv("game_mode", raw["game_mode"])
        cond["mode_strict"] = strict_rule(msg, a.mode_strict, a.mode_strict_text)
    if raw.get("genres"):
        setv("genres", raw["genres"])
        cond["genre_strict"] = strict_rule(msg, a.genre_strict, a.genre_strict_text)

    party_ambiguous = False
    if raw.get("party_size") is not None:
        basis = party_basis_rule(raw.get("party_text"), raw.get("party_basis"))
        n = raw["party_size"]
        size = n if basis == "total" else (n + 1 if basis == "friends_only" else None)
        party_ambiguous = size is None
        if size is not None and not 1 <= size <= MAX_PARTY:
            dropped.append("party_size")
            size = None
        cond["party_basis"] = basis
        setv("party_size", size)
    if raw.get("budget_krw") is not None:
        v = raw["budget_krw"]
        if not 0 <= v <= MAX_BUDGET:
            dropped.append("budget_krw")
        elif raw.get("budget_basis") == "per_person":
            cond["budget_basis"], cond["budget_per_person_krw"] = "per_person", v
            changed.append("budget_per_person_krw")
        else:
            cond["budget_basis"] = "total"
            cond.pop("budget_per_person_krw", None)
            setv("budget_krw", v)
    if cond.get("budget_basis") == "per_person" and cond.get("budget_per_person_krw") is not None:
        cond["budget_krw"] = cond["budget_per_person_krw"] * cond["party_size"] if cond.get("party_size") else None
    if cond.get("start_time") and not cond.get("end_time") and cond.get("duration_minutes"):
        cond["end_time"] = _add_minutes(cond["start_time"], cond["duration_minutes"])
    if exclude_prev:   # 직전에 추천한 게임을 빼고 후보만 다시 구성 (F3010)
        cond["exclude_igdb_ids"] = list(dict.fromkeys(shown))
        changed.append("exclude_igdb_ids")

    defaults: list[str] = []
    if intent == "plan_create":
        if not cond.get("game_mode"):
            cond["game_mode"], cond["mode_strict"] = "coop", False
            defaults.append("game_mode=coop")
        cond.setdefault("mode_strict", False)
        if not cond.get("platform"):
            cond["platform"] = "pc"
            defaults.append("platform=pc")
        cond.setdefault("genres", [])
        cond.setdefault("genre_strict", False)

    clarify = _clarify(intent, cond, memory, party_ambiguous)
    return {"intent": intent, "intent_reason": a.intent_reason, "is_followup": a.is_followup, "conditions": cond,
            "dropped_fields": sorted(set(dropped)), "defaults_applied": defaults,
            "changed_fields": changed if inherit else [], "clarify": clarify}


def _clarify(intent: str, cond: dict, memory: dict, party_ambiguous: bool) -> dict | None:
    """Agent설계 4.4절: Tool을 부르기 전에 되묻거나 범위 밖을 안내할 상황."""
    if intent == "plan_create":
        if cond.get("platform") in ("console", "mobile"):
            return {"kind": "notice", "missing": [], "question": "PC(Steam) 게임만 추천할 수 있어요. PC로 함께 할 게임을 찾아 드릴까요?"}
        if not cond.get("party_size"):
            q = ("본인을 포함해 모두 몇 명인가요? (예: 나 포함 4명)" if party_ambiguous
                 else "본인 포함 몇 명이서 하실 건가요?")
            return {"kind": "clarify", "missing": ["party_size"], "question": q}
    if intent == "fact_query" and not cond.get("game_name"):
        return {"kind": "clarify", "missing": ["game_name"], "question": "어떤 게임이 궁금하신가요? 게임 이름을 알려 주세요."}
    if intent == "plan_confirm":
        recs = memory.get("last_recommendations") or []
        if not recs:
            return {"kind": "notice", "missing": [], "question": "저장할 추천이 없어요. 먼저 함께 할 인원과 예산으로 게임을 추천받아 주세요."}
        rank = cond.get("selection_rank")
        if rank is None and len(recs) == 1:
            cond["selection_rank"] = 1
        elif rank is None:
            return {"kind": "clarify", "missing": ["selection_rank"], "question": f"몇 번 게임으로 저장할까요? (1~{len(recs)}번)"}
        elif not 1 <= rank <= len(recs):
            return {"kind": "clarify", "missing": ["selection_rank"], "question": f"1~{len(recs)}번 중에서 골라 주세요."}
        if not (cond.get("play_date") and cond.get("start_time") and cond.get("end_time")):
            missing = [k for k in ("play_date", "start_time", "end_time") if not cond.get(k)]
            return {"kind": "clarify", "missing": missing, "question": "날짜와 시작 시각, 플레이 시간을 알려 주세요. (예: 내일 저녁 8시부터 2시간)"}
    if intent == "calendar_register":
        return {"kind": "notice", "missing": [], "question": "캘린더 등록은 아직 지원하지 않아요. 계획 관리 화면에서 저장한 계획을 확인할 수 있어요."}
    return None


def memory_brief(memory: dict[str, Any]) -> str:
    if not memory:
        return "없음"
    brief = {
        "직전 조건": memory.get("conditions"),
        "직전 추천": [f"{r['rank']}. {r['name']}" for r in memory.get("last_recommendations") or []],
        "최근 대화": memory.get("recent_turns", [])[-4:],
    }
    return json.dumps(brief, ensure_ascii=False)


def analyze(state: AgentState, ctx: RunContext) -> dict[str, Any]:
    msg = state["user_message"]
    if ctx.llm is None:
        ctx.pub.emit("error", node="analyze", where="analyze", code="LLM_NOT_CONFIGURED",
                     message=f"LLM 키가 설정되지 않았습니다: {ctx.llm_error}")
        return {"route": "respond", "failure": {"code": "LLM_NOT_CONFIGURED", "missing": [ctx.llm_error]}}
    system = ANALYZE_SYSTEM.format(today=ctx.now.strftime("%Y-%m-%d"), weekday="월화수목금토일"[ctx.now.weekday()],
                                   now=ctx.now.strftime("%H:%M"), memory=memory_brief(ctx.memory))
    started = time.perf_counter()
    ctx.stats["llm_calls"] += 1
    try:
        a = ctx.llm.structured(AnalysisResult, system, msg)
    except Exception as e:  # noqa: BLE001
        ctx.pub.emit("error", node="analyze", where="analyze", code="LLM_FAILED", message=f"의도 분석 LLM 호출 실패 ({type(e).__name__})")
        return {"route": "respond", "failure": {"code": "LLM_FAILED"}}
    elapsed = round((time.perf_counter() - started) * 1000)
    r = apply_rules(msg, a, ctx.memory)
    ctx.pub.emit("llm_decision", node="analyze", kind="intent", decision=r["intent"], reason=r["intent_reason"],
                 is_followup=r["is_followup"], model=ctx.llm.model, elapsed_ms=elapsed, fallback=False)
    ctx.pub.emit("conditions_extracted", node="analyze", conditions=r["conditions"], dropped_fields=r["dropped_fields"],
                 defaults_applied=r["defaults_applied"], changed_fields=r["changed_fields"])
    if r["clarify"]:
        ctx.pub.emit("clarification_requested", node="analyze", **r["clarify"])
    route = "plan" if r["intent"] in ("plan_create", "fact_query") and not r["clarify"] else "respond"
    return {"intent": r["intent"], "intent_reason": r["intent_reason"], "conditions": r["conditions"],
            "analysis": {k: r[k] for k in ("dropped_fields", "defaults_applied", "changed_fields", "is_followup")},
            "clarify": r["clarify"], "route": route}
