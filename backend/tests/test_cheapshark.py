"""get_deal_info (CheapShark, F3004) 단위 테스트."""
from __future__ import annotations

from app.tools import ErrorCode
from app.tools.cheapshark import GetDealInfoTool

from conftest import FakeResponse

STORES = FakeResponse(200, [{"storeID": "1", "storeName": "Steam"}, {"storeID": "27", "storeName": "Gamesplanet"}])
GAME = {"info": {"title": "Deep Rock Galactic", "steamAppID": "548430"},
        "cheapestPriceEver": {"price": "8.10", "date": 1790879618},
        "deals": [{"storeID": "1", "dealID": "steam%3D", "price": "29.99", "retailPrice": "29.99", "savings": "0"},
                  {"storeID": "27", "dealID": "abc%3D", "price": "28.49", "retailPrice": "29.99", "savings": "5.001667"}]}


def lookup(appid):
    return lambda params, data: str(params.get("steamAppID")) == str(appid)


def batch(params, data):
    return "ids" in params


def run(ids):
    return GetDealInfoTool().run({"steam_appids": ids})


def test_maps_deal_fields_and_no_deal(http):
    http.add("GET", "/games", FakeResponse(200, [{"gameID": "178632"}]), when=lookup(548430))
    http.add("GET", "/games", FakeResponse(200, []), when=lookup(999999999))
    http.add("GET", "/games", FakeResponse(200, {"178632": GAME}), when=batch)
    http.add("GET", "/stores", STORES)
    r = run([548430, 999999999])
    assert r.ok is True
    ok, none = r.data["items"]
    assert ok["status"] == "OK" and ok["title"] == "Deep Rock Galactic"
    assert (ok["cheapest_now_usd"], ok["cheapest_store"], ok["savings_pct"]) == (28.49, "Gamesplanet", 5)
    assert ok["deal_url"] == "https://www.cheapshark.com/redirect?dealID=abc%3D"
    assert (ok["cheapest_ever_usd"], ok["cheapest_ever_date"]) == (8.10, "2026-10-02")
    assert none == {"steam_appid": 999999999, "status": "NO_DEAL", "status_reason": "CheapShark에 등록되지 않은 게임"}
    assert all(c["headers"]["User-Agent"] == "GamePlayPlanner/test" for c in http.calls)
    assert any("USD" in n for n in r.meta.notes)


def test_all_no_deal_is_success_with_item_status(http):
    http.add("GET", "/games", FakeResponse(200, []))
    r = run([1, 2])
    assert r.ok is True and [i["status"] for i in r.data["items"]] == ["NO_DEAL", "NO_DEAL"]
    assert http.count("/games", batch) == 0


def test_generic_user_agent_rejected(http):
    http.add("GET", "/games", FakeResponse(400, {"error": "Missing or generic User-Agent header detected."}))
    r = run([548430])
    assert r.ok is False and r.error.code is ErrorCode.UPSTREAM_ERROR


def test_batch_failure_marks_items(http):
    http.add("GET", "/games", FakeResponse(200, [{"gameID": "1"}]), when=lookup(10))
    http.add("GET", "/games", FakeResponse(200, []), when=lookup(11))
    http.add("GET", "/games", FakeResponse(500, None), when=batch)
    r = run([10, 11])
    assert r.ok is True
    assert [i["status"] for i in r.data["items"]] == ["UPSTREAM_ERROR", "NO_DEAL"]


def test_rate_limited_long_ban(http):
    http.add("GET", "/games", FakeResponse(429, None, {"Retry-After": "120"}))
    r = run([10])
    assert r.error.code is ErrorCode.RATE_LIMITED and r.error.details["retry_after_sec"] == 120.0


def test_store_names_fallback(http):
    http.add("GET", "/games", FakeResponse(200, [{"gameID": "178632"}]), when=lookup(548430))
    http.add("GET", "/games", FakeResponse(200, {"178632": GAME}), when=batch)
    http.add("GET", "/stores", FakeResponse(503, None))
    r = run([548430])
    assert r.ok is True and r.data["items"][0]["cheapest_store"] == "store 27"
