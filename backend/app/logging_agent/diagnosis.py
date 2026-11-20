"""이상 실행의 원인 진단 (심화 F3020). 규칙 판정에서 경고가 나온 실행에만 LLM을 호출한다.

입력은 판정 결과와 실행 로그 요약뿐이고, 출력은 3문장 이내의 진단이다. 진단은 판정을 고치지 않는다.
"""
from __future__ import annotations

import json
import re
from typing import Any

from ..events.schema import Event, summarize_event

DIAGNOSIS_SYSTEM = """너는 PC 게임 플레이 플래너의 로깅 Agent다. 규칙 판정에서 이상으로 나온 실행 기록을 읽고 원인을 진단한다.
- 한국어 3문장 이내로 쓴다.
- 1문장: 어느 쪽 문제인지 고른다 (메인 Agent의 의도 분석·계획 수립·Tool 호출·판단 중 하나, Tool 또는 외부 API, 사용자 조건).
- 2문장: 판정의 근거 이벤트를 들어 이유를 설명한다.
- 3문장: 무엇을 고치면 되는지 제안한다.
- 주어진 판정과 기록에 없는 사실을 지어내지 않는다. 단계 이름(s1, x9 등)이나 이벤트 번호를 횟수로 읽지 않는다.
- 목록·마크다운은 쓰지 않는다."""


def build_payload(inspection: dict[str, Any], events: list[dict[str, Any]], limit: int = 80) -> dict[str, Any]:
    timeline = []
    for e in sorted(events, key=lambda x: x["seq"])[:limit]:
        ev = Event(session_id=inspection.get("session_id") or "", run_id=inspection.get("run_id") or "",
                   seq=e["seq"], type=e["type"], node=e.get("node"), payload=e.get("payload") or {})
        if e["type"] in ("node_entered",):
            continue
        timeline.append(f"{e['seq']}. {summarize_event(ev)}")
    return {"verdict": inspection["verdict"],
            "warnings": [{"rule": r["label"], "detail": r["detail"], "evidence_seq": r["evidence"]}
                         for r in inspection["rules"] if r["status"] == "warning"],
            "timeline": timeline}


def limit_sentences(text: str, n: int = 3) -> str:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    return " ".join(parts[:n])


def diagnose(llm, inspection: dict[str, Any], events: list[dict[str, Any]]) -> str:
    text = llm.text(DIAGNOSIS_SYSTEM, json.dumps(build_payload(inspection, events), ensure_ascii=False))
    text = limit_sentences(text)
    if not text:
        raise ValueError("빈 진단")
    return text
