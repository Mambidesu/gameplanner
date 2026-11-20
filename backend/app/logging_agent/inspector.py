"""이상 징후 규칙 판정 (심화 F3020). LLM을 쓰지 않고 실행 로그의 이벤트를 대조하고 횟수를 센다.

규칙
- REPEATED_CALL: 같은 Tool이 같은 입력으로 2회 이상 호출됨
- EXCESSIVE_REPLAN: 재계획이 기준 횟수(기본: 재계획 상한) 이상 반복됨
- UNPLANNED_TOOL: 계획(plan_created)에 없던 단계·Tool이 호출됨

각 규칙은 ok / warning / indeterminate 중 하나다. 근거가 되는 이벤트가 없으면 '이상 없음'이 아니라 '판정 불가'로 남긴다.
실행 판정: 경고가 하나라도 있으면 anomaly, 경고 없이 판정 불가가 있으면 indeterminate, 모두 ok면 normal.
"""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from ..events.schema import now_iso

RULE_LABELS = {
    "REPEATED_CALL": "같은 입력 반복 호출",
    "EXCESSIVE_REPLAN": "과도한 재계획",
    "UNPLANNED_TOOL": "계획에 없던 Tool 호출",
}


def _rule(code: str, status: str, detail: str, evidence: list[int] | None = None) -> dict[str, Any]:
    return {"code": code, "label": RULE_LABELS[code], "status": status, "detail": detail, "evidence": evidence or []}


def inspect_run(events: list[dict[str, Any]], replan_threshold: int, run_id: str | None = None,
                session_id: str | None = None) -> dict[str, Any]:
    events = sorted(events, key=lambda e: e["seq"])
    by_type: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        by_type[e["type"]].append(e)
    complete = bool(by_type["run_started"]) and bool(by_type["run_finished"])
    plan_entered = any(e.get("node") == "plan" for e in by_type["node_entered"])
    calls, plans = by_type["tool_called"], by_type["plan_created"]
    rules = []

    # 1) 같은 입력 반복 호출: 실행 전체의 호출 기록이 있어야 판정할 수 있다
    if not complete:
        rules.append(_rule("REPEATED_CALL", "indeterminate", "실행 시작·종료 이벤트가 없어 호출 전체를 확인할 수 없음"))
    else:
        groups: dict[tuple[str, str], list[int]] = defaultdict(list)
        for e in calls:
            p = e["payload"]
            groups[(p.get("tool"), json.dumps(p.get("args"), sort_keys=True, ensure_ascii=False))].append(e["seq"])
        repeated = [(tool, seqs) for (tool, _), seqs in groups.items() if len(seqs) >= 2]
        if repeated:
            detail = "; ".join(f"{tool}이(가) 같은 입력으로 {len(seqs)}회 호출됨" for tool, seqs in repeated)
            rules.append(_rule("REPEATED_CALL", "warning", detail, [s for _, seqs in repeated for s in seqs]))
        else:
            rules.append(_rule("REPEATED_CALL", "ok", f"같은 입력의 반복 호출 없음 (Tool 호출 {len(calls)}회)"))

    # 2) 과도한 재계획: 계획 단계에 들어갔다면 판단 이벤트가 있어야 판정할 수 있다
    replans = by_type["replan_started"]
    judge_entered = any(e.get("node") == "judge" for e in by_type["node_entered"])
    if not plan_entered and not plans:
        rules.append(_rule("EXCESSIVE_REPLAN", "ok", "계획 단계가 없는 실행이라 재계획 해당 없음"))
    elif not plans or not judge_entered:
        rules.append(_rule("EXCESSIVE_REPLAN", "indeterminate", "계획 또는 판단 단계 이벤트가 없어 재계획 횟수를 확인할 수 없음"))
    elif len(replans) >= replan_threshold:
        rules.append(_rule("EXCESSIVE_REPLAN", "warning",
                           f"재계획 {len(replans)}회 (기준 {replan_threshold}회 이상): "
                           + " → ".join(e["payload"].get("change", "") for e in replans),
                           [e["seq"] for e in replans]))
    else:
        rules.append(_rule("EXCESSIVE_REPLAN", "ok", f"재계획 {len(replans)}회 (기준 {replan_threshold}회 미만)"))

    # 3) 계획에 없던 Tool 호출: 호출이 있으면 계획 이벤트가 있어야 대조할 수 있다
    if calls and not plans:
        rules.append(_rule("UNPLANNED_TOOL", "indeterminate", "Tool 호출은 있지만 계획 이벤트가 없어 대조할 수 없음",
                           [e["seq"] for e in calls]))
    else:
        planned = {(s.get("step_id"), s.get("tool")) for e in plans for s in e["payload"].get("steps", [])}
        extra = [e for e in calls if (e["payload"].get("step_id"), e["payload"].get("tool")) not in planned]
        if extra:
            detail = ", ".join(f"계획 단계 목록에 없는 단계 이름 '{e['payload'].get('step_id')}'로 {e['payload'].get('tool')} 호출"
                               for e in extra)
            rules.append(_rule("UNPLANNED_TOOL", "warning", f"계획에 없던 호출 {len(extra)}건: {detail}",
                               [e["seq"] for e in extra]))
        else:
            rules.append(_rule("UNPLANNED_TOOL", "ok", f"모든 Tool 호출({len(calls)}회)이 계획 단계와 일치"))

    warnings = [r for r in rules if r["status"] == "warning"]
    if not events:
        verdict = "indeterminate"
    elif warnings:
        verdict = "anomaly"
    elif any(r["status"] == "indeterminate" for r in rules):
        verdict = "indeterminate"
    else:
        verdict = "normal"
    first = events[0] if events else {}
    return {"run_id": run_id or first.get("run_id"), "session_id": session_id or first.get("session_id"),
            "verdict": verdict, "warning_count": len(warnings), "rules": rules, "checked_at": now_iso()}
