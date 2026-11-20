"""심화 F3020 검증: 이상 실행을 일부러 만들어 로깅 Agent가 식별하는지 실제 LLM·외부 API로 확인한다.

- 정상 실행: 판정 normal, LLM 진단 호출 0회
- 같은 입력 반복 호출: Tool 호출 함수를 감싸 search_games를 같은 입력으로 한 번 더 부름 → REPEATED_CALL
- 계획에 없던 Tool 호출: 계획에 없는 단계(x9)로 get_deal_info를 부름 → UNPLANNED_TOOL, 다음 요청에서 메인 Agent가 판정을 참조
- 과도한 재계획: R3(12명 협동 MOBA, 1만 원) → EXCESSIVE_REPLAN
- 근거 이벤트 없음: 로그 저장에서 plan_created를 빼면 → indeterminate ('이상 없음'이 아님)
운영 코드에는 시험용 장치를 넣지 않고, 이 스크립트 안에서만 함수를 감싼다.

실행: .venv/Scripts/python -X utf8 scripts/run_anomaly_checks.py
결과: docs/검증자료/anomaly/result.json
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["PLANNER_NO_AUTOAPP"] = "1"

import app.agent.execute as execute_mod  # noqa: E402
from app.container import build_container  # noqa: E402

KST = timezone(timedelta(hours=9))
OUT = ROOT / "docs" / "검증자료" / "anomaly"
DATA = ROOT / "backend" / "data" / "anomaly"
R1 = "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로."
R3 = "12명이서 PC 협동 MOBA 게임만, 총 1만 원."
ORIG_CALL = execute_mod.call_tool


def wrap(extra):
    def wrapped(ctx, step, args, records, round_, purpose=None):
        res = ORIG_CALL(ctx, step, args, records, round_, purpose)
        extra(ctx, step, args, records, round_)
        return res
    execute_mod.call_tool = wrapped


def unwrap():
    execute_mod.call_tool = ORIG_CALL


def record(c, case, expected, result, before_calls):
    ins = c.inspections.get_inspection(result["run_id"])
    dia = c.inspections.get_diagnosis(result["run_id"])
    warnings = [r["code"] for r in ins["rules"] if r["status"] == "warning"] if ins else []
    indeterminate = [r["code"] for r in ins["rules"] if r["status"] == "indeterminate"] if ins else []
    row = {"case": case, "expected": expected, "run_id": result["run_id"], "session_id": result["session_id"],
           "verdict": ins["verdict"] if ins else None, "warnings": warnings, "indeterminate": indeterminate,
           "rules": ins["rules"] if ins else [], "diagnosis": dia,
           "diagnosis_llm_calls": c.logging_agent.diagnosis_calls - before_calls,
           "references": [t["payload"] for t in result["trace"] if t["type"] == "inspection_referenced"],
           "plan_source": next((t["payload"]["source"] for t in result["trace"] if t["type"] == "plan_created"), None),
           "status": result["status"], "elapsed_ms": result["elapsed_ms"]}
    ok = row["verdict"] == expected["verdict"] and set(expected.get("warnings", [])) == set(warnings) \
        and (expected["diagnosis"] == (dia is not None))
    row["passed"] = ok
    print(f"[{'PASS' if ok else 'FAIL'}] {case}: 판정 {row['verdict']} 경고 {warnings} 판정불가 {indeterminate} "
          f"진단 LLM {row['diagnosis_llm_calls']}회")
    if dia:
        print(f"       진단({dia['status']}): {dia.get('text') or dia.get('reason')}")
    for ref in row["references"]:
        print(f"       메인 Agent 참조: {ref['verdict']} {ref['warning_codes']} → {ref['action']} (계획 출처 {row['plan_source']})")
    return row


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    c = build_container(data_dir=DATA, diagnosis_async=False)
    rows = []

    n = c.logging_agent.diagnosis_calls
    rows.append(record(c, "정상 실행 (R1)", {"verdict": "normal", "diagnosis": False}, c.runner.run(None, R1), n))

    wrap(lambda ctx, step, args, records, rnd: ORIG_CALL(ctx, step, args, records, rnd) if step["tool"] == "search_games" else None)
    n = c.logging_agent.diagnosis_calls
    try:
        r = c.runner.run(None, R1)
    finally:
        unwrap()
    rows.append(record(c, "같은 입력 반복 호출", {"verdict": "anomaly", "warnings": ["REPEATED_CALL"], "diagnosis": True}, r, n))

    def unplanned(ctx, step, args, records, rnd):
        if step["tool"] == "search_games":
            ORIG_CALL(ctx, {"step_id": "x9", "tool": "get_deal_info", "phase": "collect"}, {"steam_appids": [548430]}, records, rnd)
    wrap(unplanned)
    n = c.logging_agent.diagnosis_calls
    try:
        r = c.runner.run(None, R1)
    finally:
        unwrap()
    rows.append(record(c, "계획에 없던 Tool 호출", {"verdict": "anomaly", "warnings": ["UNPLANNED_TOOL"], "diagnosis": True}, r, n))
    n = c.logging_agent.diagnosis_calls
    rows.append(record(c, "다음 요청: 메인 Agent가 직전 판정 참조", {"verdict": "normal", "diagnosis": False},
                       c.runner.run(r["session_id"], "같은 조건에서 예산만 6만 원으로."), n))

    n = c.logging_agent.diagnosis_calls
    rows.append(record(c, "과도한 재계획 (R3)", {"verdict": "anomaly", "warnings": ["EXCESSIVE_REPLAN"], "diagnosis": True},
                       c.runner.run(None, R3), n))

    orig_append = c.logs_repo.append
    c.logs_repo.append = lambda e: None if e.type == "plan_created" else orig_append(e)
    n = c.logging_agent.diagnosis_calls
    try:
        r = c.runner.run(None, R1)
    finally:
        c.logs_repo.append = orig_append
    rows.append(record(c, "근거 이벤트 없음 (plan_created 미저장)", {"verdict": "indeterminate", "diagnosis": False}, r, n))

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps({"checked_at": datetime.now(KST).isoformat(timespec="seconds"),
                                                 "results": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"통과 {sum(r['passed'] for r in rows)}/{len(rows)} → {(OUT / 'result.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
