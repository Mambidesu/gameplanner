"""계획 수립 노드 (F3006, Agent설계 5절).

첫 회차: LLM이 레지스트리의 Tool 명세를 보고 계획 전체(Tool과 순서)를 구조화 출력으로 낸다 → 규칙으로 검증·보완.
재계획 회차: LLM 없이 judge가 정한 변경(다음 페이지, 유형 완화, 장르 제거)을 인자에 반영한다.
인자는 LLM이 아니라 조건과 앞 Tool 출력으로 채운다 (식별자를 지어내지 못하게 함).
"""
from __future__ import annotations

import json
import time
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model

from .prompts import PLAN_SYSTEM
from .state import AgentState, RunContext

DEP_ORDER = ["search_games", "get_game_details", "get_deal_info"]
ALLOWED = {"plan_create": set(DEP_ORDER), "fact_query": {"search_games", "get_game_details"}}
REQUIRED = {"plan_create": list(DEP_ORDER), "fact_query": ["search_games"]}
TEMPLATE = {"plan_create": list(DEP_ORDER), "fact_query": ["search_games"]}
PAGE_SIZE = 10
GUARDED_CODES = {"REPEATED_CALL", "UNPLANNED_TOOL"}   # 직전 실행에서 이 경고가 나오면 이번 계획은 규칙으로 만든다
DEFAULT_REASON = {
    "search_games": "조건에 맞는 후보 게임과 Steam AppID 확보",
    "get_game_details": "예산 비교에 필요한 원화 가격 확인",
    "get_deal_info": "추천 게임에 할인가·역대 최저가·구매 링크 제시",
}


def plan_draft_model(tool_names: list[str]) -> type[BaseModel]:
    step = create_model("PlanStepDraft", tool=(Literal[tuple(tool_names)], ...),
                        reason=(str, Field(description="이 Tool이 필요한 이유 한 문장")))
    return create_model("PlanDraft", steps=(list[step], Field(description="호출할 Tool을 실행 순서대로")))


def validate_plan(intent: str, tools: list[str]) -> tuple[list[str], list[str]]:
    """허용되지 않은 Tool은 빼고, 필수 Tool은 더하고, 의존 순서로 정렬한다. 보완 내용을 함께 돌려준다."""
    repairs: list[str] = []
    allowed = ALLOWED.get(intent, set())
    kept: list[str] = []
    for t in tools:
        if t not in allowed:
            repairs.append(f"허용되지 않은 Tool 제외: {t}")
        elif t in kept:
            repairs.append(f"중복 제외: {t}")
        else:
            kept.append(t)
    for t in REQUIRED.get(intent, []):
        if t not in kept:
            kept.append(t)
            repairs.append(f"필수 Tool 추가: {t}")
    ordered = sorted(kept, key=DEP_ORDER.index)
    if ordered != [t for t in kept]:
        repairs.append("의존 순서로 재정렬")
    return ordered, repairs


def init_replan(cond: dict[str, Any], limit: int) -> dict[str, Any]:
    return {"count": 0, "limit": limit, "history": [], "game_mode": cond.get("game_mode", "coop"),
            "genres": list(cond.get("genres") or []), "offset": 0, "next_offset": None,
            "exclude_ids": [], "seen_ids": []}


def build_steps(intent: str, tools: list[str], cond: dict[str, Any], rp: dict[str, Any],
                reasons: dict[str, str]) -> list[dict[str, Any]]:
    steps = []
    for i, tool in enumerate(tools, start=1):
        step: dict[str, Any] = {"step_id": f"s{i}", "tool": tool, "phase": "collect", "args": {}, "fixed_args": [],
                                "input_from": None, "reason": reasons.get(tool) or DEFAULT_REASON[tool]}
        if tool == "search_games" and intent == "fact_query":
            step["args"] = {"name": cond["game_name"]}
            step["fixed_args"] = ["name"]
        elif tool == "search_games":
            args = {"min_players": cond["party_size"], "game_mode": rp["game_mode"], "platform": "pc",
                    "genres": rp["genres"], "limit": PAGE_SIZE, "offset": rp["offset"]}
            if rp["exclude_ids"]:
                args["exclude_ids"] = rp["exclude_ids"]
            step["args"] = args
            step["fixed_args"] = ["min_players", "platform"] + (["game_mode"] if cond.get("mode_strict") else []) \
                + (["genres"] if cond.get("genre_strict") else [])
        elif tool == "get_game_details":
            step["input_from"] = ("s1.items[0].steam_appid" if intent == "fact_query"
                                  else "s1.items[status=OK & max_players>=party_size].steam_appid")
        elif tool == "get_deal_info":
            step["phase"] = "enrich"
            step["input_from"] = "judge.passed[:3].steam_appid"
        steps.append(step)
    return steps


def plan(state: AgentState, ctx: RunContext) -> dict[str, Any]:
    intent, cond = state["intent"], state["conditions"]
    rp = dict(state.get("replan") or init_replan(cond, ctx.settings.replan_limit))
    repairs: list[str] = []
    reasons: dict[str, str] = {}
    li = ctx.last_inspection if rp["count"] == 0 else None
    use_rule_plan = bool(li and li.get("verdict") == "anomaly" and set(li.get("warning_codes") or []) & GUARDED_CODES)
    if li and li.get("verdict") != "normal":   # 심화 F3020: 로깅 Agent의 판정을 메인 Agent가 참조
        ctx.pub.emit("inspection_referenced", node="plan", run_id=li.get("run_id"), verdict=li.get("verdict"),
                     warning_codes=li.get("warning_codes") or [],
                     action="LLM 계획 대신 규칙 기본 계획 사용" if use_rule_plan else "참고 (계획 방식 유지)")
    if rp["count"] == 0 and use_rule_plan:
        final, source = list(TEMPLATE[intent]), "template(inspection)"
    elif rp["count"] == 0:
        tools, source = None, "llm"
        names = ctx.registry.names()
        started = time.perf_counter()
        ctx.stats["llm_calls"] += 1
        try:
            draft = ctx.llm.structured(
                plan_draft_model(names),
                PLAN_SYSTEM.format(specs=json.dumps(ctx.registry.agent_specs(), ensure_ascii=False)),
                json.dumps({"intent": intent, "conditions": cond, "user_message": state["user_message"]}, ensure_ascii=False))
            tools = [s.tool for s in draft.steps]
            reasons = {s.tool: s.reason for s in draft.steps}
        except Exception as e:  # noqa: BLE001
            ctx.pub.emit("plan_validation_failed", node="plan", issues=[f"LLM 계획 호출 실패 ({type(e).__name__})"], llm_plan=None)
        elapsed = round((time.perf_counter() - started) * 1000)
        if tools is None:
            final, source = list(TEMPLATE[intent]), "template"
        else:
            final, repairs = validate_plan(intent, tools)
            if repairs:
                source = "llm+rule"
        ctx.pub.emit("llm_decision", node="plan", kind="plan", decision=tools or [], reason="; ".join(
            f"{k}: {v}" for k, v in reasons.items()), model=getattr(ctx.llm, "model", None), elapsed_ms=elapsed,
            fallback=tools is None)
    else:
        final, source = list(TEMPLATE[intent]), "replan_rule"
    steps = build_steps(intent, final, cond, rp, reasons)
    plan_obj = {"round": rp["count"], "source": source, "steps": steps, "repairs": repairs}
    ctx.pub.emit("plan_created", node="plan", round=rp["count"], source=source, repairs=repairs,
                 steps=[{k: s[k] for k in ("step_id", "tool", "phase", "args", "fixed_args", "input_from", "reason")} for s in steps])
    return {"plan": plan_obj, "phase": "collect", "replan": rp, "round_items": [], "search_status": None}
