"""실행 이벤트 형식 (Agent설계 11절).

모든 이벤트는 세션·실행 식별자와 실행 안의 순번(seq)을 가진다.
이벤트에는 API 키, HTTP 헤더, 외부 API 원본 응답을 넣지 않는다.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, Field

KST = timezone(timedelta(hours=9))

EVENT_TYPES = (
    "run_started", "node_entered", "node_exited", "llm_decision", "conditions_extracted",
    "clarification_requested", "plan_created", "plan_validation_failed", "tool_called", "tool_returned",
    "tool_cache_hit", "tool_skipped", "judgement_made", "replan_started", "replan_limit_reached",
    "plan_saved", "run_finished", "error", "inspection_referenced",
)

NODE_LABELS = {"analyze": "의도 분석", "plan": "계획 수립", "execute": "Tool 호출", "judge": "결과 통합·판단",
               "respond": "최종 응답"}


def now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="milliseconds")


class Event(BaseModel):
    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    session_id: str
    run_id: str
    seq: int
    ts: str = Field(default_factory=now_iso)
    type: str
    node: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


def _won(v: Any) -> str:
    return f"{v:,}원" if isinstance(v, int) else "-"


def _short_args(args: dict) -> str:
    keep = {k: v for k, v in (args or {}).items() if k not in ("exclude_ids",) and v not in (None, [], "")}
    if args and args.get("exclude_ids"):
        keep["exclude_ids"] = f"{len(args['exclude_ids'])}개"
    return ", ".join(f"{k}={v}" for k, v in keep.items())


def summarize_event(e: Event) -> str:
    """화면의 실행 과정 패널에 보여 줄 한 줄 설명."""
    p, t = e.payload, e.type
    node = NODE_LABELS.get(e.node or p.get("node") or "", e.node or "")
    if t == "run_started":
        return "요청 수신"
    if t == "node_entered":
        return f"{node} 시작"
    if t == "node_exited":
        return f"{node} 종료 ({p.get('elapsed_ms', 0)}ms)"
    if t == "llm_decision":
        kind = p.get("kind")
        tail = " (대체 처리)" if p.get("fallback") else ""
        if kind == "intent":
            return f"LLM 의도 판단: {p.get('decision')} — {p.get('reason', '')}{tail}"
        if kind == "plan":
            return f"LLM 계획 선택: {' → '.join(p.get('decision') or [])}{tail}"
        return f"LLM 응답 문장 생성{tail}"
    if t == "conditions_extracted":
        c = p.get("conditions") or {}
        parts = []
        if c.get("party_size"):
            parts.append(f"{c['party_size']}명")
        if c.get("budget_krw") is not None:
            parts.append(f"예산 {_won(c['budget_krw'])}")
        if c.get("game_mode"):
            parts.append(c["game_mode"] + (" 고정" if c.get("mode_strict") else ""))
        if c.get("genres"):
            parts.append("/".join(c["genres"]))
        if c.get("play_date"):
            parts.append(f"{c['play_date']} {c.get('start_time') or ''}".strip())
        if c.get("game_name"):
            parts.append(c["game_name"])
        extra = f" (버림: {', '.join(p['dropped_fields'])})" if p.get("dropped_fields") else ""
        return "조건 추출: " + (", ".join(parts) or "없음") + extra
    if t == "clarification_requested":
        return f"되묻기: {p.get('question')}"
    if t == "plan_created":
        tools = " → ".join(s["tool"] for s in p.get("steps", []))
        return f"{p.get('round', 0)}회차 계획 ({p.get('source')}): {tools}"
    if t == "plan_validation_failed":
        return f"LLM 계획을 규칙으로 대체: {', '.join(p.get('issues', []))}"
    if t == "tool_called":
        return f"{p.get('tool')} 호출 ({_short_args(p.get('args') or {})})"
    if t == "tool_returned":
        if p.get("ok"):
            counts = ", ".join(f"{k} {v}" for k, v in (p.get("item_status_counts") or {}).items())
            return f"{p.get('tool')} 성공 {counts} {p.get('elapsed_ms', 0)}ms".strip()
        return f"{p.get('tool')} 실패 {p.get('error_code')} {p.get('elapsed_ms', 0)}ms"
    if t == "tool_cache_hit":
        return f"{p.get('tool')} 캐시 사용 {len(p.get('keys') or [])}건 (호출 안 함)"
    if t == "tool_skipped":
        return f"{p.get('tool')} 건너뜀: {p.get('reason')}"
    if t == "judgement_made":
        ex = ", ".join(f"{k} {v}" for k, v in (p.get("excluded_by_reason") or {}).items())
        return f"판단: 후보 {p.get('candidates', 0)}개 중 통과 {p.get('passed', 0)}개" + (f" (제외 {ex})" if ex else "")
    if t == "replan_started":
        return f"재계획 {p.get('round')}회차: {p.get('change')} — {p.get('reason')}"
    if t == "replan_limit_reached":
        return f"재계획 상한 {p.get('rounds')}회 도달: {p.get('reason')}"
    if t == "plan_saved":
        return f"계획 저장 #{p.get('plan_id')}" + (f" (겹치는 계획 {len(p['overlaps'])}개)" if p.get("overlaps") else "")
    if t == "run_finished":
        return f"완료 ({p.get('status')}, {p.get('elapsed_ms', 0)}ms, LLM {p.get('llm_calls', 0)}회, Tool {p.get('tool_calls', 0)}회)"
    if t == "error":
        return f"오류: {p.get('message')}"
    if t == "inspection_referenced":
        codes = ", ".join(p.get("warning_codes") or []) or "경고 없음"
        return f"직전 실행 판정 참조: {p.get('verdict')} ({codes}) → {p.get('action')}"
    return t
