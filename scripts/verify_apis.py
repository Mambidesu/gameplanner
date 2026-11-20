"""기획 검증(2.7): 외부 API 호출 확인 스크립트.

각 외부 API를 실제로 한 번씩 호출하고, Tool 출력 구조를 채울 수 있는지 확인한다.
키는 .env에서만 읽고 출력하지 않는다(NF3001, NF3002).

실행: python -X utf8 scripts/verify_apis.py
결과: 콘솔 요약 + docs/기획검증자료/api_samples/*.json (응답 샘플, 필요한 필드만 남김)
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "기획검증자료" / "api_samples"
KST = timezone(timedelta(hours=9))
TIMEOUT = 10

load_dotenv(ROOT / ".env", override=True)

# CheapShark는 일반 User-Agent를 400으로 거절한다(2026-11-19 확인).
UA = os.getenv("CHEAPSHARK_USER_AGENT") or "GamePlayPlanner/0.1 (student project; python-requests)"

results: list[dict] = []


def record(api: str, check: str, status: str, note: str, elapsed_ms: int | None = None, sample=None):
    results.append({"api": api, "check": check, "status": status, "note": note, "elapsed_ms": elapsed_ms})
    if sample is not None:
        SAMPLES.mkdir(parents=True, exist_ok=True)
        name = f"{api.lower().replace(' ', '_')}__{check}.json"
        (SAMPLES / name).write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")


def call(method: str, url: str, **kw):
    t = time.perf_counter()
    r = requests.request(method, url, timeout=TIMEOUT, **kw)
    ms = round((time.perf_counter() - t) * 1000)
    try:
        body = r.json()
    except ValueError:
        body = r.text[:300]
    return r.status_code, ms, body


# ---------------------------------------------------------------- Steam Store (F3003)
def check_steam_store():
    api, url = "Steam Store", "https://store.steampowered.com/api/appdetails"
    keep = ["name", "steam_appid", "is_free", "required_age", "price_overview", "genres", "categories", "platforms"]

    # 1) 유료 게임 상세 (단건, 필터 없음)
    code, ms, body = call("GET", url, params={"appids": 548430, "cc": "kr", "l": "korean"})
    d = body.get("548430", {}).get("data", {}) if isinstance(body, dict) else {}
    po = d.get("price_overview")
    online_coop = any(c.get("id") == 38 for c in d.get("categories", []))  # 38 = 온라인 협동
    ok = code == 200 and po and po.get("currency") == "KRW"
    record(api, "paid_detail", "OK" if ok else "FAIL",
           f"price_krw={po['final'] // 100 if po else None}, is_free={d.get('is_free')}, "
           f"online_coop_category={online_coop}",
           ms, {k: d.get(k) for k in keep})

    # 2) 무료 게임: is_free=true, price_overview 없음
    code, ms, body = call("GET", url, params={"appids": 730, "cc": "kr", "l": "korean"})
    d = body.get("730", {}).get("data", {}) if isinstance(body, dict) else {}
    ok = code == 200 and d.get("is_free") is True and d.get("price_overview") is None
    record(api, "free_detail", "OK" if ok else "FAIL",
           f"is_free={d.get('is_free')}, price_overview={d.get('price_overview')}", ms, {k: d.get(k) for k in keep})

    # 3) 없는 AppID: success=false -> NO_PRICE 근거
    code, ms, body = call("GET", url, params={"appids": 1, "cc": "kr"})
    ok = code == 200 and body == {"1": {"success": False}}
    record(api, "not_found", "OK" if ok else "FAIL", f"http={code}, body={body}", ms, body)

    # 4) 여러 AppID 묶음 조회: 필터 없이는 400, price_overview 필터만 가능
    code, ms, _ = call("GET", url, params={"appids": "548430,730", "cc": "kr"})
    record(api, "batch_no_filter", "OK" if code == 400 else "FAIL",
           f"http={code} (필터 없는 묶음 조회 불가)", ms)
    code, ms, body = call("GET", url, params={"appids": "548430,730,1", "cc": "kr", "filters": "price_overview"})
    free_empty = isinstance(body, dict) and body.get("730", {}).get("data") == []
    record(api, "batch_price_filter", "OK" if code == 200 else "FAIL",
           f"http={code}, 무료 게임 data=[] 여부={free_empty} (is_free가 빠져 무료와 미판매 구분 어려움)", ms, body)


# ---------------------------------------------------------------- CheapShark (F3004)
def check_cheapshark():
    api, base = "CheapShark", "https://www.cheapshark.com/api/1.0"
    h = {"User-Agent": UA}

    code, ms, body = call("GET", f"{base}/games", params={"steamAppID": 548430},
                          headers={"User-Agent": "python-requests"})
    record(api, "generic_user_agent", "OK" if code == 400 else "FAIL",
           f"http={code} (일반 User-Agent 거절), error={body}", ms)

    code, ms, body = call("GET", f"{base}/games", params={"steamAppID": 548430}, headers=h)
    ok = code == 200 and isinstance(body, list) and len(body) > 0
    record(api, "lookup_by_steam_appid", "OK" if ok else "FAIL",
           f"http={code}, gameID={body[0]['gameID'] if ok else None}", ms, body)
    if ok:
        gid = body[0]["gameID"]
        code, ms, d = call("GET", f"{base}/games", params={"ids": gid}, headers=h)
        g = d.get(gid, {}) if isinstance(d, dict) else {}
        record(api, "game_detail_batch_ids", "OK" if code == 200 and g.get("cheapestPriceEver") else "FAIL",
               f"cheapestPriceEver={g.get('cheapestPriceEver')}, deals={len(g.get('deals', []))}", ms, g)

    code, ms, body = call("GET", f"{base}/games", params={"steamAppID": 999999999}, headers=h)
    record(api, "lookup_none", "OK" if code == 200 and body == [] else "FAIL",
           f"http={code}, body={body} -> NO_DEAL 근거", ms, body)

    code, ms, body = call("GET", f"{base}/stores", headers=h)
    n = len(body) if isinstance(body, list) else 0
    record(api, "stores", "OK" if code == 200 and n else "FAIL", f"stores={n} (storeID -> 이름 변환용)", ms,
           body[:5] if n else body)


# ---------------------------------------------------------------- IGDB (F3002)
def check_igdb():
    api = "IGDB"
    cid, secret = os.getenv("IGDB_CLIENT_ID"), os.getenv("IGDB_CLIENT_SECRET")
    if not cid or not secret:
        record(api, "auth", "MISSING_API_KEY", ".env에 IGDB_CLIENT_ID / IGDB_CLIENT_SECRET 없음")
        return
    code, ms, tok = call("POST", "https://id.twitch.tv/oauth2/token",
                         params={"client_id": cid, "client_secret": secret, "grant_type": "client_credentials"})
    if code != 200:
        record(api, "auth", "AUTH_FAILED", f"http={code}", ms)
        return
    record(api, "auth", "OK", f"token expires_in={tok.get('expires_in')}", ms)
    h = {"Client-ID": cid, "Authorization": f"Bearer {tok['access_token']}"}
    url = "https://api.igdb.com/v4/games"
    fields = "fields name,total_rating_count,game_modes.name,genres.name,multiplayer_modes.*,external_games.*;"

    # 1) 조건 검색: PC + 협동 + 온라인 협동 최대 인원 >= 3
    q = (f"{fields} where platforms = (6) & game_modes = (3) & multiplayer_modes.onlinecoopmax >= 3;"
         " sort total_rating_count desc; limit 10;")
    code, ms, body = call("POST", url, headers=h, data=q)
    record(api, "search_coop_min3", "OK" if code == 200 and body else "FAIL",
           f"http={code}, count={len(body) if isinstance(body, list) else body}", ms, body)

    # 2) 데이터 밀도: 인원 필터 없이 PC 협동 인기작 50개 중 PC 기준 onlinecoopmax가 빈 비율
    q = f"{fields} where platforms = (6) & game_modes = (3); sort total_rating_count desc; limit 50;"
    code, ms, body = call("POST", url, headers=h, data=q)
    if code == 200 and isinstance(body, list):
        def pc_max(g):
            vals = [m.get("onlinecoopmax") for m in g.get("multiplayer_modes", []) if m.get("platform") == 6]
            return max([v for v in vals if v], default=None)

        def has_steam(g):
            return any(e.get("external_game_source") == 1 or e.get("category") == 1
                       for e in g.get("external_games", []))

        missing = sum(1 for g in body if pc_max(g) is None)
        no_steam = sum(1 for g in body if not has_steam(g))
        record(api, "player_info_density", "OK",
               f"PC onlinecoopmax 없음 {missing}/{len(body)}, Steam 연결 없음 {no_steam}/{len(body)}", ms, body[:3])
    else:
        record(api, "player_info_density", "FAIL", f"http={code}, body={body}", ms)

    # 3) 이름 검색 (사실 조회 R8, AMBIGUOUS 판단 근거)
    #    필터 없이 찾으면 DLC·시즌이 섞인다. game_type = 0(본편)으로 거른다.
    q = f'search "Deep Rock Galactic"; {fields} limit 5;'
    code, ms, body = call("POST", url, headers=h, data=q)
    names = [g.get("name") for g in body] if isinstance(body, list) else body
    record(api, "search_by_name", "OK" if code == 200 and body else "FAIL", f"names={names}", ms, body)
    q = f'search "Deep Rock Galactic"; {fields[:-1]},game_type; where game_type = 0; limit 5;'
    code, ms, body = call("POST", url, headers=h, data=q)
    names = [g.get("name") for g in body] if isinstance(body, list) else body
    exact = [n for n in (names if isinstance(names, list) else []) if n.lower() == "deep rock galactic"]
    record(api, "search_by_name_main_game", "OK" if code == 200 and len(exact) == 1 else "FAIL",
           f"exact_match={len(exact)}, names={names}", ms, body)


# ---------------------------------------------------------------- Steam Web API (확장 범위)
def check_steam_web_api():
    api = "Steam Web API"
    key, sid = os.getenv("STEAM_WEB_API_KEY"), os.getenv("STEAM_TEST_STEAM_ID")
    if not key:
        record(api, "owned_games", "MISSING_API_KEY", ".env에 STEAM_WEB_API_KEY 없음 (확장 범위, 필수 아님)")
        return
    if not sid:
        record(api, "owned_games", "SKIPPED", ".env에 STEAM_TEST_STEAM_ID 없음")
        return
    code, ms, body = call("GET", "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
                          params={"key": key, "steamid": sid, "include_played_free_games": 1, "format": "json"})
    resp = body.get("response", {}) if isinstance(body, dict) else {}
    if code == 200 and resp == {}:
        status, note = "PRIVATE_PROFILE", "response가 빈 객체 (비공개 프로필로 판단)"
    elif code == 200:
        status, note = "OK", f"game_count={resp.get('game_count')}"
    else:
        status, note = ("AUTH_FAILED" if code in (401, 403) else "FAIL"), f"http={code}"
    sample = {"game_count": resp.get("game_count"), "games": resp.get("games", [])[:3]} if resp else body
    record(api, "owned_games", status, note, ms, sample)


def main():
    for fn in (check_steam_store, check_cheapshark, check_igdb, check_steam_web_api):
        try:
            fn()
        except requests.RequestException as e:
            record(fn.__name__, "exception", "FAIL", type(e).__name__)
    checked_at = datetime.now(KST).isoformat(timespec="seconds")
    SAMPLES.mkdir(parents=True, exist_ok=True)
    (SAMPLES / "summary.json").write_text(
        json.dumps({"checked_at": checked_at, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"checked_at: {checked_at}")
    for r in results:
        ms = f"{r['elapsed_ms']}ms" if r["elapsed_ms"] is not None else "-"
        print(f"[{r['status']:<16}] {r['api']:<14} {r['check']:<24} {ms:>7}  {r['note']}")


if __name__ == "__main__":
    main()
