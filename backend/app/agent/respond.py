"""최종 응답 노드 (F3011, Agent설계 9·10절).

응답 구조(추천, 제외 사유, 판단 기준, 역산 기준, 근거 Tool, 안내)는 규칙으로 만들고,
문장만 LLM이 쓴다. LLM 문장에 응답 구조에 없는 숫자가 있으면 템플릿 문장으로 바꾼다.
plan_confirm이면 직전 추천 요약으로 계획을 저장한다 (Tool이 아니라 실행 흐름이 직접 수행).
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from ..services.plans import PlanError
from .prompts import CHITCHAT_SYSTEM, SUMMARY_SYSTEM
from .state import CARRY_FIELDS, AgentState, RunContext

MODE_KR = {"coop": "협동", "multiplayer": "멀티플레이"}
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
USAGE = ("함께 할 인원과 예산, 원하는 게임 유형을 알려 주시면 PC(Steam) 게임을 찾아 최대 인원과 원화 가격, 총비용을 "
         "비교해 드려요. 예를 들어 \"나 포함 3명이서 총 10만 원 안으로 협동 게임 추천해 줘\"처럼 말씀해 주세요. "
         "추천을 받은 뒤 \"1번으로 오늘 저녁 8시부터 2시간 저장해 줘\"라고 하면 플레이 계획으로 저장돼요.")


def empty_reply(kind: str, text: str) -> dict[str, Any]:
    return {"kind": kind, "text": text, "recommendations": [], "excluded": [], "criteria": None,
            "reverse_criteria": [], "evidence": [], "notices": [], "fact": None, "candidates": [],
            "saved_plan": None, "overlaps": []}


KOR_NUM_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(만|천)?(?:\s*(\d[\d,]*)\s*천)?")


def _numbers(text: str) -> set[float]:
    out = set()
    for tok in NUM_RE.findall(text):
        try:
            out.add(float(tok.replace(",", "")))
        except ValueError:
            pass
    return out


def _text_numbers(text: str) -> list[tuple[float, float]]:
    """문장 속 숫자를 (쓴 그대로의 값, 만·천 단위를 반영한 값)으로 읽는다. 예: '27만' → (27, 270000), '9만 6천' → (9, 96000)."""
    out = []
    for m in KOR_NUM_RE.finditer(text):
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = {"만": 10000, "천": 1000}.get(m.group(2) or "", 1)
        v = n * unit + (float(m.group(3).replace(",", "")) * 1000 if m.group(3) and m.group(2) == "만" else 0)
        out.append((n, v))
    return out


def guarded_text(ctx: RunContext, system: str, payload: dict, fallback: str) -> str:
    """LLM 문장을 쓰되, 근거 JSON에 없는 숫자(10 초과)가 있으면 템플릿 문장을 쓴다."""
    if ctx.llm is None:
        return fallback
    started = time.perf_counter()
    ctx.stats["llm_calls"] += 1
    body = json.dumps(payload, ensure_ascii=False, default=str)
    try:
        text = ctx.llm.text(system, body)
    except Exception as e:  # noqa: BLE001
        ctx.pub.emit("llm_decision", node="respond", kind="summary", decision="template",
                     reason=f"LLM 호출 실패 ({type(e).__name__})", fallback=True,
                     elapsed_ms=round((time.perf_counter() - started) * 1000))
        return fallback
    allowed = _numbers(body)
    unknown = sorted(v for n, v in _text_numbers(text) if v > 10 and v not in allowed and not (v == n and n <= 10))
    fallback_used = not text or bool(unknown)
    ctx.pub.emit("llm_decision", node="respond", kind="summary", decision="template" if fallback_used else "llm",
                 reason=("근거에 없는 숫자 " + ", ".join(f"{n:g}" for n in unknown[:3])) if unknown else "응답 구조로 문장 생성",
                 model=ctx.llm.model, elapsed_ms=round((time.perf_counter() - started) * 1000), fallback=fallback_used)
    return fallback if fallback_used else text


# --------------------------------------------------------------------------- 추천
def _criteria(cond: dict, rp: dict, analysis: dict) -> dict[str, Any]:
    party, budget = cond.get("party_size"), cond.get("budget_krw")
    applied_mode = rp.get("game_mode", cond.get("game_mode"))
    basis = "onlinecoopmax" if applied_mode == "coop" else "onlinemax"
    formulas = [f"PC 기준 최대 인원({basis}) ≥ {party}명"]
    formulas.append(f"총비용 = 1인 원화 가격 × {party}명 ≤ {budget:,}원" if budget is not None else "예산 조건 없음 (가격만 표시)")
    return {"party_size": party, "budget_krw": budget, "budget_per_person_krw": cond.get("budget_per_person_krw"),
            "game_mode": cond.get("game_mode"), "game_mode_applied": applied_mode,
            "game_mode_relaxed": applied_mode != cond.get("game_mode"), "mode_strict": cond.get("mode_strict"),
            "genres": cond.get("genres") or [], "genres_applied": rp.get("genres", cond.get("genres") or []),
            "genre_strict": cond.get("genre_strict"), "platform": cond.get("platform", "pc"),
            "play_date": cond.get("play_date"), "start_time": cond.get("start_time"), "end_time": cond.get("end_time"),
            "defaults_applied": analysis.get("defaults_applied", []), "formulas": formulas,
            "excluded_previous": len(cond.get("exclude_igdb_ids") or [])}


def _evidence(records: list[dict], details: dict) -> list[dict[str, Any]]:
    out: dict[str, dict] = {}
    for r in records:
        e = out.setdefault(r["tool"], {"tool": r["tool"], "source": None, "calls": 0, "cache_hits": 0, "failed": 0})
        if r["cached"]:
            e["cache_hits"] += r["items"]
        else:
            e["calls"] += 1
            e["source"] = r["source"]
            e["failed"] += 0 if r["ok"] else 1
    checked = sorted({d.get("checked_at") for d in details.values() if d.get("checked_at")})
    if "get_game_details" in out and checked:
        out["get_game_details"]["checked_at"] = checked[-1]
    return list(out.values())


def _deal_view(deal: dict | None, deals_error: str | None) -> tuple[str | None, dict | None]:
    if deal is None:
        return ("FAILED" if deals_error else None), None
    if deal.get("status") != "OK":
        return deal.get("status"), None
    keep = ("title", "cheapest_now_usd", "retail_usd", "savings_pct", "cheapest_store", "deal_url",
            "cheapest_ever_usd", "cheapest_ever_date")
    return "OK", {k: deal.get(k) for k in keep}


def _recommendation_reply(state: AgentState, ctx: RunContext) -> tuple[str, dict]:
    cond, rp = state["conditions"], state.get("replan") or {}
    ev = state.get("evaluation") or {"passed": [], "excluded": [], "reverse_criteria": []}
    deals, deals_error = state.get("deals") or {}, state.get("deals_error")
    party, budget = cond["party_size"], cond.get("budget_krw")
    reply = empty_reply("recommendation", "")
    recs = []
    for i, p in enumerate(ev["passed"][:3], start=1):
        status, deal = _deal_view(deals.get(str(p["steam_appid"])), deals_error)
        recs.append({"rank": i, **p, "deal_status": status, "deal": deal})
    reply.update(recommendations=recs, excluded=ev["excluded"][:30], criteria=_criteria(cond, rp, state.get("analysis") or {}),
                 reverse_criteria=ev["reverse_criteria"], evidence=_evidence(state.get("tool_calls") or [], state.get("details") or {}))
    notices = []
    checked = next((e.get("checked_at") for e in reply["evidence"] if e.get("checked_at")), None)
    if checked:
        notices.append(f"가격은 {checked[:16].replace('T', ' ')} 조회 기준이에요.")
    if any(r["deal"] for r in recs):
        notices.append("할인 정보(USD)는 참고용이며 예산 판단에는 원화 가격만 썼어요.")
    if deals_error and recs:
        notices.append(f"할인 정보를 가져오지 못했어요 ({deals_error}). 추천은 원화 가격 기준으로 그대로 보여 드려요.")
    for r in recs:
        if r["player_estimated"]:
            notices.append(f"{r['name']}의 최대 인원은 PC 항목이 없어 플랫폼 미지정 값을 썼어요 (추정).")
    crit = reply["criteria"]
    if crit["excluded_previous"]:
        notices.append(f"직전에 추천한 게임 {crit['excluded_previous']}개는 빼고 찾았어요.")
    if crit["game_mode_relaxed"]:
        notices.append("협동 게임에서 찾지 못해 멀티플레이 게임까지 넓혀 찾았어요.")
    if crit["genres"] and not crit["genres_applied"]:
        notices.append("장르 조건을 빼고 찾았어요.")
    if "platform=pc" in crit["defaults_applied"]:
        notices.append("플랫폼을 말씀하지 않아 PC(Steam) 기준으로 찾았어요.")
    if cond.get("duration_minutes") or cond.get("end_time"):
        notices.append("플레이 시간은 게임 판단에 쓰지 않고 계획의 시작·종료 시각으로만 써요.")
    if recs and not (cond.get("play_date") and cond.get("start_time")):
        notices.append("계획으로 저장할 때 날짜와 시작 시각을 알려 주세요.")
    status = "ok"
    if state.get("limit_reached"):
        status = "limit_reached"
        notices.append(f"재계획 {rp.get('count', 0)}회까지 조건을 모두 충족하는 게임을 찾지 못했어요.")
    reply["notices"] = notices

    payload = {"criteria": {k: crit[k] for k in ("party_size", "budget_krw", "game_mode_applied", "game_mode_relaxed", "genres_applied",
                                                 "excluded_previous")},
               "recommendations": [{k: r[k] for k in ("rank", "name", "max_players", "price_krw", "total_cost_krw", "is_free", "discount_pct")}
                                   | {"deal": r["deal"]} for r in recs],
               "excluded_count": len(ev["excluded"]), "excluded_by_reason": ev.get("excluded_by_reason", {}),
               "replans": [h["change"].split(" (")[0] for h in rp.get("history", [])], "limit_reached": bool(state.get("limit_reached")),
               "reverse_criteria": [r["text"] for r in ev["reverse_criteria"]]}
    reply["text"] = guarded_text(ctx, SUMMARY_SYSTEM, payload, _recommendation_template(recs, party, budget, crit, rp, ev))
    return status, reply


def _recommendation_template(recs, party, budget, crit, rp, ev) -> str:
    mode = MODE_KR.get(crit["game_mode_applied"], "")
    if recs:
        head = (f"{party}명이 총 {budget:,}원 안에서 할 수 있는 {mode} 게임 {len(recs)}개를 찾았어요."
                if budget is not None else f"{party}명이 함께 할 수 있는 {mode} 게임 {len(recs)}개를 찾았어요.")
        top = recs[0]
        price = "무료" if top["is_free"] else f"1인 {top['price_krw']:,}원, 총 {top['total_cost_krw']:,}원"
        tail = f" 가장 위 추천은 {top['name']}(최대 {top['max_players']}명, {price})예요."
        if rp.get("history"):
            tail += f" 재계획 {len(rp['history'])}회 끝에 찾았어요."
        return head + tail
    reverse = " ".join(r["text"] + "." for r in ev.get("reverse_criteria", [])[:2])
    return f"재계획 {rp.get('count', 0)}회까지 찾았지만 조건을 모두 충족하는 게임이 없었어요. {reverse}".strip()


# --------------------------------------------------------------------------- 사실 조회
def _fact_reply(state: AgentState, ctx: RunContext) -> tuple[str, dict]:
    cond = state["conditions"]
    status = state.get("search_status")
    if status == "ambiguous":
        r = empty_reply("clarify", "어떤 게임인지 정확히 알려 주세요: " + ", ".join(state.get("ambiguous") or []))
        r["candidates"] = state.get("ambiguous") or []
        return "clarify", r
    if status == "no_result":
        return "ok", empty_reply("notice", f"'{cond.get('game_name')}' 게임을 찾지 못했어요. 영어 공식 이름으로 다시 알려 주세요.")
    if status != "ok" or not state.get("candidates"):
        return "error", empty_reply("notice", "게임 정보를 가져오지 못했어요. 잠시 후 다시 시도해 주세요.")
    c = state["candidates"][0]
    d = (state.get("details") or {}).get(str(c.get("steam_appid"))) or {}
    fact = {"name": c["name"], "release_year": c.get("release_year"), "game_modes": c.get("game_modes"),
            "max_coop_players": c.get("max_coop_players"), "max_online_players": c.get("max_online_players"),
            "player_platform": c.get("player_platform"), "steam_appid": c.get("steam_appid"),
            "price_krw": (0 if d.get("is_free") else d.get("final_krw")) if d.get("status") == "OK" else None,
            "discount_pct": d.get("discount_pct") if d.get("status") == "OK" else None,
            "store_url": d.get("store_url"), "price_checked_at": d.get("checked_at")}
    reply = empty_reply("fact", "")
    reply["fact"] = fact
    reply["evidence"] = _evidence(state.get("tool_calls") or [], state.get("details") or {})
    if fact["player_platform"] == "unspecified":
        reply["notices"].append("PC 항목이 없어 플랫폼 미지정 인원 값을 썼어요 (추정).")
    if fact["price_checked_at"]:
        reply["notices"].append(f"가격은 {fact['price_checked_at'][:16].replace('T', ' ')} 조회 기준이에요.")
    coop, online = fact["max_coop_players"], fact["max_online_players"]
    segs = [s for s in (f"온라인 협동 {coop}명" if coop else None, f"온라인 멀티 {online}명" if online else None) if s]
    parts = [f"{c['name']}의 PC 기준 최대 인원은 {', '.join(segs)}이에요." if segs
             else f"{c['name']}의 최대 인원 정보는 확인할 수 없어요."]
    if fact["price_krw"] is not None:
        parts.append(f"현재 Steam 가격은 {'무료' if fact['price_krw'] == 0 else format(fact['price_krw'], ',') + '원'}이에요.")
    payload = {"question": state["user_message"],
               "fact": {k: v for k, v in fact.items() if v not in (None, [], "") and k not in ("store_url", "price_checked_at", "steam_appid")}}
    reply["text"] = guarded_text(ctx, SUMMARY_SYSTEM, payload, " ".join(parts))
    return "ok", reply


# --------------------------------------------------------------------------- 계획 저장
def _confirm_reply(state: AgentState, ctx: RunContext) -> tuple[str, dict]:
    cond = state["conditions"]
    recs = ctx.memory.get("last_recommendations") or []
    rec = recs[cond["selection_rank"] - 1]
    try:
        plan, overlaps = ctx.plans.create_from_recommendation(
            ctx.session_id, rec, cond, cond["play_date"], cond["start_time"], cond["end_time"], memo=cond.get("memo"))
    except PlanError as e:
        return "clarify", empty_reply("clarify", e.message)
    ctx.pub.emit("plan_saved", node="respond", plan_id=plan["plan_id"], overlaps=overlaps)
    ctx.memory["last_plan_id"] = plan["plan_id"]
    text = (f"{plan['game_name']} 플레이 계획을 저장했어요 ({plan['play_date']} {plan['start_time']}~{plan['end_time']}, "
            f"{plan['participant_count']}명, 총 {plan['total_cost_krw']:,}원).")
    if overlaps:
        text += " 같은 시간대에 " + ", ".join(f"'{o['game_name']}'({o['start_time']}~{o['end_time']})" for o in overlaps) + \
                " 계획이 있어요. 저장은 했으니 계획 관리 화면에서 확인해 주세요."
    reply = empty_reply("plan_saved", text)
    reply.update(saved_plan=plan, overlaps=overlaps)
    return "ok", reply


# --------------------------------------------------------------------------- 노드
FAILURE_TEXT = {
    "LLM_NOT_CONFIGURED": "LLM 키가 설정되지 않았어요. .env의 OPENAI_API_KEY와 OPENAI_BASE_URL을 확인해 주세요.",
    "LLM_FAILED": "요청을 분석하지 못했어요. 잠시 후 다시 시도해 주세요.",
}


def build_reply(state: AgentState, ctx: RunContext) -> tuple[str, dict]:
    failure = state.get("failure")
    if failure:
        return "error", empty_reply("notice", FAILURE_TEXT.get(failure.get("code"), "처리 중 오류가 발생했어요. 잠시 후 다시 시도해 주세요."))
    clarify = state.get("clarify")
    if clarify:
        return ("clarify" if clarify["kind"] == "clarify" else "ok"), empty_reply(clarify["kind"], clarify["question"])
    intent = state.get("intent")
    if intent == "chitchat":
        return "ok", empty_reply("chitchat", guarded_text(ctx, CHITCHAT_SYSTEM, {"user_message": state["user_message"]}, USAGE))
    if intent == "plan_confirm":
        return _confirm_reply(state, ctx)
    fatal = state.get("fatal")
    if fatal:
        if fatal["code"] == "MISSING_API_KEY":
            names = ", ".join(fatal.get("missing") or []) or "API 키"
            text = f"게임 검색에 필요한 키가 설정되지 않았어요. .env의 {names}를 확인해 주세요."
        else:
            text = "외부 API 인증에 실패했어요. .env의 키 값을 확인해 주세요."
        return "error", empty_reply("notice", text)
    if intent == "fact_query":
        return _fact_reply(state, ctx)
    if state.get("search_status") == "failed" and not (state.get("evaluation") or {}).get("passed"):
        return "error", empty_reply("notice", "게임 목록을 가져오지 못했어요. 잠시 후 다시 시도해 주세요.")
    return _recommendation_reply(state, ctx)


def update_memory(state: AgentState, ctx: RunContext, reply: dict) -> None:
    m = ctx.memory
    intent, cond = state.get("intent"), state.get("conditions") or {}
    if intent == "plan_create" and cond and not state.get("clarify"):
        m["conditions"] = {k: cond[k] for k in CARRY_FIELDS if k in cond}
    if reply["kind"] == "recommendation":
        # 다음 "다른 게임으로" 요청에서 뺄 게임: 이번에 제외한 게임 + 이번 추천
        m["shown_igdb_ids"] = list(dict.fromkeys(list(cond.get("exclude_igdb_ids") or [])
                                                 + [r["igdb_id"] for r in reply["recommendations"] if r.get("igdb_id")]))
        m["last_recommendations"] = [
            {k: r.get(k) for k in ("rank", "name", "igdb_id", "steam_appid", "max_players", "player_basis", "price_krw",
                                   "total_cost_krw", "price_checked_at", "store_url")} for r in reply["recommendations"]]
    if intent:
        m["last_intent"] = intent
    turns = list(m.get("recent_turns") or [])
    turns += [{"role": "user", "text": state.get("user_message", "")[:300]}, {"role": "assistant", "text": reply["text"][:300]}]
    m["recent_turns"] = turns[-6:]


def respond(state: AgentState, ctx: RunContext) -> dict[str, Any]:
    status, reply = build_reply(state, ctx)
    update_memory(state, ctx, reply)
    return {"reply": reply, "status": status}
