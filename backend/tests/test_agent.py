"""메인 Agent 실행 흐름 (F3005~F3016) 테스트. 가짜 LLM·가짜 Tool로 결정적으로 확인한다."""
from __future__ import annotations

import pytest

from app.agent.analyze import AnalysisResult, apply_rules, party_basis_rule
from app.agent.judge import evaluate, next_change
from app.agent.llm import LLMNotConfigured
from app.agent.plan import init_replan, validate_plan
from app.container import build_container
from app.tools.base import ErrorCode

from fakes import R1, R1_SPEC, FakeDeals, FakeDetails, FakeLLM, FakeSearch, item, registry

PAGE0 = [item(1, "Big Coop", 4, 101), item(2, "Duo Only", 2, 102), item(3, "No Info", None, 103),
         item(4, "Pricey", 6, 104), item(5, "No Steam", 4, None)]
PRICES = {101: 21000, 102: 5000, 104: 70000, 201: 0, 202: 9000}


def make(tmp_path, search=None, details=None, deals=None, analyses=None, logging=True, **llm_kw):
    search = search or FakeSearch({("coop", 0, ()): PAGE0})
    details = details or FakeDetails(PRICES)
    deals = deals or FakeDeals()
    llm = FakeLLM(analyses or {R1: R1_SPEC}, **llm_kw)
    c = build_container(data_dir=tmp_path, registry=registry(search, details, deals), llm_factory=lambda s: llm,
                        logging_enabled=logging, diagnosis_async=False)
    return c, search, details, deals, llm


def types(result):
    return [t["type"] for t in result["trace"]]


def nodes(result):
    return [t["node"] for t in result["trace"] if t["type"] == "node_entered"]


# --------------------------------------------------------------------------- 실행 흐름
def test_one_shot_recommendation_flow(tmp_path):
    c, search, details, deals, llm = make(tmp_path, plan_tools=["search_games", "get_game_details"])
    r = c.runner.run(None, R1)
    assert r["status"] == "ok" and r["reply"]["kind"] == "recommendation"
    assert nodes(r) == ["analyze", "plan", "execute", "judge", "execute", "judge", "respond"]
    recs = r["reply"]["recommendations"]
    assert [x["name"] for x in recs] == ["Big Coop"]
    assert recs[0]["total_cost_krw"] == 63000 and recs[0]["deal_status"] == "OK"
    reasons = {e["name"]: e["reason_code"] for e in r["reply"]["excluded"]}
    assert reasons == {"Duo Only": "NOT_ENOUGH_PLAYERS", "No Info": "NO_PLAYER_INFO", "Pricey": "OVER_BUDGET", "No Steam": "NO_STEAM_ID"}
    assert details.calls == [[101, 104]]                 # 인원이 맞는 후보만 가격 조회
    assert deals.calls == [[101]]
    plan_ev = next(t for t in r["trace"] if t["type"] == "plan_created")
    assert plan_ev["payload"]["source"] == "llm+rule" and "필수 Tool 추가: get_deal_info" in plan_ev["payload"]["repairs"]
    intent_ev = next(t for t in r["trace"] if t["type"] == "llm_decision")
    assert intent_ev["payload"]["decision"] == "plan_create" and intent_ev["payload"]["reason"]
    analyze_exit = next(t for t in r["trace"] if t["type"] == "node_exited" and t["node"] == "analyze")
    assert analyze_exit["payload"]["summary"]["intent"] == "plan_create" and analyze_exit["payload"]["summary"]["intent_reason"]
    assert r["reply"]["criteria"]["formulas"][1].startswith("총비용 = 1인 원화 가격 × 3명")
    assert c.memory_repo.get(r["session_id"])["last_recommendations"][0]["name"] == "Big Coop"


def test_replan_reuses_results(tmp_path):
    search = FakeSearch({("coop", 0, ()): PAGE0, ("coop", 5, ()): [item(6, "Cheap Coop", 5, 202)]})
    c, _, details, _, _ = make(tmp_path, search=search, analyses={R1: {**R1_SPEC, "budget_krw": 30000, "budget_text": "총예산 10만 원"}})
    r = c.runner.run(None, R1)
    assert r["status"] == "ok" and r["replans"][0]["change"] == "다음 페이지 탐색"
    assert [x["name"] for x in r["reply"]["recommendations"]] == ["Cheap Coop"]
    assert details.calls == [[101, 104], [202]]          # 이미 조회한 가격은 다시 부르지 않음
    assert "replan_started" in types(r)
    assert nodes(r).count("plan") == 2


def test_replan_limit_reached_with_reverse_criteria(tmp_path):
    spec = {**R1_SPEC, "budget_krw": 1000}
    c, search, _, _, _ = make(tmp_path, analyses={R1: spec})
    r = c.runner.run(None, R1)
    assert r["status"] == "limit_reached" and len(r["replans"]) == 3
    assert [h["change"].split(":")[0] for h in r["replans"]] == ["다음 페이지 탐색", "게임 유형 완화", "다음 페이지 탐색 (장르 제거 적용 불가로 대체)"]
    kinds = {x["kind"] for x in r["reply"]["reverse_criteria"]}
    assert {"budget", "per_person"} <= kinds
    assert "replan_limit_reached" in types(r)
    assert [cl["game_mode"] for cl in search.calls] == ["coop", "coop", "multiplayer", "multiplayer"]
    keys = [(cl["game_mode"], cl["offset"], tuple(cl["exclude_ids"])) for cl in search.calls]
    assert len(set(keys)) == len(keys)                     # 결과 없는 페이지 뒤에도 같은 입력으로 다시 부르지 않음


def test_strict_mode_is_not_relaxed(tmp_path):
    spec = {**R1_SPEC, "budget_krw": 1000, "mode_strict": True, "mode_strict_text": "협동만"}
    msg = R1.replace("협동 위주로", "협동 위주로, 협동만")
    c, search, _, _, _ = make(tmp_path, analyses={msg: spec})
    r = c.runner.run(None, msg)
    assert "게임 유형 완화 적용 불가로 대체" in r["replans"][1]["change"]
    assert {cl["game_mode"] for cl in search.calls} == {"coop"}
    offsets = [cl["offset"] for cl in search.calls]
    assert len(set(offsets)) == len(offsets)               # 결과 없는 페이지 뒤에도 같은 오프셋으로 다시 부르지 않음 (F3020이 찾은 결함)


def test_chitchat_skips_plan(tmp_path):
    msg = "안녕! 이거 어떻게 쓰는 거야?"
    c, search, *_ = make(tmp_path, analyses={msg: {"intent": "chitchat"}})
    r = c.runner.run(None, msg)
    assert r["reply"]["kind"] == "chitchat" and nodes(r) == ["analyze", "respond"]
    assert search.calls == []


def test_missing_party_asks_before_tools(tmp_path):
    msg = "친구들이랑 싸게 게임하고 싶어."
    c, search, *_ = make(tmp_path, analyses={msg: {"intent": "plan_create"}})
    r = c.runner.run(None, msg)
    assert r["status"] == "clarify" and "몇 명" in r["reply"]["text"]
    assert search.calls == [] and "clarification_requested" in types(r)


def test_fatal_missing_key_does_not_replan(tmp_path):
    c, search, details, _, _ = make(tmp_path, search=FakeSearch(fail=ErrorCode.MISSING_API_KEY))
    r = c.runner.run(None, R1)
    assert r["status"] == "error" and "IGDB_CLIENT_ID" in r["reply"]["text"]
    assert r["replans"] == [] and details.calls == []
    assert "tool_skipped" in types(r)


def test_deal_tool_failure_keeps_recommendation(tmp_path):
    c, *_ = make(tmp_path, deals=FakeDeals(fail=ErrorCode.UPSTREAM_ERROR))
    r = c.runner.run(None, R1)
    assert r["status"] == "ok" and r["reply"]["recommendations"][0]["deal_status"] == "FAILED"
    assert any("할인 정보를 가져오지 못했어요" in n for n in r["reply"]["notices"])
    failed = [t for t in r["trace"] if t["type"] == "tool_returned" and not t["payload"]["ok"]]
    assert failed and failed[0]["payload"]["error_code"] == "UPSTREAM_ERROR"


def test_followup_changes_only_budget_and_uses_cache(tmp_path):
    r7 = "같은 조건에서 예산만 7만 원으로."
    analyses = {R1: R1_SPEC, r7: {"intent": "plan_create", "is_followup": True, "budget_krw": 70000,
                                  "budget_basis": "total", "budget_text": "예산만 7만 원"}}
    c, search, details, deals, _ = make(tmp_path, analyses=analyses)
    first = c.runner.run(None, R1)
    second = c.runner.run(first["session_id"], r7)
    cond = next(t for t in second["trace"] if t["type"] == "conditions_extracted")["payload"]
    assert cond["changed_fields"] == ["budget_krw"] and cond["conditions"]["party_size"] == 3
    assert cond["conditions"]["start_time"] == "20:00"
    assert len(search.calls) == 1 and len(details.calls) == 1 and len(deals.calls) == 1   # 모두 캐시 사용
    assert "tool_cache_hit" in types(second)


def test_followup_other_games_excludes_previous(tmp_path):
    other = "같은 조건에서 다른 게임으로 추천해 줘."
    analyses = {R1: R1_SPEC, other: {"intent": "plan_create", "is_followup": True, "exclude_previous": True,
                                     "exclude_text": "다른 게임으로"}}
    search = FakeSearch({("coop", 0, ()): PAGE0, ("coop", 5, ()): [item(6, "Cheap Coop", 5, 202)]})
    c, _, details, _, _ = make(tmp_path, search=search, analyses=analyses)
    first = c.runner.run(None, R1)
    second = c.runner.run(first["session_id"], other)
    assert [x["name"] for x in second["reply"]["recommendations"]] == ["Cheap Coop"]
    reasons = {e["name"]: e["reason_code"] for e in second["reply"]["excluded"]}
    assert reasons["Big Coop"] == "ALREADY_RECOMMENDED"
    assert second["replans"][0]["change"] == "다음 페이지 탐색"          # 남은 후보가 없어 다음 페이지에서 찾음
    assert details.calls == [[101, 104], [202]]                            # 이미 조회한 가격은 캐시 사용
    assert any("직전에 추천한 게임 1개" in n for n in second["reply"]["notices"])
    cond = next(t for t in second["trace"] if t["type"] == "conditions_extracted")["payload"]
    assert cond["changed_fields"] == ["exclude_igdb_ids"] and cond["conditions"]["party_size"] == 3
    third = c.runner.run(first["session_id"], other)                       # 한 번 더: 앞의 두 추천을 모두 뺌
    assert {e["name"] for e in third["reply"]["excluded"] if e["reason_code"] == "ALREADY_RECOMMENDED"} == {"Big Coop", "Cheap Coop"}


def test_exclude_previous_needs_evidence_and_history():
    msg = "같은 조건에서 다른 게임으로 추천해 줘."
    memory = {"conditions": {"party_size": 3, "game_mode": "coop"}, "last_recommendations": [{"rank": 1, "name": "A", "igdb_id": 7}]}
    ok = apply_rules(msg, analysis(is_followup=True, exclude_previous=True, exclude_text="다른 게임으로"), memory)
    assert ok["conditions"]["exclude_igdb_ids"] == [7] and ok["conditions"]["party_size"] == 3
    by_rule = apply_rules("이거 말고 또 다른 거 있어?", analysis(is_followup=False), memory)   # LLM이 표시하지 않아도 규칙으로 인식
    assert by_rule["conditions"]["exclude_igdb_ids"] == [7] and by_rule["conditions"]["party_size"] == 3
    no_evidence = apply_rules("새로운 걸로 추천해 줘", analysis(is_followup=True, exclude_previous=True, exclude_text="새로운 걸로"), memory)
    assert "exclude_igdb_ids" not in no_evidence["conditions"]
    no_history = apply_rules(msg, analysis(is_followup=True, exclude_previous=True, exclude_text="다른 게임으로"), {})
    assert "exclude_igdb_ids" not in no_history["conditions"]


def test_plan_confirm_saves_and_reports_overlap(tmp_path):
    confirm = "1번으로 저장해 줘"
    analyses = {R1: R1_SPEC, confirm: {"intent": "plan_confirm", "selection_rank": 1, "selection_text": "1번"}}
    c, *_ = make(tmp_path, analyses=analyses)
    first = c.runner.run(None, R1)
    saved = c.runner.run(first["session_id"], confirm)
    assert saved["reply"]["kind"] == "plan_saved"
    plan = saved["reply"]["saved_plan"]
    assert (plan["play_date"], plan["start_time"], plan["end_time"]) == ("2026-11-19", "20:00", "22:00")
    assert plan["price_per_person_krw"] == 21000 and plan["total_cost_krw"] == 63000
    again = c.runner.run(first["session_id"], confirm)
    assert again["reply"]["overlaps"][0]["plan_id"] == plan["plan_id"]
    assert "plan_saved" in types(again)


def test_logging_agent_off_main_agent_still_works(tmp_path):
    c, *_ = make(tmp_path, logging=False)
    r = c.runner.run(None, R1)
    assert r["status"] == "ok" and r["trace"]                      # 화면 추적은 별도 구독자로 유지
    assert c.logs_repo.list_sessions() == []


def test_logs_are_stored_per_session_in_order(tmp_path):
    c, *_ = make(tmp_path)
    a = c.runner.run(None, R1)
    b = c.runner.run(None, R1)
    sessions = {s["session_id"]: s for s in c.logs_repo.list_sessions()}
    assert set(sessions) == {a["session_id"], b["session_id"]}
    detail = c.logs_repo.get_session(a["session_id"])
    seqs = [e["seq"] for e in detail["runs"][0]["events"]]
    assert seqs == sorted(seqs) and detail["runs"][0]["events"][0]["type"] == "run_started"
    assert all(e["payload"] for e in detail["runs"][0]["events"] if e["type"] == "tool_called")
    assert c.logging_agent.failed == 0


def test_logging_failure_does_not_break_chat(tmp_path, monkeypatch):
    c, *_ = make(tmp_path)
    monkeypatch.setattr(c.logs_repo, "append", lambda e: (_ for _ in ()).throw(OSError("disk full")))
    r = c.runner.run(None, R1)
    assert r["status"] == "ok" and c.logging_agent.failed > 0


def test_summary_with_unknown_number_falls_back(tmp_path):
    c, *_ = make(tmp_path, text="Big Coop은 1인 999,999원이에요.")
    r = c.runner.run(None, R1)
    assert "999,999" not in r["reply"]["text"] and "Big Coop" in r["reply"]["text"]
    summary = [t for t in r["trace"] if t["type"] == "llm_decision" and t["payload"]["kind"] == "summary"][0]
    assert summary["payload"]["fallback"] is True


def test_plan_llm_failure_uses_template(tmp_path):
    c, *_ = make(tmp_path, fail_plan=True)
    r = c.runner.run(None, R1)
    assert r["status"] == "ok"
    plan_ev = next(t for t in r["trace"] if t["type"] == "plan_created")
    assert plan_ev["payload"]["source"] == "template" and "plan_validation_failed" in types(r)


def test_llm_not_configured(tmp_path):
    def factory(s):
        raise LLMNotConfigured("OPENAI_API_KEY")
    c = build_container(data_dir=tmp_path, registry=registry(FakeSearch(), FakeDetails({}), FakeDeals()), llm_factory=factory)
    r = c.runner.run(None, R1)
    assert r["status"] == "error" and "OPENAI_API_KEY" in r["reply"]["text"]


def test_fact_query(tmp_path):
    msg = "Deep Rock Galactic 몇 명까지 같이 할 수 있어?"
    search = FakeSearch(by_name={"Deep Rock Galactic": item(9, "Deep Rock Galactic", 4, 548430)})
    c, _, details, _, _ = make(tmp_path, search=search, plan_tools=["search_games"],
                               analyses={msg: {"intent": "fact_query", "game_name": "Deep Rock Galactic",
                                               "game_name_text": "Deep Rock Galactic"}})
    r = c.runner.run(None, msg)
    assert r["reply"]["kind"] == "fact" and r["reply"]["fact"]["max_coop_players"] == 4
    assert details.calls == []                            # 인원 질문이면 가격 Tool을 부르지 않음


# --------------------------------------------------------------------------- 규칙 단위
def analysis(**kw):
    return AnalysisResult(**{"intent": "plan_create", "intent_reason": "t", "is_followup": False, **kw})


@pytest.mark.parametrize("text,llm,expected", [
    ("나 포함 3명이서", "ambiguous", "total"), ("12명이서", "ambiguous", "total"), ("친구 3명이랑", "total", "friends_only"),
    ("친구 3명이서", "total", "ambiguous"), ("셋이서", "total", "total"),
])
def test_party_basis_rule(text, llm, expected):
    assert party_basis_rule(text, llm) == expected


def test_rules_drop_conditions_without_evidence():
    msg = "4명이서 협동 게임 할 건데 총 2만 원 안으로."
    r = apply_rules(msg, analysis(party_size=4, party_text="4명이서", budget_krw=20000, budget_basis="total",
                                  budget_text="총 2만 원", platform="pc", platform_text="PC로",
                                  game_mode="coop", mode_text="협동 게임", mode_strict=True, mode_strict_text="협동 게임"), None)
    assert r["dropped_fields"] == ["platform"] and r["conditions"]["platform"] == "pc"
    assert r["defaults_applied"] == ["platform=pc"] and r["conditions"]["mode_strict"] is False


def test_rules_per_person_budget_and_friends():
    msg = "친구 3명이랑 1인 1만 원 정도로"
    r = apply_rules(msg, analysis(party_size=3, party_text="친구 3명이랑", budget_krw=10000, budget_basis="per_person",
                                  budget_text="1인 1만 원"), None)
    assert r["conditions"]["party_size"] == 4 and r["conditions"]["budget_krw"] == 40000


def test_rules_strict_genre_and_end_time():
    msg = "12명이서 PC 협동 MOBA 게임만, 총 1만 원. 밤 9시부터 3시간"
    r = apply_rules(msg, analysis(party_size=12, party_text="12명이서", genres=["MOBA"], genre_text="MOBA",
                                  genre_strict=True, genre_strict_text="MOBA 게임만", game_mode="coop", mode_text="협동",
                                  mode_strict=True, mode_strict_text="협동 MOBA 게임만", start_time="21:00",
                                  duration_minutes=180, time_text="밤 9시부터 3시간"), None)
    c = r["conditions"]
    assert c["genre_strict"] and c["mode_strict"] and c["end_time"] == "00:00"


def test_validate_plan_repairs():
    tools, repairs = validate_plan("plan_create", ["get_game_details", "search_games", "book_flight"])
    assert tools == ["search_games", "get_game_details", "get_deal_info"]
    assert any("book_flight" in x for x in repairs) and any("get_deal_info" in x for x in repairs)
    assert validate_plan("fact_query", ["search_games"]) == (["search_games"], [])


def test_evaluate_order_and_reverse():
    cands = [item(1, "A", 2, 11), item(2, "B", 5, 12), item(3, "C", 5, 13)]
    ev = evaluate(cands, {"12": {"status": "OK", "final_krw": 30000, "is_free": False},
                          "13": {"status": "NO_PRICE", "status_reason": "출시 예정"}}, party=4, budget=50000)
    assert ev["passed"] == []
    assert [e["reason_code"] for e in ev["excluded"]] == ["NOT_ENOUGH_PLAYERS", "OVER_BUDGET", "NO_PRICE"]
    kinds = {r["kind"]: r["value"] for r in ev["reverse_criteria"]}
    assert kinds["budget"] == 120000 and kinds["per_person"] == 12500


def test_next_change_sequence():
    cond = {"game_mode": "coop", "mode_strict": False, "genres": ["슈팅"], "genre_strict": False}
    rp = init_replan(cond, 3)
    rp["next_offset"], rp["seen_ids"] = 10, [1, 2]
    rp = next_change(rp, cond)
    assert rp["offset"] == 10 and rp["count"] == 1
    rp = next_change(rp, cond)
    assert rp["game_mode"] == "multiplayer" and rp["offset"] == 0 and rp["exclude_ids"] == [1, 2]
    rp = next_change(rp, cond)
    assert rp["genres"] == [] and rp["count"] == 3


# --------------------------------------------------------------------------- 심화 F3020: 이상 징후 판단
import app.agent.execute as execute_mod  # noqa: E402


def _wrap_call_tool(monkeypatch, extra):
    orig = execute_mod.call_tool

    def wrapped(ctx, step, args, records, round_, purpose=None):
        res = orig(ctx, step, args, records, round_, purpose)
        extra(orig, ctx, step, args, records, round_)
        return res
    monkeypatch.setattr(execute_mod, "call_tool", wrapped)


def test_normal_run_has_no_diagnosis(tmp_path):
    c, _, _, _, llm = make(tmp_path)
    r = c.runner.run(None, R1)
    ins = c.inspections.get_inspection(r["run_id"])
    assert ins["verdict"] == "normal" and ins["warning_count"] == 0
    assert c.inspections.get_diagnosis(r["run_id"]) is None
    assert c.logging_agent.diagnosis_calls == 0 and "diagnosis" not in llm.calls      # 정상 실행에는 LLM을 부르지 않음


def test_repeated_call_is_flagged_and_diagnosed(tmp_path, monkeypatch):
    def twice(orig, ctx, step, args, records, round_):
        if step["tool"] == "search_games":
            orig(ctx, step, args, records, round_)
    _wrap_call_tool(monkeypatch, twice)
    c, _, _, _, llm = make(tmp_path)
    r = c.runner.run(None, R1)
    ins = c.inspections.get_inspection(r["run_id"])
    assert ins["verdict"] == "anomaly" and [x["code"] for x in ins["rules"] if x["status"] == "warning"] == ["REPEATED_CALL"]
    dia = c.inspections.get_diagnosis(r["run_id"])
    assert dia["status"] == "done" and dia["text"].count(".") <= 3
    assert c.inspections.get_inspection(r["run_id"])["warning_count"] == 1             # 진단이 경고 수에 섞이지 않음
    assert llm.calls.count("diagnosis") == 1


def test_unplanned_tool_is_flagged_and_next_plan_references_it(tmp_path, monkeypatch):
    def unplanned(orig, ctx, step, args, records, round_):
        if step["tool"] == "search_games":
            orig(ctx, {"step_id": "x9", "tool": "get_deal_info", "phase": "collect"}, {"steam_appids": [102]}, records, round_)
    _wrap_call_tool(monkeypatch, unplanned)
    c, _, _, _, llm = make(tmp_path)
    first = c.runner.run(None, R1)
    ins = c.inspections.get_inspection(first["run_id"])
    assert [x["code"] for x in ins["rules"] if x["status"] == "warning"] == ["UNPLANNED_TOOL"]
    monkeypatch.undo()
    plan_calls_before = llm.calls.count("PlanDraft")
    second = c.runner.run(first["session_id"], R1)
    ref = next(t for t in second["trace"] if t["type"] == "inspection_referenced")
    assert ref["payload"]["verdict"] == "anomaly" and ref["payload"]["warning_codes"] == ["UNPLANNED_TOOL"]
    plan_ev = next(t for t in second["trace"] if t["type"] == "plan_created")
    assert plan_ev["payload"]["source"] == "template(inspection)"
    assert llm.calls.count("PlanDraft") == plan_calls_before                             # LLM 계획을 부르지 않음
    assert c.inspections.get_inspection(second["run_id"])["verdict"] == "normal"


def test_excessive_replan_is_flagged(tmp_path):
    c, *_ = make(tmp_path, analyses={R1: {**R1_SPEC, "budget_krw": 1000}})
    r = c.runner.run(None, R1)
    ins = c.inspections.get_inspection(r["run_id"])
    assert ins["verdict"] == "anomaly" and [x["code"] for x in ins["rules"] if x["status"] == "warning"] == ["EXCESSIVE_REPLAN"]


def test_missing_events_give_indeterminate(tmp_path, monkeypatch):
    c, _, _, _, llm = make(tmp_path)
    orig = c.logs_repo.append
    monkeypatch.setattr(c.logs_repo, "append", lambda e: None if e.type == "plan_created" else orig(e))
    r = c.runner.run(None, R1)
    ins = c.inspections.get_inspection(r["run_id"])
    assert ins["verdict"] == "indeterminate"                                               # '이상 없음'이 아니라 '판정 불가'
    assert c.inspections.get_diagnosis(r["run_id"]) is None and "diagnosis" not in llm.calls


def test_diagnosis_failure_keeps_inspection_and_logs(tmp_path):
    c, *_ = make(tmp_path, analyses={R1: {**R1_SPEC, "budget_krw": 1000}}, fail_diagnosis=True)
    r = c.runner.run(None, R1)
    assert c.inspections.get_inspection(r["run_id"])["verdict"] == "anomaly"
    dia = c.inspections.get_diagnosis(r["run_id"])
    assert dia["status"] == "failed" and "RuntimeError" in dia["reason"]
    assert c.logs_repo.get_session(r["session_id"])["runs"][0]["events"]


def test_async_diagnosis_does_not_block(tmp_path):
    llm = FakeLLM({R1: {**R1_SPEC, "budget_krw": 1000}})
    c = build_container(data_dir=tmp_path, registry=registry(FakeSearch({("coop", 0, ()): PAGE0}), FakeDetails(PRICES), FakeDeals()),
                        llm_factory=lambda s: llm, diagnosis_async=True)
    r = c.runner.run(None, R1)
    assert c.inspections.get_inspection(r["run_id"])["verdict"] == "anomaly"            # 판정은 응답 전에 끝남
    c.logging_agent.flush()
    assert c.inspections.get_diagnosis(r["run_id"])["status"] == "done"
