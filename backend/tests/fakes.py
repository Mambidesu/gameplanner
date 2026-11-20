"""Agent·API 테스트용 가짜 LLM과 가짜 Tool. Tool 이름·설명·입력 스키마는 실제 Tool을 그대로 상속한다."""
from __future__ import annotations

from typing import Any, Callable

from app.agent.analyze import AnalysisResult
from app.tools.base import ErrorCode, ToolFailure, ToolMeta
from app.tools.cheapshark import GetDealInfoTool
from app.tools.igdb import SearchGamesTool
from app.tools.registry import ToolRegistry
from app.tools.steam_store import GetGameDetailsTool


def item(igdb_id: int, name: str, max_players: int | None, appid: int | None, basis: str = "onlinecoopmax",
         platform: str | None = "pc") -> dict[str, Any]:
    status = "NO_PLAYER_INFO" if max_players is None else ("NO_STEAM_ID" if appid is None else "OK")
    return {"igdb_id": igdb_id, "name": name, "genres": [], "game_modes": ["Co-operative"], "max_players": max_players,
            "player_basis": basis, "player_platform": platform if max_players else None, "max_coop_players": max_players,
            "max_online_players": max_players, "steam_appid": appid, "alt_steam_appids": [], "release_year": 2020,
            "rating": 80.0, "rating_count": 100, "status": status}


class FakeSearch(SearchGamesTool):
    """pages: (game_mode, offset, tuple(genres)) → 항목 목록. 없으면 NO_RESULT."""

    def __init__(self, pages: dict | None = None, by_name: dict | None = None, fail: ErrorCode | None = None):
        self.pages, self.by_name, self.fail, self.calls = pages or {}, by_name or {}, fail, []

    def missing_config(self):
        return []

    def _execute(self, p, meta: ToolMeta):
        self.calls.append(p.model_dump())
        if self.fail:
            raise ToolFailure(self.fail, "fake failure", {"missing": ["IGDB_CLIENT_ID"]} if self.fail is ErrorCode.MISSING_API_KEY else None)
        if p.name:
            if p.name not in self.by_name:
                raise ToolFailure(ErrorCode.NO_RESULT, "없음")
            return {"items": [self.by_name[p.name]], "next_offset": None}
        items = self.pages.get((p.game_mode, p.offset, tuple(p.genres)), [])
        items = [i for i in items if i["igdb_id"] not in p.exclude_ids]
        if not items:
            raise ToolFailure(ErrorCode.NO_RESULT, "조건에 맞는 게임이 없습니다.")
        return {"items": items, "next_offset": p.offset + len(items)}


class FakeDetails(GetGameDetailsTool):
    """prices: appid → 원화 가격(0이면 무료) 또는 'NO_PRICE'."""

    def __init__(self, prices: dict[int, Any]):
        self.prices, self.calls = prices, []

    def _execute(self, p, meta: ToolMeta):
        self.calls.append(list(p.steam_appids))
        items = []
        for a in p.steam_appids:
            v = self.prices.get(a, "NO_PRICE")
            if v == "NO_PRICE":
                items.append({"steam_appid": a, "status": "NO_PRICE", "status_reason": "한국 판매 가격 없음"})
            else:
                items.append({"steam_appid": a, "name": f"Game {a}", "is_free": v == 0, "currency": "KRW",
                              "initial_krw": v, "final_krw": v, "discount_pct": 0, "genres": ["액션"], "required_age": 0,
                              "has_online_coop": True, "header_image": None,
                              "store_url": f"https://store.steampowered.com/app/{a}", "status": "OK"})
        return {"items": items, "checked_at": "2026-11-19T20:00:00+09:00"}


class FakeDeals(GetDealInfoTool):
    def __init__(self, fail: ErrorCode | None = None):
        self.fail, self.calls = fail, []

    def _execute(self, p, meta: ToolMeta):
        self.calls.append(list(p.steam_appids))
        if self.fail:
            raise ToolFailure(self.fail, "CheapShark가 요청을 거절했습니다 (HTTP 400).")
        return {"items": [{"steam_appid": a, "title": f"Game {a}", "cheapest_now_usd": 9.99, "retail_usd": 19.99,
                           "savings_pct": 50, "cheapest_store": "Steam", "deal_url": "https://www.cheapshark.com/redirect?dealID=x",
                           "cheapest_ever_usd": 4.99, "cheapest_ever_date": "2025-01-01", "deals_count": 1, "status": "OK"}
                          for a in p.steam_appids]}


def registry(search: FakeSearch, details: FakeDetails, deals: FakeDeals) -> ToolRegistry:
    return ToolRegistry([search, details, deals])


class FakeLLM:
    """analyses: 사용자 메시지 → AnalysisResult 인자 dict. plan_tools: 계획 수립 단계가 고를 Tool 목록."""

    model = "fake-llm"

    def __init__(self, analyses: dict[str, dict], plan_tools: list[str] | None = None, text: str | Callable = "답변입니다.",
                 fail_plan: bool = False, diagnosis: str = "메인 Agent의 Tool 호출 문제입니다. 근거는 경고 이벤트입니다. 호출 규칙을 고치세요.",
                 fail_diagnosis: bool = False):
        self.analyses, self.plan_tools, self.text_value, self.fail_plan = analyses, plan_tools, text, fail_plan
        self.diagnosis_value, self.fail_diagnosis = diagnosis, fail_diagnosis
        self.calls: list[str] = []

    def structured(self, schema, system: str, user: str):
        self.calls.append(schema.__name__)
        if schema.__name__ == "AnalysisResult":
            spec = self.analyses[user]
            return AnalysisResult(**{"intent_reason": "테스트", "is_followup": False, **spec})
        if self.fail_plan:
            raise RuntimeError("plan llm down")
        tools = self.plan_tools if self.plan_tools is not None else ["search_games", "get_game_details", "get_deal_info"]
        return schema(steps=[{"tool": t, "reason": f"{t} 필요"} for t in tools])

    def text(self, system: str, user: str) -> str:
        if "로깅 Agent" in system:
            self.calls.append("diagnosis")
            if self.fail_diagnosis:
                raise RuntimeError("diagnosis llm down")
            return self.diagnosis_value
        self.calls.append("text")
        return self.text_value(user) if callable(self.text_value) else self.text_value


R1 = "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로."
R1_SPEC = dict(intent="plan_create", party_size=3, party_basis="total", party_text="나 포함 3명이서",
               budget_krw=100000, budget_basis="total", budget_text="총예산 10만 원", game_mode="coop", mode_text="협동 위주로",
               play_date="2026-11-19", date_text="오늘", start_time="20:00", duration_minutes=120, time_text="저녁 8시부터 2시간",
               platform="pc", platform_text="PC로")
