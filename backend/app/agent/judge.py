"""결과 통합·제약 판단·재계획 결정 노드 (F3008, F3009, Agent설계 7·8절).

판단에는 LLM을 쓰지 않는다. 외부 API로 확인한 값으로만 계산하고, 확인하지 못한 값은 판단하지 않은 채 제외한다.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .state import AgentState, RunContext

BASIS_KR = {"onlinecoopmax": "온라인 협동", "onlinemax": "온라인 멀티플레이"}


def _rec(c: dict, d: dict, party: int, budget: int | None) -> dict[str, Any]:
    price = 0 if d.get("is_free") else d["final_krw"]
    return {
        "igdb_id": c["igdb_id"], "steam_appid": c["steam_appid"], "name": c["name"],
        "store_name": d.get("name"), "header_image": d.get("header_image"),
        "genres": d.get("genres") or c.get("genres") or [], "required_age": d.get("required_age"),
        "max_players": c["max_players"], "player_basis": c["player_basis"],
        "player_estimated": c.get("player_platform") == "unspecified",
        "price_krw": price, "initial_krw": d.get("initial_krw", price), "is_free": bool(d.get("is_free")),
        "discount_pct": d.get("discount_pct", 0), "total_cost_krw": price * party, "budget_krw": budget,
        "store_url": d.get("store_url"), "price_checked_at": d.get("checked_at"),
    }


def evaluate(candidates: list[dict], details: dict[str, dict], party: int, budget: int | None,
             exclude_ids: set[int] | None = None) -> dict[str, Any]:
    """후보 하나는 정해진 순서대로 확인하고, 처음 걸린 사유 하나로 제외한다 (Agent설계 7.1)."""
    exclude_ids = exclude_ids or set()
    passed, excluded = [], []
    for c in candidates:
        basis = BASIS_KR.get(c.get("player_basis"), "")
        code = reason = None
        d = details.get(str(c.get("steam_appid")))
        if c.get("igdb_id") in exclude_ids:
            code, reason = "ALREADY_RECOMMENDED", "직전에 추천한 게임이라 이번에는 뺐어요"
        elif c["status"] == "NO_PLAYER_INFO":
            code, reason = "NO_PLAYER_INFO", f"PC 기준 {basis} 인원 정보가 없어 판단하지 않았어요"
        elif c["status"] == "NO_STEAM_ID":
            code, reason = "NO_STEAM_ID", "Steam에서 파는 게임이 아니라 가격을 확인할 수 없어요"
        elif c["max_players"] < party:
            code, reason = "NOT_ENOUGH_PLAYERS", f"{basis} 최대 {c['max_players']}명이라 {party}명이 함께 할 수 없어요"
        elif d is None or d.get("status") in ("DETAILS_FAILED", "TIMEOUT", "RATE_LIMITED", "UPSTREAM_ERROR"):
            code, reason = "DETAILS_FAILED", "가격 조회에 실패해 판단하지 않았어요"
        elif d.get("status") != "OK":
            code, reason = "NO_PRICE", f"{d.get('status_reason') or '한국 판매 가격 없음'}이라 가격을 확인할 수 없어요"
        else:
            rec = _rec(c, d, party, budget)
            if budget is not None and rec["total_cost_krw"] > budget:
                code, reason = "OVER_BUDGET", f"총 {rec['total_cost_krw']:,}원으로 예산 {budget:,}원을 넘어요"
            else:
                passed.append(rec)
        if code:
            excluded.append({"name": c.get("name"), "steam_appid": c.get("steam_appid"), "reason_code": code, "reason": reason})
    return {"passed": passed, "excluded": excluded,
            "excluded_by_reason": dict(Counter(e["reason_code"] for e in excluded)),
            "reverse_criteria": reverse_criteria([c for c in candidates if c.get("igdb_id") not in exclude_ids],
                                                 details, party, budget, bool(passed))}


def reverse_criteria(candidates: list[dict], details: dict[str, dict], party: int, budget: int | None,
                     has_passed: bool) -> list[dict[str, Any]]:
    """확인한 값에서 거꾸로 계산한 기준 (Agent설계 7.2). 플레이 시간처럼 확인할 수 없는 값은 쓰지 않는다."""
    out: list[dict[str, Any]] = []
    priced = []
    for c in candidates:
        d = details.get(str(c.get("steam_appid")))
        if c["status"] == "OK" and d and d.get("status") == "OK":
            priced.append((c, 0 if d.get("is_free") else d["final_krw"]))
    fit = [(c, p) for c, p in priced if c["max_players"] >= party]
    if budget is not None and fit and not has_passed:
        c, p = min(fit, key=lambda x: x[1])
        if p * party > budget:
            out.append({"kind": "budget", "value": p * party,
                        "text": f"예산을 {p * party:,}원으로 올리면 {c['name']}을(를) {party}명이 함께 살 수 있어요"})
    if budget is not None and party:
        per = budget // party
        out.append({"kind": "per_person", "value": per, "text": f"1인 {per:,}원 이하인 게임이면 {party}명이 예산 안에서 할 수 있어요"})
    if budget is not None and not has_passed:
        best = None
        for c, p in priced:
            n = c["max_players"] if p == 0 else min(c["max_players"], budget // p)
            if 2 <= n < party and (best is None or n > best[0]):
                best = (n, c["name"])
        if best:
            out.append({"kind": "party", "value": best[0], "text": f"인원이 {best[0]}명 이하면 {best[1]}을(를) 예산 안에서 할 수 있어요"})
    if not fit and not has_passed:
        known = [c for c in candidates if c["status"] in ("OK", "NO_STEAM_ID") and c.get("max_players")]
        if known:
            top = max(known, key=lambda c: c["max_players"])
            if top["max_players"] < party:
                out.append({"kind": "party_players", "value": top["max_players"],
                            "text": f"인원이 {top['max_players']}명 이하면 {top['name']} 등이 인원 조건을 만족해요 (가격은 확인하지 않았어요)"})
    return out


def next_change(rp: dict[str, Any], cond: dict[str, Any]) -> dict[str, Any]:
    """재계획 회차별 변경 하나 (Agent설계 8절). 적용할 수 없는 단계는 다음 페이지 탐색으로 대체한다."""
    rp = dict(rp)
    n = rp["count"] + 1
    if n == 2 and not cond.get("mode_strict") and rp["game_mode"] == "coop":
        change = "게임 유형 완화: 협동 → 멀티플레이 (인원 기준 onlinemax)"
        rp.update(game_mode="multiplayer", offset=0, exclude_ids=list(rp.get("seen_ids") or []))
    elif n == 3 and rp["genres"] and not cond.get("genre_strict"):
        change = "장르 조건 제거"
        rp.update(genres=[], offset=0, exclude_ids=list(rp.get("seen_ids") or []))
    else:
        planned = {2: "게임 유형 완화", 3: "장르 제거"}.get(n)
        change = "다음 페이지 탐색" + (f" ({planned} 적용 불가로 대체)" if planned else "")
        rp["offset"] = rp.get("next_offset") if rp.get("next_offset") is not None else rp["offset"] + 10
    rp["count"] = n
    rp["history"] = list(rp.get("history") or []) + [{"round": n, "change": change, "reason": "조건을 모두 충족하는 후보가 0개"}]
    return rp


def judge(state: AgentState, ctx: RunContext) -> dict[str, Any]:
    if state.get("failure"):
        return {"decision": "respond"}
    if state.get("phase") == "enrich":
        return {"decision": "respond"}
    if state.get("fatal") or state["intent"] != "plan_create":
        return {"decision": "respond"}
    cond = state["conditions"]
    rp = dict(state["replan"])
    party, budget = cond["party_size"], cond.get("budget_krw")
    ev = evaluate(state.get("candidates") or [], state.get("details") or {}, party, budget,
                  set(cond.get("exclude_igdb_ids") or []))
    has_enrich = any(s["phase"] == "enrich" for s in state["plan"]["steps"])
    limit_reached = False
    if ev["passed"]:
        decision = "enrich" if has_enrich else "respond"
    elif state.get("search_status") == "failed":
        decision = "respond"            # 일시 오류는 재계획하지 않는다 (Tool 계층에서 이미 1회 재시도)
    elif rp["count"] < rp["limit"]:
        decision = "replan"
    else:
        decision, limit_reached = "respond", True
    ctx.pub.emit("judgement_made", node="judge", round=rp["count"], candidates=len(state.get("candidates") or []),
                 passed=len(ev["passed"]), excluded_by_reason=ev["excluded_by_reason"],
                 reverse_criteria=[r["text"] for r in ev["reverse_criteria"]], decision=decision)
    if decision == "replan":
        rp = next_change(rp, cond)
        last = rp["history"][-1]
        ctx.pub.emit("replan_started", node="judge", round=rp["count"], change=last["change"], reason=last["reason"],
                     limit=rp["limit"])
    if limit_reached:
        ctx.pub.emit("replan_limit_reached", node="judge", rounds=rp["count"], reason="재계획 상한까지 조건을 충족하는 후보가 없음")
    return {"evaluation": ev, "decision": decision, "replan": rp, "limit_reached": limit_reached,
            "phase": "enrich" if decision == "enrich" else state.get("phase", "collect")}
