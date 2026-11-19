"""get_game_details (Steam Store, F3003) 단위 테스트."""
from __future__ import annotations

import requests

from app.tools import ErrorCode
from app.tools.steam_store import GetGameDetailsTool

from conftest import FakeResponse


def detail(appid, **data):
    return FakeResponse(200, {str(appid): {"success": True, "data": {"name": f"Game {appid}", **data}}})


def for_app(appid):
    return lambda params, data: str(params.get("appids")) == str(appid)


PAID = dict(is_free=False, required_age="18", genres=[{"id": "1", "description": "액션"}],
            categories=[{"id": 1}, {"id": 38}], header_image="https://img/header.jpg",
            price_overview={"currency": "KRW", "initial": 3200000, "final": 1056000, "discount_percent": 67})


def run(ids):
    return GetGameDetailsTool().run({"steam_appids": ids})


def test_paid_free_missing_and_unsold(http):
    http.add("GET", "appdetails", detail(548430, **PAID), when=for_app(548430))
    http.add("GET", "appdetails", detail(730, is_free=True, genres=[], categories=[]), when=for_app(730))
    http.add("GET", "appdetails", FakeResponse(200, {"1": {"success": False}}), when=for_app(1))
    http.add("GET", "appdetails", detail(2337510, is_free=False, release_date={"coming_soon": True}), when=for_app(2337510))
    http.add("GET", "appdetails", detail(5, is_free=False, price_overview={"currency": "USD", "final": 999}), when=for_app(5))
    r = run([548430, 730, 1, 2337510, 5])
    assert r.ok is True
    items = {i["steam_appid"]: i for i in r.data["items"]}
    paid = items[548430]
    assert (paid["final_krw"], paid["initial_krw"], paid["discount_pct"]) == (10560, 32000, 67)
    assert paid["genres"] == ["액션"] and paid["required_age"] == 18 and paid["has_online_coop"] is True
    assert paid["store_url"] == "https://store.steampowered.com/app/548430" and paid["status"] == "OK"
    assert items[730]["is_free"] is True and items[730]["final_krw"] == 0 and items[730]["status"] == "OK"
    assert items[1]["status"] == "NO_PRICE" and "final_krw" not in items[1]           # 값을 채우지 않음
    assert items[2337510]["status"] == "NO_PRICE" and items[2337510]["status_reason"] == "출시 예정"
    assert items[5]["status"] == "NO_PRICE"                                            # 원화가 아니면 판단하지 않음
    assert [i["steam_appid"] for i in r.data["items"]] == [548430, 730, 1, 2337510, 5]  # 입력 순서 유지
    assert r.data["checked_at"].endswith("+09:00")


def test_request_params_and_dedupe(http):
    http.add("GET", "appdetails", detail(10, is_free=True))
    r = run([10, 10, 10])
    assert r.ok is True and len(r.data["items"]) == 1
    assert http.calls[0]["params"] == {"appids": 10, "cc": "kr", "l": "korean"}
    assert len(http.calls) == 1


def test_one_item_timeout_keeps_others(http):
    http.add("GET", "appdetails", requests.Timeout(), when=for_app(20))
    http.add("GET", "appdetails", detail(21, **PAID), when=for_app(21))
    r = run([20, 21])
    assert r.ok is True
    assert r.data["items"][0]["status"] == "TIMEOUT" and r.data["items"][1]["status"] == "OK"
    assert any("1개 게임" in n for n in r.meta.notes)


def test_all_items_failed_is_tool_failure(http):
    http.add("GET", "appdetails", requests.Timeout())
    r = run([20, 21])
    assert r.ok is False and r.error.code is ErrorCode.TIMEOUT
    http.routes.clear()
    http.add("GET", "appdetails", FakeResponse(502, None))
    assert run([20]).error.code is ErrorCode.UPSTREAM_ERROR


def test_unexpected_body_is_item_error(http):
    http.add("GET", "appdetails", FakeResponse(200, None), when=for_app(30))
    http.add("GET", "appdetails", detail(31, is_free=True), when=for_app(31))
    r = run([30, 31])
    assert r.ok is True and r.data["items"][0]["status"] == "UPSTREAM_ERROR"
