"""Tool 확인 (F3001~F3004): 실제 API로 Tool 정의서와 일치하는지 점검한다.

실행: .venv/Scripts/python -X utf8 scripts/check_tools.py
결과: 콘솔 표 + docs/검증자료/tool_check/result.json
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402  (.env 로딩)
from app.tools import build_default_registry  # noqa: E402

KST = timezone(timedelta(hours=9))
OUT = ROOT / "docs" / "검증자료" / "tool_check"
EXPECTED = {   # Tool 정의서 5절
    "search_games": {"category": "external_api", "source": "IGDB", "requirement": "F3002",
                     "fields": {"min_players", "name", "game_mode", "platform", "genres", "exclude_ids", "limit", "offset"}},
    "get_game_details": {"category": "external_api", "source": "Steam Store", "requirement": "F3003",
                         "fields": {"steam_appids"}},
    "get_deal_info": {"category": "external_api", "source": "CheapShark", "requirement": "F3004",
                      "fields": {"steam_appids"}},
}
checks: list[dict] = []
samples: dict[str, dict] = {}


def check(no: str, item: str, passed: bool, evidence: str):
    checks.append({"no": no, "item": item, "passed": bool(passed), "evidence": evidence})
    print(f"[{'PASS' if passed else 'FAIL'}] {no} {item}\n        {evidence}")


@contextmanager
def env(**values):
    old = {k: os.environ.get(k) for k in values}
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def call(reg, name, args, key=None):
    try:
        r = reg.run(name, args)
    except Exception as e:  # noqa: BLE001 - 예외가 밖으로 나오면 실패로 기록
        return None, f"예외 발생: {type(e).__name__}"
    if key:
        samples[key] = r.model_dump(mode="json")
    return r, None


def main():
    reg = build_default_registry()

    # 1. 등록 목록과 Tool 정의서 일치
    specs = {s["name"]: s for s in reg.specs()}
    ok = set(specs) == set(EXPECTED)
    lines = []
    for name, exp in EXPECTED.items():
        s = specs.get(name, {})
        fields = set((s.get("input_schema") or {}).get("properties", {}))
        same = s and s["category"] == exp["category"] and s["source"] == exp["source"] \
            and s["requirement"] == exp["requirement"] and fields == exp["fields"]
        ok = ok and bool(same)
        lines.append(f"{name}({s.get('source')}, {s.get('requirement')}) 입력={sorted(fields)}")
    samples["specs"] = reg.specs()
    check("4.1-1", "등록한 Tool의 이름·설명·입력 스키마가 Tool 정의서와 일치", ok, " / ".join(lines))

    # 2. 정상 호출과 실패 호출 (예외가 밖으로 나오지 않고 실패 응답 형식으로)
    r, exc = call(reg, "search_games", {"min_players": 3}, "search_games_ok")
    check("4.1-2a", "search_games 정상 호출", r is not None and r.ok,
          exc or f"ok={r.ok}, 항목 {len(r.data['items'])}개, {r.meta.elapsed_ms}ms")
    search = r
    r, exc = call(reg, "search_games", {"min_players": 0}, "search_games_invalid")
    check("4.1-2b", "search_games 잘못된 입력 → INVALID_INPUT", r is not None and not r.ok and r.error.code.value == "INVALID_INPUT",
          exc or f"ok={r.ok}, code={r.error.code.value}, message={r.error.message}")
    with env(IGDB_CLIENT_ID=None, IGDB_CLIENT_SECRET=None):
        r, exc = call(reg, "search_games", {"min_players": 3}, "search_games_missing_key")
    check("4.1-2c", "search_games API 키 없음 → MISSING_API_KEY", r is not None and not r.ok and r.error.code.value == "MISSING_API_KEY",
          exc or f"code={r.error.code.value}, retryable={r.error.retryable}, message={r.error.message}")
    r, exc = call(reg, "get_game_details", {"steam_appids": [548430, 730]}, "get_game_details_ok")
    check("4.1-2d", "get_game_details 정상 호출 (유료·무료)", r is not None and r.ok and all(i["status"] == "OK" for i in r.data["items"]),
          exc or ", ".join(f"{i['name']} {i.get('final_krw')}원" for i in r.data["items"]))
    r, exc = call(reg, "get_game_details", {"steam_appids": []}, "get_game_details_invalid")
    check("4.1-2e", "get_game_details 잘못된 입력 → INVALID_INPUT", r is not None and not r.ok and r.error.code.value == "INVALID_INPUT",
          exc or f"code={r.error.code.value}, message={r.error.message}")
    r, exc = call(reg, "get_deal_info", {"steam_appids": [548430]}, "get_deal_info_ok")
    check("4.1-2f", "get_deal_info 정상 호출", r is not None and r.ok and r.data["items"][0]["status"] == "OK",
          exc or json.dumps({k: r.data["items"][0].get(k) for k in ("title", "cheapest_now_usd", "cheapest_store", "cheapest_ever_usd", "cheapest_ever_date")}, ensure_ascii=False))
    r, exc = call(reg, "get_deal_info", {"steam_appids": [0]}, "get_deal_info_invalid")
    check("4.1-2g", "get_deal_info 잘못된 입력 → INVALID_INPUT", r is not None and not r.ok and r.error.code.value == "INVALID_INPUT",
          exc or f"code={r.error.code.value}")
    with env(CHEAPSHARK_USER_AGENT="python-requests"):
        r, exc = call(reg, "get_deal_info", {"steam_appids": [548430]}, "get_deal_info_generic_ua")
    check("4.1-2h", "get_deal_info 외부 거절(일반 User-Agent) → UPSTREAM_ERROR", r is not None and not r.ok and r.error.code.value == "UPSTREAM_ERROR",
          exc or f"code={r.error.code.value}, message={r.error.message}")

    # 3. 기준을 주지 않았을 때 기본값
    check("4.1-3", "후보 Tool에 조회 기준을 주지 않으면 기본값 적용", search and search.meta.defaults_applied == ["game_mode=coop", "platform=pc"],
          f"defaults_applied={search.meta.defaults_applied}, actual.game_mode={search.meta.actual.get('game_mode')}")

    # 4. 요청한 기준과 실제 기준이 다르면 응답에 밝힘
    est = search if search.meta.estimated else None
    if est is None:
        est, _ = call(reg, "search_games", {"name": "Elden Ring"}, "search_games_estimated")
    check("4.1-4", "요청 기준(PC)과 다른 기준(플랫폼 미지정)으로 얻은 값은 추정으로 표시", est is not None and est.ok and est.meta.estimated,
          f"estimated={est.meta.estimated}, notes={est.meta.notes}")

    # 5. 후보 Tool의 식별자 → 상세정보 Tool
    ids = [i["steam_appid"] for i in search.data["items"] if i["status"] == "OK" and i["max_players"] >= 3][:6]
    r, exc = call(reg, "get_game_details", {"steam_appids": ids}, "chain_details")
    check("4.1-5", "search_games의 steam_appid를 get_game_details에 넘겨 조회가 이어짐", r is not None and r.ok and len(r.data["items"]) == len(ids),
          exc or f"입력 {ids} → " + ", ".join(f"{i.get('name')}:{i['status']}" for i in r.data["items"]))

    # 6. 판단 속성이 빈 항목은 값을 채우지 않음
    no_player = [i for i in search.data["items"] if i["status"] == "NO_PLAYER_INFO"]
    r, _ = call(reg, "get_game_details", {"steam_appids": [1]}, "details_no_price")
    no_price = r.data["items"][0] if r and r.ok else {}
    passed = all(i["max_players"] is None for i in no_player) and no_player and no_price.get("status") == "NO_PRICE" \
        and "final_krw" not in no_price
    check("4.1-6", "판단 속성이 비면 임의 값 없이 상태만 표시 (NO_PLAYER_INFO, NO_PRICE)", passed,
          f"NO_PLAYER_INFO {[(i['name'], i['max_players']) for i in no_player]}, NO_PRICE {no_price}")

    # 7. 보조 정보 Tool의 결과 없음 형식
    r, _ = call(reg, "get_deal_info", {"steam_appids": [999999999]}, "deal_no_result")
    check("4.1-7", "보조 정보 검색 결과가 없을 때 정의한 형식 (ok=true, 항목 NO_DEAL)", r is not None and r.ok and r.data["items"][0]["status"] == "NO_DEAL",
          f"{r.model_dump(mode='json')['data'] if r else None}")

    # 8. 등록한 명세를 Agent(LLM)가 인식하는 형식인지
    try:
        from langchain_openai import ChatOpenAI
        s = get_settings()
        llm = ChatOpenAI(model=s.llm_model, temperature=0, timeout=30)
        msg = llm.bind_tools(reg.langchain_tools()).invoke(
            "나 포함 3명이서 할 PC 협동 게임 후보를 찾아줘.")
        calls = [(c["name"], c["args"]) for c in msg.tool_calls]
        passed = bool(calls) and calls[0][0] == "search_games" and calls[0][1].get("min_players") == 3
        check("4.1-8", "레지스트리 명세(LangChain 형식)를 넘기면 LLM이 알맞은 Tool과 인자를 고름", passed, f"tool_calls={calls}")
    except Exception as e:  # noqa: BLE001
        check("4.1-8", "레지스트리 명세(LangChain 형식)를 넘기면 LLM이 알맞은 Tool과 인자를 고름", False, f"{type(e).__name__}")

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps({"checked_at": datetime.now(KST).isoformat(timespec="seconds"),
                                                 "checks": checks, "samples": samples}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(f"\n통과 {sum(c['passed'] for c in checks)}/{len(checks)}  → {(OUT / 'result.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
