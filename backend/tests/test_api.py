"""백엔드 API (F3014~F3017) 테스트."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.container import build_container

from fakes import R1, R1_SPEC, FakeDeals, FakeDetails, FakeLLM, FakeSearch, item, registry


@pytest.fixture
def client(tmp_path):
    search = FakeSearch({("coop", 0, ()): [item(1, "Big Coop", 4, 101), item(2, "Mid Coop", 4, 102)]})
    llm = FakeLLM({R1: R1_SPEC})
    c = build_container(data_dir=tmp_path, registry=registry(search, FakeDetails({101: 21000, 102: 15000}), FakeDeals()),
                        llm_factory=lambda s: llm, diagnosis_async=False)
    return TestClient(create_app(c))


def test_status_endpoints(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["logging_agent"] == "on" and set(h["tools"]) == {"search_games", "get_game_details", "get_deal_info"}
    specs = client.get("/api/tools").json()
    assert [s["name"] for s in specs] == ["search_games", "get_game_details", "get_deal_info"]


def test_chat_response_shape(client):
    r = client.post("/api/chat", json={"message": R1})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["reply"]["kind"] == "recommendation"
    assert [x["rank"] for x in body["reply"]["recommendations"]] == [1, 2]
    assert body["trace"][0]["type"] == "run_started" and body["trace"][-1]["type"] == "run_finished"
    assert all(t["summary"] for t in body["trace"])


def test_chat_validation(client):
    assert client.post("/api/chat", json={"message": ""}).json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.post("/api/chat", json={"message": "hi", "session_id": "bad id!"}).status_code == 422


def test_plan_crud_and_overlaps(client):
    sid = client.post("/api/chat", json={"message": R1}).json()["session_id"]
    body = {"session_id": sid, "recommendation_rank": 1, "play_date": "2026-11-19", "start_time": "20:00", "end_time": "22:00"}
    first = client.post("/api/plans", json=body)
    assert first.status_code == 201 and first.json()["overlaps"] == []
    p1 = first.json()["plan"]
    assert p1["game_name"] == "Big Coop" and p1["total_cost_krw"] == 63000 and p1["participant_count"] == 3
    second = client.post("/api/plans", json={**body, "recommendation_rank": 2, "start_time": "21:00", "end_time": "23:00"}).json()
    assert second["overlaps"][0]["plan_id"] == p1["plan_id"]
    late = client.post("/api/plans", json={**body, "play_date": "2026-11-18", "start_time": "23:00", "end_time": "01:00"}).json()
    assert late["overlaps"] == []                                   # 11-18 23:00 ~ 11-19 01:00
    early = client.post("/api/plans", json={**body, "start_time": "00:30", "end_time": "02:00"}).json()
    assert [o["plan_id"] for o in early["overlaps"]] == [late["plan"]["plan_id"]]   # 전날 자정을 넘은 계획과 겹침
    items = client.get("/api/plans").json()["items"]
    assert [p["play_date"] for p in items] == ["2026-11-18", "2026-11-19", "2026-11-19", "2026-11-19"]
    assert client.get("/api/plans?date=2026-11-19").json()["items"][0]["overlap_ids"]

    upd = client.patch(f"/api/plans/{p1['plan_id']}", json={"participant_count": 4, "start_time": "10:00", "end_time": "11:00"}).json()
    assert upd["plan"]["total_cost_krw"] == 84000 and upd["overlaps"] == []
    assert client.patch(f"/api/plans/{p1['plan_id']}", json={"price_per_person_krw": 1}).status_code == 422   # 가격은 수정 불가
    assert client.patch(f"/api/plans/{p1['plan_id']}", json={"start_time": "11:00"}).json()["error"]["code"] == "INVALID_REQUEST"
    assert client.get(f"/api/plans/{p1['plan_id']}").json()["start_time"] == "10:00"
    assert client.delete(f"/api/plans/{p1['plan_id']}").status_code == 204
    assert client.get(f"/api/plans/{p1['plan_id']}").json()["error"]["code"] == "PLAN_NOT_FOUND"
    assert client.delete(f"/api/plans/{p1['plan_id']}").status_code == 404


def test_plan_create_errors(client):
    body = {"session_id": "s_unknown", "recommendation_rank": 1, "play_date": "2026-11-19", "start_time": "20:00", "end_time": "22:00"}
    assert client.post("/api/plans", json=body).json()["error"]["code"] == "SESSION_NOT_FOUND"
    sid = client.post("/api/chat", json={"message": R1}).json()["session_id"]
    assert client.post("/api/plans", json={**body, "session_id": sid, "recommendation_rank": 3}).json()["error"]["code"] == "RECOMMENDATION_NOT_FOUND"
    assert client.post("/api/plans", json={**body, "session_id": sid, "start_time": "25:00"}).status_code == 422


def test_logs_list_detail_delete_and_no_update(client):
    sid = client.post("/api/chat", json={"message": R1}).json()["session_id"]
    items = client.get("/api/logs").json()["items"]
    assert items[0]["session_id"] == sid and items[0]["title"] == R1 and items[0]["run_count"] == 1
    detail = client.get(f"/api/logs/{sid}").json()
    events = detail["runs"][0]["events"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1)) and detail["runs"][0]["status"] == "ok"
    run_id = detail["runs"][0]["run_id"]
    assert client.get(f"/api/logs/{sid}?run_id={run_id}").json()["runs"][0]["run_id"] == run_id
    assert client.put(f"/api/logs/{sid}", json={}).status_code == 405
    assert client.patch(f"/api/logs/{sid}", json={}).status_code == 405
    assert client.delete(f"/api/logs/{sid}").status_code == 204
    assert client.get(f"/api/logs/{sid}").json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_inspection_in_chat_and_logs(client):
    body = client.post("/api/chat", json={"message": R1}).json()
    assert body["inspection"]["verdict"] == "normal" and len(body["inspection"]["rules"]) == 3
    detail = client.get(f"/api/logs/{body['session_id']}").json()
    run = detail["runs"][0]
    assert run["inspection"]["run_id"] == body["run_id"] and run["diagnosis"] is None
    assert client.delete(f"/api/logs/{body['session_id']}").status_code == 204
    again = client.post("/api/chat", json={"message": R1, "session_id": body["session_id"]}).json()
    assert not [t for t in again["trace"] if t["type"] == "inspection_referenced"]   # 삭제한 판정은 참조하지 않음
