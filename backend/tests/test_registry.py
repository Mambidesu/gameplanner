"""F3001: Tool 명세 등록과 공통 응답 형식."""
from __future__ import annotations

import pytest

from app.tools import ErrorCode, ToolResult, build_default_registry


@pytest.fixture
def reg():
    return build_default_registry()


def test_registry_has_three_external_api_tools(reg):
    assert reg.names() == ["search_games", "get_game_details", "get_deal_info"]
    for spec in reg.specs():
        assert spec["category"] == "external_api"
        assert set(spec) == {"name", "category", "source", "requirement", "description", "input_schema"}
        assert spec["description"] and spec["input_schema"]["type"] == "object"
    assert [s["requirement"] for s in reg.specs()] == ["F3002", "F3003", "F3004"]
    assert [s["source"] for s in reg.specs()] == ["IGDB", "Steam Store", "CheapShark"]


def test_agent_specs_expose_only_name_description_schema(reg):
    for spec in reg.agent_specs():
        assert set(spec) == {"name", "description", "input_schema"}


def test_langchain_conversion(reg):
    tools = reg.langchain_tools()
    assert [t.name for t in tools] == reg.names()
    assert "min_players" in tools[0].args


def test_unknown_tool_returns_failure_not_exception(reg):
    r = reg.run("book_flight", {})
    assert isinstance(r, ToolResult) and r.ok is False
    assert r.error.code is ErrorCode.INVALID_INPUT


@pytest.mark.parametrize("name,args", [
    ("search_games", {}),                                           # 조건·이름 둘 다 없음
    ("search_games", {"min_players": 3, "name": "Dota 2"}),         # 둘 다 있음
    ("search_games", {"min_players": 0}),                           # 범위 밖
    ("search_games", {"min_players": 3, "region": "kr"}),           # 정의하지 않은 인자
    ("search_games", {"min_players": 3, "genres": ["zzz-장르"]}),   # 허용하지 않은 장르 키
    ("search_games", {"min_players": 3, "limit": 50}),
    ("get_game_details", {"steam_appids": []}),
    ("get_game_details", {"steam_appids": list(range(1, 12))}),     # 10개 초과
    ("get_game_details", {"steam_appids": [-5]}),
    ("get_deal_info", {"steam_appids": [1, 2, 3, 4, 5, 6]}),
])
def test_invalid_input_is_failure_response(reg, name, args):
    r = reg.run(name, args)
    assert r.ok is False and r.data is None
    assert r.error.code is ErrorCode.INVALID_INPUT and r.error.retryable is True
    assert "zzz" not in r.error.message          # 입력값을 그대로 노출하지 않음
    assert r.meta.requested == args


def test_unexpected_exception_is_wrapped(reg, monkeypatch):
    tool = reg.get("get_game_details")
    monkeypatch.setattr(type(tool), "_execute", lambda self, p, m: 1 / 0)
    r = tool.run({"steam_appids": [10]})
    assert r.ok is False and r.error.code is ErrorCode.UPSTREAM_ERROR
    assert "ZeroDivision" not in r.error.message


def test_result_shape_is_json_serializable(reg):
    r = reg.run("search_games", {})
    dumped = r.model_dump(mode="json")
    assert set(dumped) == {"ok", "data", "error", "meta"}
    assert set(dumped["error"]) == {"code", "message", "retryable", "details"}
