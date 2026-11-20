"""설계 시험 (프로토타입).

설계한 실행 단계와 Tool 호출 순서대로 대표 요청을 따라가 본다.
  A. 의도 분석: LLM 구조화 출력 + 규칙 검증 (Agent설계 4절)으로 R1~R8 조건 추출
  B. 계획 수립: Tool 명세를 bind_tools로 넘겼을 때 LLM이 고르는 Tool과 순서 (Agent설계 5절)
  C. Tool 체인: R1·R2·R3를 실제 API로 실행하며 판단(7절)과 재계획(8절)을 적용
     - 각 Tool 입력이 분석 결과나 앞 Tool 출력으로 채워지는지 확인
     - 재계획 시 이미 조회한 가격을 다시 부르지 않는지 호출 수로 확인

정식 Tool 구현(backend/app/tools)이 아니라 설계를 검증하기 위한 최소 구현이다.
실행: .venv/Scripts/python -X utf8 scripts/design_walkthrough.py
결과: 콘솔 + docs/기획검증자료/design_test/result.json
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)
KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
MODEL = os.getenv("LLM_MODEL", "gpt-4.1-mini")
UA = os.getenv("CHEAPSHARK_USER_AGENT") or "GamePlayPlanner/0.1 (student project)"
OUT = ROOT / "docs" / "기획검증자료" / "design_test"

REQUESTS = {
    "R1": "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로.",
    "R2": "4명이서 내일 밤 9시에 협동 게임 할 건데 총 2만 원 안으로.",
    "R3": "12명이서 PC 협동 MOBA 게임만, 총 1만 원.",
    "R3a": "12명이서 PC 협동만, 총 1만 원.",
    "R5": "안녕! 이거 어떻게 쓰는 거야?",
    "R6": "친구들이랑 싸게 게임하고 싶어.",
    "R7": "같은 조건에서 예산만 6만 원으로.",
    "R8": "Deep Rock Galactic 몇 명까지 같이 할 수 있어?",
    "X1": "친구 3명이서 할 만한 생존 게임 있어? 1인 1만 원 정도로.",
    "X2": "Deep Rock Galactic 지금 얼마야?",
    "X3": "플스로 4명이서 할 게임 추천해줘.",
}

GENRE_KEYS = Literal["슈팅", "RPG", "전략", "어드벤처", "시뮬레이션", "퍼즐", "플랫포머", "카드·보드", "MOBA", "파티",
                     "레이싱", "스포츠", "격투", "인디", "액션", "생존", "공포", "샌드박스", "오픈월드"]
GENRE_MAP = {"슈팅": ("genres", [5]), "RPG": ("genres", [12]), "전략": ("genres", [11, 15, 16]), "어드벤처": ("genres", [31]),
             "시뮬레이션": ("genres", [13]), "퍼즐": ("genres", [9]), "플랫포머": ("genres", [8]), "카드·보드": ("genres", [35]),
             "MOBA": ("genres", [36]), "파티": ("themes", [40]), "레이싱": ("genres", [10]), "스포츠": ("genres", [14]),
             "격투": ("genres", [4]), "인디": ("genres", [32]), "액션": ("themes", [1]), "생존": ("themes", [21]),
             "공포": ("themes", [19]), "샌드박스": ("themes", [33]), "오픈월드": ("themes", [38])}


# =============================================================== A. 의도 분석
class AnalysisResult(BaseModel):
    intent: Literal["plan_create", "fact_query", "plan_confirm", "calendar_register", "chitchat"]
    intent_reason: str = Field(description="이 의도로 분류한 이유 한 문장")
    is_followup: bool = Field(description="직전 조건을 이어받아 일부만 바꾸는 요청이면 true")
    play_date: str | None = Field(None, description="YYYY-MM-DD")
    date_text: str | None = Field(None, description="날짜 근거 문구(원문 그대로)")
    start_time: str | None = Field(None, description="HH:MM 24시간제")
    end_time: str | None = Field(None, description="HH:MM, 종료 시각을 직접 말했을 때만")
    duration_minutes: int | None = None
    time_text: str | None = Field(None, description="시각·시간 근거 문구(원문 그대로)")
    party_size: int | None = Field(None, description="요청에 나온 인원 숫자 그대로")
    party_basis: Literal["total", "friends_only", "ambiguous"] | None = Field(
        None, description="total: 본인 포함 인원, friends_only: 본인을 뺀 친구 수, ambiguous: 판단 불가")
    party_text: str | None = None
    budget_krw: int | None = None
    budget_basis: Literal["total", "per_person"] | None = None
    budget_text: str | None = None
    game_mode: Literal["coop", "multiplayer"] | None = None
    mode_strict: bool | None = Field(None, description="'협동만'처럼 다른 게임 유형을 원하지 않으면 true")
    mode_strict_text: str | None = Field(None, description="mode_strict=true의 근거 문구(원문 그대로, '만' 같은 한정 표현 포함)")
    mode_text: str | None = None
    genres: list[GENRE_KEYS] = Field(default_factory=list)
    genre_strict: bool | None = Field(None, description="'퍼즐 게임만'처럼 다른 장르를 원하지 않으면 true")
    genre_strict_text: str | None = Field(None, description="genre_strict=true의 근거 문구(원문 그대로)")
    genre_text: str | None = None
    platform: Literal["pc", "console", "mobile"] | None = None
    platform_text: str | None = None
    game_name: str | None = Field(None, description="게임 공식 영어 제목")
    game_name_text: str | None = None
    selection_rank: int | None = None
    selection_text: str | None = None


ANALYZE_SYSTEM = """너는 PC 게임 플레이 플래너의 '의도 분석' 단계다.
오늘은 {today}({weekday}요일), 현재 시각은 {now}(한국 시간)이다.
사용자 요청에서 의도와 조건을 추출하라.
- 요청에 명시된 조건만 채운다. 말하지 않은 조건은 null로 둔다. 추측하지 않는다.
- 값을 채운 조건은 근거 문구(*_text)를 요청 원문에서 그대로 복사한다.
- 인원: "나 포함 N명", "N명이서"는 total, "친구 N명이랑"은 friends_only, "친구 N명이서"처럼 본인 포함 여부가 불명확하면 ambiguous.
- 예산: "총 ○원"은 total, "1인 ○원", "인당 ○원"은 per_person. 금액은 원 단위 정수.
- 게임 유형: "협동"은 coop, "멀티", "대전"은 multiplayer. "협동만", "협동 게임만"처럼 '만'으로 한정했을 때만 mode_strict=true. "협동 위주", "협동 게임 할 건데"는 false.
- 장르: "퍼즐 게임만"처럼 '만'으로 한정했을 때만 genre_strict=true.
- 날짜는 오늘 기준으로 YYYY-MM-DD로 바꾸고, "저녁 8시"는 20:00, "밤 9시"는 21:00처럼 24시간제로 바꾼다.
- 게임 이름은 공식 영어 제목으로 적는다.
- 직전 조건: {memory}
  "같은 조건에서", "그대로", "○○만 바꿔서"처럼 직전 조건을 이어받으면 is_followup=true로 하고, 이번에 바뀐 조건만 채운다.
의도: plan_create(게임 추천·계획), fact_query(특정 게임 사실 질문), plan_confirm(추천 중 하나를 저장),
calendar_register(캘린더 등록), chitchat(인사·사용법·범위 밖)."""

PAIRS = [("play_date", "date_text"), ("start_time", "time_text"), ("end_time", "time_text"),
         ("duration_minutes", "time_text"), ("party_size", "party_text"), ("budget_krw", "budget_text"),
         ("game_mode", "mode_text"), ("genres", "genre_text"), ("platform", "platform_text"),
         ("game_name", "game_name_text"), ("selection_rank", "selection_text")]


def norm(s: str) -> str:
    return "".join(s.split()).lower()


def party_basis_rule(party_text: str | None, llm_basis: str | None) -> str:
    """기획 3.3 인원 해석 규칙을 근거 문구로 적용한다. 규칙으로 정할 수 없을 때만 LLM 판단을 쓴다."""
    t = norm(party_text or "")
    if "포함" in t:
        return "total"
    if re.search(r"친구\d+명(이랑|과|하고|와)", t):
        return "friends_only"
    if re.search(r"친구\d+명이서", t):
        return "ambiguous"
    if re.search(r"\d+명(이서|이|에서|끼리)", t):
        return "total"
    return llm_basis or "ambiguous"


LIMIT_MARK = re.compile(r"(?<![0-9])만(?!\s*원)|only|말고는|외에는", re.I)


def strict_rule(msg: str, flag: bool | None, text: str | None) -> bool:
    """LLM이 고정이라고 했고, 근거 문구가 원문에 있으며, 한정 표현('만', 'only')을 담고 있을 때만 고정한다."""
    return bool(flag and text and norm(text) in norm(msg) and LIMIT_MARK.search(text))


def apply_rules(msg: str, a: AnalysisResult, memory: dict | None) -> dict:
    """Agent설계 4.3~4.5: 근거 확인 → 규칙 변환 → 병합 → 되묻기 판단."""
    raw = a.model_dump()
    dropped = []
    for value_f, text_f in PAIRS:
        v, t = raw.get(value_f), raw.get(text_f)
        if v in (None, []):
            continue
        if not t or norm(t) not in norm(msg):
            dropped.append(value_f)
            raw[value_f] = [] if value_f == "genres" else None
    cond: dict = {}
    if a.is_followup and memory:
        cond = dict(memory)
    changed = []
    for k in ["play_date", "start_time", "end_time", "duration_minutes", "budget_krw", "game_mode", "mode_strict",
              "genres", "platform", "game_name", "selection_rank"]:
        v = raw.get(k)
        if v not in (None, []):
            if cond.get(k) != v:
                changed.append(k)
            cond[k] = v
    if raw.get("game_mode") is not None:
        cond["mode_strict"] = strict_rule(msg, a.mode_strict, a.mode_strict_text)
    if raw.get("genres"):
        cond["genre_strict"] = strict_rule(msg, a.genre_strict, a.genre_strict_text)
    if raw.get("party_size") is not None:
        basis = party_basis_rule(raw.get("party_text"), raw.get("party_basis"))
        n = raw["party_size"]
        cond["party_basis"] = basis
        cond["party_size"] = n if basis == "total" else (n + 1 if basis == "friends_only" else None)
        changed.append("party_size")
    if raw.get("budget_krw") is not None and raw.get("budget_basis") == "per_person":
        cond["budget_per_person_krw"] = raw["budget_krw"]
        cond["budget_krw"] = raw["budget_krw"] * cond["party_size"] if cond.get("party_size") else None
    if cond.get("start_time") and not cond.get("end_time") and cond.get("duration_minutes"):
        h, m = map(int, cond["start_time"].split(":"))
        end = datetime(2000, 1, 1, h, m) + timedelta(minutes=cond["duration_minutes"])
        cond["end_time"] = end.strftime("%H:%M")
    defaults = []
    if a.intent == "plan_create":
        if not cond.get("game_mode"):
            cond["game_mode"], cond["mode_strict"] = "coop", False
            defaults.append("game_mode=coop")
        cond.setdefault("mode_strict", False)
        if cond.get("mode_strict") is None:
            cond["mode_strict"] = False
        if not cond.get("platform"):
            cond["platform"] = "pc"
            defaults.append("platform=pc")
    clarify = None
    if a.intent == "plan_create":
        if cond.get("platform") in ("console", "mobile"):
            clarify = "범위 밖: PC(Steam) 게임만 추천할 수 있어요"
        elif not cond.get("party_size"):
            clarify = "되묻기: 본인 포함 몇 명이서 하실 건가요?"
    if a.intent == "fact_query" and not cond.get("game_name"):
        clarify = "되묻기: 어떤 게임이 궁금하신가요?"
    return {"intent": a.intent, "intent_reason": a.intent_reason, "is_followup": a.is_followup,
            "conditions": cond, "dropped_fields": dropped, "defaults_applied": defaults,
            "changed_fields": changed if a.is_followup else [], "clarify": clarify}


def run_analysis(llm) -> dict:
    out, memory = {}, None
    structured = llm.with_structured_output(AnalysisResult, method="json_schema")
    for rid, msg in REQUESTS.items():
        mem = memory if rid == "R7" else None
        sys = ANALYZE_SYSTEM.format(today=NOW.strftime("%Y-%m-%d"), weekday="월화수목금토일"[NOW.weekday()],
                                    now=NOW.strftime("%H:%M"), memory=json.dumps(mem, ensure_ascii=False) if mem else "없음")
        t = time.perf_counter()
        a = structured.invoke([("system", sys), ("human", msg)])
        ms = round((time.perf_counter() - t) * 1000)
        r = apply_rules(msg, a, mem)
        r["elapsed_ms"] = ms
        out[rid] = r
        if rid == "R1":
            memory = r["conditions"]
        c = r["conditions"]
        print(f"[A] {rid} {ms:>5}ms intent={r['intent']:<12} clarify={r['clarify']}")
        print(f"      조건={json.dumps(c, ensure_ascii=False)}")
        if r["dropped_fields"] or r["defaults_applied"] or r["changed_fields"]:
            print(f"      버림={r['dropped_fields']} 기본값={r['defaults_applied']} 변경={r['changed_fields']}")
    return out


# =============================================================== B. 계획 수립 (Tool 선택)
class SearchGamesArgs(BaseModel):
    min_players: int | None = Field(None, description="참여 인원 (조건 검색)")
    name: str | None = Field(None, description="게임명 (이름 검색)")
    game_mode: Literal["coop", "multiplayer"] = "coop"
    genres: list[str] = Field(default_factory=list)


class AppIdsArgs(BaseModel):
    steam_appids: list[int] = Field(description="Steam AppID 목록. 앞 Tool 결과로 채운다")


class PlanStepDraft(BaseModel):
    tool: Literal["search_games", "get_game_details", "get_deal_info"]
    reason: str = Field(description="이 Tool이 필요한 이유 한 문장")


class PlanDraft(BaseModel):
    steps: list[PlanStepDraft] = Field(description="호출할 Tool을 실행 순서대로. 필요 없는 Tool은 넣지 않는다")


PLAN_SYSTEM = """너는 PC 게임 플레이 플래너 Agent의 '계획 수립' 단계다.
아래 Tool 명세만 보고, 주어진 의도와 조건을 처리하는 데 필요한 Tool을 실행 순서대로 모두 고른다.
앞 Tool의 출력이 다음 Tool의 입력이 되는 경우도 계획에 포함한다(실행은 나중에 한다). 필요 없는 Tool은 고르지 않는다.
Tool 명세:
{specs}"""


def run_plan_structured(llm, analysis: dict, tools) -> dict:
    specs = json.dumps([{"name": t.name, "description": t.description, "input_schema": t.args} for t in tools],
                       ensure_ascii=False)
    structured = llm.with_structured_output(PlanDraft, method="json_schema")
    out = {}
    for rid in ["R1", "R2", "R8", "X2"]:
        a = analysis[rid]
        payload = {"intent": a["intent"], "conditions": a["conditions"], "user_message": REQUESTS[rid]}
        t = time.perf_counter()
        d = structured.invoke([("system", PLAN_SYSTEM.format(specs=specs)), ("human", json.dumps(payload, ensure_ascii=False))])
        ms = round((time.perf_counter() - t) * 1000)
        out[rid] = {"elapsed_ms": ms, "steps": [st.model_dump() for st in d.steps]}
        print(f"[B2] {rid} {ms:>5}ms 계획={[st.tool for st in d.steps]}")
        for st in d.steps:
            print(f"       {st.tool}: {st.reason}")
    return out


def run_plan_selection(llm, analysis: dict) -> dict:
    from langchain_core.tools import StructuredTool
    noop = lambda **_: ""
    tools = [
        StructuredTool.from_function(noop, name="search_games", args_schema=SearchGamesArgs,
                                     description="할 게임이 정해지지 않아 인원·게임 유형·장르 조건으로 후보 게임을 찾아야 할 때, 또는 사용자가 특정 게임 이름을 대며 최대 인원·게임 모드를 물을 때. 다음 Tool에 넘길 Steam AppID를 준다"),
        StructuredTool.from_function(noop, name="get_game_details", args_schema=AppIdsArgs,
                                     description="후보 게임의 현재 한국 원화 가격·무료 여부·할인율로 예산과 비교해야 할 때, 또는 사용자가 특정 게임의 가격을 물을 때. search_games가 준 Steam AppID가 필요하다"),
        StructuredTool.from_function(noop, name="get_deal_info", args_schema=AppIdsArgs,
                                     description="게임을 추천할 때, 판단을 통과한 최종 추천 후보에 다른 스토어 할인가·역대 최저가·구매 링크를 함께 보여 줘야 할 때. 추천 후보의 Steam AppID가 필요하다"),
    ]
    sys = ("너는 PC 게임 플레이 플래너 Agent의 '계획 수립' 단계다. 주어진 의도와 조건을 처리하는 데 필요한 Tool을 "
           "호출해야 하는 순서대로 모두 호출하라. 필요 없는 Tool은 호출하지 마라. 앞 Tool의 결과가 있어야 정할 수 있는 "
           "인자(steam_appids)는 빈 배열로 둔다.")
    bound = llm.bind_tools(tools)
    out = {}
    for rid in ["R1", "R2", "R8", "X2"]:
        a = analysis[rid]
        payload = {"intent": a["intent"], "conditions": a["conditions"], "user_message": REQUESTS[rid]}
        t = time.perf_counter()
        msg = bound.invoke([("system", sys), ("human", json.dumps(payload, ensure_ascii=False))])
        ms = round((time.perf_counter() - t) * 1000)
        calls = [{"tool": c["name"], "args": c["args"]} for c in msg.tool_calls]
        out[rid] = {"elapsed_ms": ms, "calls": calls}
        print(f"[B1] {rid} {ms:>5}ms bind_tools 선택={[c['tool'] for c in calls]}")
        for c in calls:
            print(f"       {c['tool']} args={json.dumps(c['args'], ensure_ascii=False)}")
    out["_structured"] = run_plan_structured(llm, analysis, tools)
    return out


# =============================================================== C. Tool 체인 (프로토타입)
class Counter:
    def __init__(self):
        self.calls = {"IGDB": 0, "Steam Store": 0, "CheapShark": 0}
        self.cache_hits = 0


_token: dict = {}


def igdb_headers() -> dict:
    if "v" not in _token:
        r = requests.post("https://id.twitch.tv/oauth2/token", timeout=10,
                          params={"client_id": os.getenv("IGDB_CLIENT_ID"), "client_secret": os.getenv("IGDB_CLIENT_SECRET"),
                                  "grant_type": "client_credentials"})
        r.raise_for_status()
        _token["v"] = r.json()["access_token"]
    return {"Client-ID": os.getenv("IGDB_CLIENT_ID"), "Authorization": f"Bearer {_token['v']}"}


def pc_players(modes: list[dict], field: str):
    pc = [m.get(field) for m in modes if m.get("platform") == 6 and m.get(field)]
    if pc:
        return max(pc), "pc"
    un = [m.get(field) for m in modes if m.get("platform") is None and m.get(field)]
    if un:
        return max(un), "unspecified"
    return None, None


def search_games(cnt: Counter, *, min_players: int, game_mode: str, genres: list[str], exclude_ids: list[int],
                 limit: int, offset: int) -> list[dict]:
    field = "onlinecoopmax" if game_mode == "coop" else "onlinemax"
    where = ["platforms = (6)", f"game_modes = ({3 if game_mode == 'coop' else 2})", "game_type = (0,8,9,10)",
             f"multiplayer_modes.{field} >= {min_players}"]
    g_ids = [i for k in genres if GENRE_MAP[k][0] == "genres" for i in GENRE_MAP[k][1]]
    t_ids = [i for k in genres if GENRE_MAP[k][0] == "themes" for i in GENRE_MAP[k][1]]
    parts = ([f"genres = ({','.join(map(str, g_ids))})"] if g_ids else []) + ([f"themes = ({','.join(map(str, t_ids))})"] if t_ids else [])
    if parts:
        where.append("(" + " | ".join(parts) + ")")
    if exclude_ids:
        where.append(f"id != ({','.join(map(str, exclude_ids))})")
    q = ("fields name,total_rating_count,genres.name,multiplayer_modes.platform,multiplayer_modes.onlinecoopmax,"
         "multiplayer_modes.onlinemax,external_games.external_game_source,external_games.uid; "
         f"where {' & '.join(where)}; sort total_rating_count desc; limit {limit}; offset {offset};")
    cnt.calls["IGDB"] += 1
    r = requests.post("https://api.igdb.com/v4/games", headers=igdb_headers(), data=q, timeout=10)
    r.raise_for_status()
    items = []
    for g in r.json():
        mx, plat = pc_players(g.get("multiplayer_modes", []), field)
        appids = [int(e["uid"]) for e in g.get("external_games", [])
                  if e.get("external_game_source") == 1 and str(e.get("uid", "")).isdigit()]
        status = "NO_PLAYER_INFO" if mx is None else ("NO_STEAM_ID" if not appids else "OK")
        items.append({"igdb_id": g["id"], "name": g["name"], "max_players": mx, "player_platform": plat,
                      "steam_appid": appids[0] if appids else None, "alt_appids": appids[1:], "status": status})
    return items


def steam_detail(appid: int) -> dict:
    r = requests.get("https://store.steampowered.com/api/appdetails", params={"appids": appid, "cc": "kr", "l": "korean"}, timeout=10)
    r.raise_for_status()
    body = r.json().get(str(appid), {})
    if not body.get("success"):
        return {"steam_appid": appid, "status": "NO_PRICE"}
    d = body["data"]
    po = d.get("price_overview")
    if d.get("is_free"):
        return {"steam_appid": appid, "name": d.get("name"), "is_free": True, "final_krw": 0, "status": "OK"}
    if not po or po.get("currency") != "KRW":
        return {"steam_appid": appid, "name": d.get("name"), "is_free": False, "status": "NO_PRICE"}
    return {"steam_appid": appid, "name": d.get("name"), "is_free": False, "final_krw": po["final"] // 100,
            "discount_pct": po.get("discount_percent", 0), "status": "OK"}


def get_details(cnt: Counter, cache: dict, appids: list[int]) -> dict:
    todo = [a for a in appids if a not in cache]
    cnt.cache_hits += len(appids) - len(todo)
    cnt.calls["Steam Store"] += len(todo)
    with ThreadPoolExecutor(max_workers=4) as ex:
        for d in ex.map(steam_detail, todo):
            cache[d["steam_appid"]] = d
    return {a: cache[a] for a in appids}


def judge(cands: list[dict], details: dict, party: int, budget: int | None) -> dict:
    passed, excluded = [], []
    for c in cands:
        if c["status"] != "OK":
            excluded.append((c["name"], c["status"])); continue
        if c["max_players"] < party:
            excluded.append((c["name"], f"NOT_ENOUGH_PLAYERS({c['max_players']}<{party})")); continue
        d = details.get(c["steam_appid"])
        if not d or d["status"] != "OK":
            excluded.append((c["name"], "NO_PRICE")); continue
        total = d["final_krw"] * party
        if budget is not None and total > budget:
            excluded.append((c["name"], f"OVER_BUDGET({total}>{budget})")); continue
        passed.append({**c, "price_krw": d["final_krw"], "total_cost_krw": total})
    priced = [(c, details[c["steam_appid"]]) for c in cands if c["status"] == "OK"
              and c["steam_appid"] in details and details[c["steam_appid"]]["status"] == "OK"]
    reverse = {}
    fit = [(c, d) for c, d in priced if c["max_players"] >= party]
    if fit:
        c, d = min(fit, key=lambda x: x[1]["final_krw"])
        reverse["필요한 예산"] = f"{d['final_krw'] * party}원이면 {c['name']} 가능"
    if budget is not None:
        reverse["1인 가격 상한"] = f"{budget // party}원 이하 게임이면 가능"
        best = None
        for c, d in priced:
            n = c["max_players"] if d["final_krw"] == 0 else min(c["max_players"], budget // d["final_krw"])
            if n >= 1 and (best is None or n > best[0]):
                best = (n, c["name"])
        if best and best[0] < party:
            reverse["가능한 인원"] = f"{best[0]}명 이하면 {best[1]} 가능"
    return {"passed": passed, "excluded": excluded, "reverse": reverse}


def deal_info(cnt: Counter, appids: list[int], cache: dict) -> list[dict]:
    h = {"User-Agent": UA}
    out, ids = [cache[a] for a in appids if a in cache], {}
    cnt.cache_hits += len(out)
    for a in [x for x in appids if x not in cache]:
        cnt.calls["CheapShark"] += 1
        r = requests.get("https://www.cheapshark.com/api/1.0/games", params={"steamAppID": a}, headers=h, timeout=10)
        r.raise_for_status()
        if r.json():
            ids[r.json()[0]["gameID"]] = a
        else:
            out.append({"steam_appid": a, "status": "NO_DEAL"})
    if ids:
        cnt.calls["CheapShark"] += 1
        r = requests.get("https://www.cheapshark.com/api/1.0/games", params={"ids": ",".join(ids)}, headers=h, timeout=10)
        r.raise_for_status()
        for gid, g in r.json().items():
            best = min(g["deals"], key=lambda x: float(x["price"])) if g.get("deals") else None
            out.append({"steam_appid": ids[gid], "title": g["info"]["title"], "status": "OK",
                        "cheapest_now_usd": float(best["price"]) if best else None,
                        "cheapest_ever_usd": float(g["cheapestPriceEver"]["price"])})
    for d in out:
        cache[d["steam_appid"]] = d
    return out


def run_chain(rid: str, cond: dict, session: dict, limit_replan: int = 3, page: int = 10) -> dict:
    """설계한 순서: search_games → (인원 적합 항목만) get_game_details → 판단 → (재계획) → get_deal_info.

    session: 세션 캐시 {"details": AppID별 가격, "search": 인자별 검색 결과}. 같은 세션의 후속 요청이 이어받는다.
    """
    cnt, cache = Counter(), session["details"]
    party, budget = cond["party_size"], cond.get("budget_krw")
    state = {"offset": 0, "game_mode": cond["game_mode"], "genres": list(cond.get("genres", [])), "seen": []}
    all_cands, rounds, t0 = [], [], time.perf_counter()
    rnd, change = 0, "첫 계획"
    while True:
        tr = time.perf_counter()
        args = {"min_players": party, "game_mode": state["game_mode"], "genres": state["genres"],
                "exclude_ids": state["seen"] if state["game_mode"] != cond["game_mode"] else [],
                "limit": page, "offset": state["offset"]}
        key = json.dumps(args, sort_keys=True)
        if key in session["search"]:
            items = session["search"][key]
            cnt.cache_hits += 1
        else:
            items = search_games(cnt, **args)
            session["search"][key] = items
        new = [i for i in items if i["igdb_id"] not in {c["igdb_id"] for c in all_cands}]
        all_cands += new
        state["seen"] += [i["igdb_id"] for i in new]
        fit_ids = [c["steam_appid"] for c in all_cands if c["status"] == "OK" and c["max_players"] >= party]
        before = cnt.calls["Steam Store"]
        details = get_details(cnt, cache, fit_ids)
        j = judge(all_cands, details, party, budget)
        rounds.append({"round": rnd, "change": change, "search_args": {"min_players": party, "game_mode": state["game_mode"],
                       "genres": state["genres"], "offset": state["offset"]},
                       "igdb_items": len(items), "new_items": len(new),
                       "item_status": {s: sum(1 for i in items if i["status"] == s) for s in {i["status"] for i in items}},
                       "details_input": len(fit_ids), "details_new_calls": cnt.calls["Steam Store"] - before,
                       "passed": [p["name"] for p in j["passed"]], "elapsed_ms": round((time.perf_counter() - tr) * 1000)})
        r = rounds[-1]
        print(f"[C] {rid} round {rnd} ({change}) IGDB {r['igdb_items']}건 {r['item_status']} → 가격 조회 입력 {r['details_input']}개"
              f"(새 호출 {r['details_new_calls']}) → 통과 {len(j['passed'])}개 {r['elapsed_ms']}ms")
        if j["passed"] or rnd >= limit_replan:
            break
        rnd += 1
        if rnd == 1:
            state["offset"] += page; change = "1차: 다음 페이지"
        elif rnd == 2 and not cond.get("mode_strict") and state["game_mode"] == "coop":
            state["game_mode"], state["offset"] = "multiplayer", 0; change = "2차: 협동 → 멀티플레이 완화"
        elif rnd == 3 and state["genres"] and not cond.get("genre_strict"):
            state["genres"], state["offset"] = [], 0; change = "3차: 장르 제거"
        else:
            state["offset"] += page; change = f"{rnd}차: 다음 페이지(대체)"
    deals = deal_info(cnt, [p["steam_appid"] for p in j["passed"][:3]], session.setdefault("deals", {})) if j["passed"] else []
    result = {"conditions": {"party_size": party, "budget_krw": budget, "game_mode": cond["game_mode"],
                             "mode_strict": cond.get("mode_strict"), "genres": cond.get("genres", []),
                             "genre_strict": cond.get("genre_strict")},
              "rounds": rounds, "replan_count": rnd, "limit_reached": not j["passed"],
              "passed": [{k: p[k] for k in ("name", "max_players", "player_platform", "price_krw", "total_cost_krw")} for p in j["passed"][:5]],
              "excluded_sample": j["excluded"][:12], "excluded_total": len(j["excluded"]), "reverse": j["reverse"],
              "deals": deals, "api_calls": cnt.calls, "cache_hits": cnt.cache_hits,
              "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    print(f"    결과: 재계획 {rnd}회, 상한 도달={result['limit_reached']}, 호출={cnt.calls}, 캐시 적중={cnt.cache_hits}, "
          f"{result['elapsed_ms']}ms")
    for p in result["passed"][:3]:
        print(f"      추천 {p}")
    if result["limit_reached"] or result["reverse"]:
        print(f"      역산 기준 {result['reverse']}")
    return result


def main():
    from langchain_openai import ChatOpenAI
    llm = ChatOpenAI(model=MODEL, temperature=0, timeout=30)
    print(f"model={MODEL}, today={NOW:%Y-%m-%d %H:%M}\n")
    analysis = run_analysis(llm)
    print()
    plans = run_plan_selection(llm, analysis)
    print()
    chains = {}
    for rid in ["R1", "R2", "R3", "R3a", "R7"]:
        if analysis[rid]["clarify"]:
            print(f"[C] {rid} 되묻기 대상이라 Tool을 호출하지 않음: {analysis[rid]['clarify']}")
    r1_session = {"details": {}, "search": {}}
    chains["R1"] = run_chain("R1", analysis["R1"]["conditions"], r1_session)
    # R7: R1과 같은 세션에서 예산만 바꾼 후속 요청. 캐시를 이어받아 외부 호출 없이 판단만 다시 하는지 확인
    chains["R7"] = run_chain("R7", analysis["R7"]["conditions"], r1_session)
    for rid in ["R2", "R3", "R3a"]:
        if not analysis[rid]["clarify"]:
            chains[rid] = run_chain(rid, analysis[rid]["conditions"], {"details": {}, "search": {}})
    print()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "result.json").write_text(json.dumps({"checked_at": NOW.isoformat(timespec="seconds"), "model": MODEL,
                                                 "analysis": analysis, "plan_selection": plans, "chains": chains},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved:", (OUT / "result.json").relative_to(ROOT))


if __name__ == "__main__":
    main()
