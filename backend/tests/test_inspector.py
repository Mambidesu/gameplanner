"""심화 F3020: 이상 징후 규칙 판정 단위 테스트 (합성 이벤트, LLM 없음)."""
from __future__ import annotations

from app.logging_agent.diagnosis import build_payload, limit_sentences
from app.logging_agent.inspector import inspect_run

PLAN = {"type": "plan_created", "node": "plan", "payload": {"round": 0, "steps": [
    {"step_id": "s1", "tool": "search_games"}, {"step_id": "s2", "tool": "get_game_details"},
    {"step_id": "s3", "tool": "get_deal_info"}]}}


def run(*events):
    out = []
    for i, e in enumerate(events, start=1):
        out.append({"seq": i, "type": e["type"], "node": e.get("node"), "payload": e.get("payload", {}),
                    "run_id": "r1", "session_id": "s1"})
    return out


def call(step, tool, **args):
    return {"type": "tool_called", "node": "execute", "payload": {"step_id": step, "tool": tool, "args": args}}


def node(name):
    return {"type": "node_entered", "node": name}


START, END = {"type": "run_started"}, {"type": "run_finished"}
REPLAN = {"type": "replan_started", "node": "judge", "payload": {"change": "다음 페이지 탐색"}}


def codes(result, status):
    return [r["code"] for r in result["rules"] if r["status"] == status]


def test_normal_run():
    r = inspect_run(run(START, node("plan"), PLAN, call("s1", "search_games", min_players=3), node("judge"),
                        call("s2", "get_game_details", steam_appids=[1, 2]), END), replan_threshold=3)
    assert r["verdict"] == "normal" and r["warning_count"] == 0 and codes(r, "ok") == ["REPEATED_CALL", "EXCESSIVE_REPLAN", "UNPLANNED_TOOL"]


def test_chitchat_run_is_normal_not_indeterminate():
    r = inspect_run(run(START, node("analyze"), node("respond"), END), replan_threshold=3)
    assert r["verdict"] == "normal"


def test_repeated_same_input():
    r = inspect_run(run(START, node("plan"), PLAN, call("s1", "search_games", min_players=3, offset=0),
                        call("s1", "search_games", offset=0, min_players=3), node("judge"), END), replan_threshold=3)
    assert r["verdict"] == "anomaly" and codes(r, "warning") == ["REPEATED_CALL"]
    rule = r["rules"][0]
    assert rule["evidence"] == [4, 5] and "2회" in rule["detail"]


def test_different_inputs_are_not_repeated():
    r = inspect_run(run(START, node("plan"), PLAN, call("s1", "search_games", offset=0), node("judge"),
                        call("s1", "search_games", offset=10), END), replan_threshold=3)
    assert r["verdict"] == "normal"


def test_excessive_replan():
    r = inspect_run(run(START, node("plan"), PLAN, node("judge"), REPLAN, REPLAN, REPLAN, END), replan_threshold=3)
    assert codes(r, "warning") == ["EXCESSIVE_REPLAN"] and "3회" in r["rules"][1]["detail"]
    r2 = inspect_run(run(START, node("plan"), PLAN, node("judge"), REPLAN, REPLAN, END), replan_threshold=3)
    assert r2["verdict"] == "normal"


def test_unplanned_tool():
    r = inspect_run(run(START, node("plan"), PLAN, call("s1", "search_games"), call("x9", "get_deal_info", steam_appids=[1]),
                        node("judge"), END), replan_threshold=3)
    assert codes(r, "warning") == ["UNPLANNED_TOOL"] and r["rules"][2]["evidence"] == [5]


def test_missing_evidence_is_indeterminate_not_normal():
    no_plan = inspect_run(run(START, node("plan"), call("s1", "search_games"), node("judge"), END), replan_threshold=3)
    assert no_plan["verdict"] == "indeterminate"
    assert set(codes(no_plan, "indeterminate")) == {"EXCESSIVE_REPLAN", "UNPLANNED_TOOL"}
    no_end = inspect_run(run(START, node("plan"), PLAN, call("s1", "search_games"), node("judge")), replan_threshold=3)
    assert no_end["verdict"] == "indeterminate" and codes(no_end, "indeterminate") == ["REPEATED_CALL"]
    assert inspect_run([], replan_threshold=3)["verdict"] == "indeterminate"


def test_warning_wins_over_indeterminate():
    r = inspect_run(run(START, node("plan"), PLAN, node("judge"), REPLAN, REPLAN, REPLAN), replan_threshold=3)
    assert r["verdict"] == "anomaly" and "REPEATED_CALL" in codes(r, "indeterminate")


def test_diagnosis_helpers():
    events = run(START, node("plan"), PLAN, call("s1", "search_games"), call("s1", "search_games"), node("judge"), END)
    ins = inspect_run(events, replan_threshold=3)
    payload = build_payload(ins, events)
    assert payload["warnings"][0]["rule"] == "같은 입력 반복 호출" and payload["timeline"]
    assert limit_sentences("하나. 둘. 셋. 넷.") == "하나. 둘. 셋."
