"""대표 시나리오 검증: 실제 LLM·외부 API로 대표 요청을 API를 거쳐 실행하고 결과를 기록한다.

실행: .venv/Scripts/python -X utf8 scripts/run_scenarios.py
결과: docs/scenarios/result.json (요청별 요약), docs/scenarios/log_<id>.json (전체 실행 로그 샘플)
데이터: backend/data/scenarios/ (매번 새로 만든다)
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

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import create_app  # noqa: E402
from app.container import build_container  # noqa: E402

KST = timezone(timedelta(hours=9))
OUT = ROOT / "docs" / "scenarios"
DATA = ROOT / "backend" / "data" / "scenarios"

# (id, 세션 묶음, 요청, 검증 유형, 환경변수 덮어쓰기)
SCENARIOS = [
    ("R1", "A", "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로.", "한 번에 충족", {}),
    ("R7", "A", "같은 조건에서 예산만 6만 원으로.", "Memory (바뀐 조건만 갱신)", {}),
    ("R9", "A", "같은 조건에서 다른 게임으로 추천해 줘.", "Memory (후보만 다시 구성)", {}),
    ("C1", "A", "1번으로 저장해 줘", "계획 확정 (plan_confirm)", {}),
    ("R2", "B", "4명이서 내일 밤 9시에 협동 게임 할 건데 총 2만 원 안으로.", "재계획 발생", {}),
    ("R3", "C", "12명이서 PC 협동 MOBA 게임만, 총 1만 원.", "상한 도달", {}),
    ("R4", "D", "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로.",
     "Tool 하나 실패 (CheapShark 거절)", {"CHEAPSHARK_USER_AGENT": "python-requests"}),
    ("R5", "E", "안녕! 이거 어떻게 쓰는 거야?", "Tool 불필요", {}),
    ("R6", "F", "친구들이랑 싸게 게임하고 싶어.", "되묻기", {}),
    ("R8", "G", "Deep Rock Galactic 몇 명까지 같이 할 수 있어?", "사실 조회", {}),
    ("X2", "H", "Deep Rock Galactic 지금 얼마야?", "사실 조회 (가격)", {}),
    ("X3", "I", "플스로 4명이서 할 게임 추천해줘.", "범위 밖", {}),
]


def summarize(body: dict) -> dict:
    reply = body["reply"]
    fin = next((t for t in body["trace"] if t["type"] == "run_finished"), {"payload": {}})["payload"]
    tools = [t["payload"]["tool"] for t in body["trace"] if t["type"] == "tool_called"]
    return {
        "status": body["status"], "kind": reply["kind"], "text": reply["text"], "elapsed_ms": body["elapsed_ms"],
        "llm_calls": fin.get("llm_calls"), "tool_calls": fin.get("tool_calls"), "cache_hits": fin.get("cache_hits"),
        "tools_called": tools, "nodes": [t["node"] for t in body["trace"] if t["type"] == "node_entered"],
        "replans": [r["change"] for r in body["replans"]],
        "recommendations": [{k: r.get(k) for k in ("rank", "name", "max_players", "price_krw", "total_cost_krw", "deal_status")}
                            for r in reply["recommendations"]],
        "excluded_by_reason": _count(reply["excluded"]),
        "reverse_criteria": [r["text"] for r in reply["reverse_criteria"]],
        "notices": reply["notices"], "fact": reply.get("fact"),
        "saved_plan": ({k: reply["saved_plan"][k] for k in ("plan_id", "game_name", "play_date", "start_time", "end_time",
                                                            "participant_count", "total_cost_krw")} if reply.get("saved_plan") else None),
        "run_id": body["run_id"],
        "inspection": ({"verdict": body["inspection"]["verdict"],
                        "warnings": [r["code"] for r in body["inspection"]["rules"] if r["status"] == "warning"]}
                       if body.get("inspection") else None),
    }


def _count(excluded: list[dict]) -> dict:
    out: dict[str, int] = {}
    for e in excluded:
        out[e["reason_code"]] = out.get(e["reason_code"], 0) + 1
    return out


def main():
    if DATA.exists():
        shutil.rmtree(DATA)
    container = build_container(data_dir=DATA)
    client = TestClient(create_app(container))
    sessions: dict[str, str] = {}
    results = []
    for rid, group, message, kind, env in SCENARIOS:
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            resp = client.post("/api/chat", json={"message": message, "session_id": sessions.get(group)})
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        body = resp.json()
        sessions[group] = body["session_id"]
        s = {"id": rid, "type": kind, "message": message, "http": resp.status_code, **summarize(body)}
        results.append(s)
        print(f"[{rid}] {kind} → {s['status']}/{s['kind']} {s['elapsed_ms']}ms LLM {s['llm_calls']} Tool {s['tool_calls']} "
              f"캐시 {s['cache_hits']} 재계획 {len(s['replans'])}")
        print(f"     {s['text'][:160]}")
        if s["inspection"]:
            print(f"     이상 징후 판정: {s['inspection']['verdict']} {s['inspection']['warnings']}")
        for r in s["recommendations"]:
            print(f"     · {r}")
        if s["replans"]:
            print(f"     재계획: {s['replans']}")
        if s["reverse_criteria"] and not s["recommendations"]:
            print(f"     역산: {s['reverse_criteria']}")
    container.logging_agent.flush()          # 이상 판정 실행의 LLM 진단이 끝날 때까지 기다린다
    for s in results:
        dia = container.inspections.get_diagnosis(s["run_id"])
        s["diagnosis"] = {k: dia[k] for k in ("status", "text", "reason")} if dia else None
        if dia:
            print(f"[{s['id']}] 진단({dia['status']}): {dia.get('text') or dia.get('reason')}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps({"checked_at": datetime.now(KST).isoformat(timespec="seconds"),
                                                 "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    for group, rid in (("A", "R1"), ("B", "R2"), ("C", "R3")):
        detail = client.get(f"/api/logs/{sessions[group]}").json()
        (OUT / f"log_{rid}.json").write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved:", (OUT / "result.json").relative_to(ROOT))


if __name__ == "__main__":
    main()
