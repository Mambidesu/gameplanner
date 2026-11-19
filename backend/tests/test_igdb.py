"""search_games (IGDB, F3002) 단위 테스트."""
from __future__ import annotations

import requests

from app.tools import ErrorCode
from app.tools.igdb import SearchGamesTool

from conftest import INVALID_JSON, FakeResponse, token_ok


def game(gid, name, modes, steam=None, **kw):
    ext = [{"external_game_source": 1, "uid": str(s)} for s in (steam or [])]
    ext.append({"external_game_source": 5, "uid": "gog-1"})       # Steam이 아닌 외부 항목은 무시
    return {"id": gid, "name": name, "multiplayer_modes": modes, "external_games": ext,
            "genres": [{"name": "Shooter"}], "game_modes": [{"name": "Co-operative"}],
            "total_rating": 85.04, "total_rating_count": 100, **kw}


SAMPLE = [
    game(1, "Console Only", [{"platform": 9, "onlinecoopmax": 16}], steam=[271590]),              # GTA V 유형
    game(2, "PC Game", [{"platform": 6, "onlinecoopmax": 4, "onlinemax": 8}], steam=[548430, 999]),
    game(3, "Unspecified", [{"platform": None, "onlinecoopmax": 3}], steam=[1245620]),            # Elden Ring 유형
    game(4, "No Steam", [{"platform": 6, "onlinecoopmax": 3}]),                                    # Dark Souls 유형
    game(5, "Zero PC", [{"platform": 6, "onlinecoopmax": 0}, {"platform": None, "onlinecoopmax": 4}], steam=[5]),
]


def run(args):
    return SearchGamesTool().run(args)


def test_missing_key_fails_without_calling_api(http, monkeypatch):
    monkeypatch.delenv("IGDB_CLIENT_SECRET")
    r = run({"min_players": 3})
    assert r.ok is False and r.error.code is ErrorCode.MISSING_API_KEY and r.error.retryable is False
    assert r.error.details == {"missing": ["IGDB_CLIENT_SECRET"]}
    assert "test-client-id" not in r.error.message
    assert http.calls == []


def test_pc_rule_and_item_statuses(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, SAMPLE))
    r = run({"min_players": 3})
    assert r.ok is True
    items = {i["name"]: i for i in r.data["items"]}
    assert items["Console Only"]["status"] == "NO_PLAYER_INFO" and items["Console Only"]["max_players"] is None
    assert items["PC Game"]["status"] == "OK" and items["PC Game"]["max_players"] == 4
    assert items["PC Game"]["player_platform"] == "pc" and items["PC Game"]["steam_appid"] == 548430
    assert items["PC Game"]["alt_steam_appids"] == [999]
    assert items["Unspecified"]["player_platform"] == "unspecified" and items["Unspecified"]["max_players"] == 3
    assert items["No Steam"]["status"] == "NO_STEAM_ID" and items["No Steam"]["steam_appid"] is None
    assert items["Zero PC"]["max_players"] == 4 and items["Zero PC"]["player_platform"] == "unspecified"
    assert r.meta.estimated is True and any("Unspecified" in n for n in r.meta.notes)
    assert r.data["next_offset"] == 5


def test_defaults_are_recorded_and_query_is_built(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, SAMPLE[1:2]))
    r = run({"min_players": 4, "genres": ["슈팅", "생존"], "exclude_ids": [7, 8], "offset": 10})
    assert r.meta.defaults_applied == ["game_mode=coop", "platform=pc"]
    assert r.meta.actual["game_mode"] == "coop" and r.meta.actual["player_basis"] == "onlinecoopmax"
    q = http.calls[-1]["data"].decode()
    for part in ["platforms = (6)", "game_modes = (3)", "game_type = (0,8,9,10)", "multiplayer_modes.onlinecoopmax >= 4",
                 "(genres = (5) | themes = (21))", "id != (7,8)", "sort total_rating_count desc", "limit 10", "offset 10"]:
        assert part in q
    assert http.calls[-1]["headers"]["Client-ID"] == "test-client-id"
    assert "client_secret" not in str(http.calls[0]["params"])     # 비밀 값은 URL 쿼리가 아닌 본문으로


def test_multiplayer_uses_onlinemax(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, SAMPLE[1:2]))
    r = run({"min_players": 6, "game_mode": "multiplayer"})
    assert r.meta.defaults_applied == ["platform=pc"]
    assert r.data["items"][0]["max_players"] == 8 and r.data["items"][0]["player_basis"] == "onlinemax"
    q = http.calls[-1]["data"].decode()
    assert "game_modes = (2)" in q and "multiplayer_modes.onlinemax >= 6" in q


def test_empty_result_is_no_result(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, []))
    r = run({"min_players": 12, "offset": 10})
    assert r.ok is False and r.error.code is ErrorCode.NO_RESULT and r.error.retryable is True


def test_token_refresh_once_on_401(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(401, {}), FakeResponse(200, SAMPLE[1:2]))
    r = run({"min_players": 3})
    assert r.ok is True
    assert http.count("id.twitch.tv") == 2


def test_auth_failed_after_refresh(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(401, {}))
    r = run({"min_players": 3})
    assert r.error.code is ErrorCode.AUTH_FAILED and r.error.retryable is False


def test_invalid_credentials_on_token(http):
    http.add("POST", "id.twitch.tv", FakeResponse(400, {"message": "invalid client"}))
    assert run({"min_players": 3}).error.code is ErrorCode.AUTH_FAILED
    http.routes.clear()
    http.add("POST", "id.twitch.tv", FakeResponse(403, {"message": "invalid client secret"}))
    assert run({"min_players": 3}).error.code is ErrorCode.AUTH_FAILED


def test_timeout_retries_once(http):
    token_ok(http).add("POST", "api.igdb.com", requests.Timeout(), FakeResponse(200, SAMPLE[1:2]))
    assert run({"min_players": 3}).ok is True
    http.routes.clear()
    token_ok(http).add("POST", "api.igdb.com", requests.Timeout())
    r = run({"min_players": 3})
    assert r.error.code is ErrorCode.TIMEOUT and r.error.retryable is True


def test_rate_limit_respects_retry_after(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(429, {}, {"Retry-After": "30"}))
    r = run({"min_players": 3})
    assert r.error.code is ErrorCode.RATE_LIMITED and r.error.details == {"retry_after_sec": 30.0}
    assert http.count("api.igdb.com") == 1          # 오래 기다려야 하면 재시도하지 않음
    http.routes.clear()
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(429, {}, {"Retry-After": "1"}), FakeResponse(200, SAMPLE[1:2]))
    assert run({"min_players": 3}).ok is True


def test_server_error_and_bad_json(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(503, {}))
    assert run({"min_players": 3}).error.code is ErrorCode.UPSTREAM_ERROR
    http.routes.clear()
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, INVALID_JSON))
    assert run({"min_players": 3}).error.code is ErrorCode.UPSTREAM_ERROR


def test_connection_error(http):
    token_ok(http).add("POST", "api.igdb.com", requests.ConnectionError("https://api.igdb.com/?secret=x"))
    r = run({"min_players": 3})
    assert r.error.code is ErrorCode.UPSTREAM_ERROR and "secret" not in r.error.message


# ---------------------------------------------------------------- 이름 검색 (사실 조회)
def test_name_search_exact_match(http):
    raw = [game(10, "Deep Rock Galactic", [{"platform": 6, "onlinecoopmax": 4, "onlinemax": 4}], steam=[548430],
                first_release_date=1589328000),
           game(11, "Deep Rock Galactic: Survivor", [], steam=[2321470])]
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, raw))
    r = run({"name": 'Deep Rock "Galactic"'})
    assert r.ok is True and len(r.data["items"]) == 1
    item = r.data["items"][0]
    assert item["name"] == "Deep Rock Galactic" and item["max_coop_players"] == 4 and item["release_year"] == 2020
    q = http.calls[-1]["data"].decode()
    assert 'search "Deep Rock Galactic";' in q and "where game_type = 0" in q


def test_name_search_single_close_match_is_estimated(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, [game(10, "Deep Rock Galactic", [], steam=[1])]))
    r = run({"name": "Deep Rok Galactic"})
    assert r.ok is True and r.meta.estimated is True and r.data["items"][0]["status"] == "NO_PLAYER_INFO"


def test_name_search_ambiguous(http):
    raw = [game(1, "Deep Rock Galactic: Survivor", [], first_release_date=1700000000),
           game(2, "Deep Rock Galactic: Rogue Core", [], first_release_date=1780000000)]
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, raw))
    r = run({"name": "Deep Rock"})
    assert r.error.code is ErrorCode.AMBIGUOUS and r.error.retryable is False
    assert r.error.details["candidates"][0].startswith("Deep Rock Galactic: Survivor (")


def test_name_search_not_found(http):
    token_ok(http).add("POST", "api.igdb.com", FakeResponse(200, []))
    assert run({"name": "No Such Game"}).error.code is ErrorCode.NO_RESULT
