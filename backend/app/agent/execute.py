"""Tool 호출과 결과 통합 노드 (F3007, Agent설계 6절).

- 현재 단계(collect/enrich)의 계획 단계를 순서대로 실행한다.
- 입력은 input_from 규칙으로 앞 Tool 출력에서 채운다. 채울 값이 없으면 호출하지 않는다.
- 세션 캐시를 먼저 확인해 이미 조회한 결과는 다시 부르지 않는다 (F3009 재사용).
- 실패는 사유를 남기고 다음 단계로 진행한다. MISSING_API_KEY, AUTH_FAILED는 치명적 실패로 남은 단계를 건너뛴다.
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Any

from ..tools.base import ToolResult
from .state import AgentState, RunContext

FATAL = {"MISSING_API_KEY", "AUTH_FAILED"}
CACHEABLE_DETAIL = {"OK", "NO_PRICE"}
CACHEABLE_DEAL = {"OK", "NO_DEAL"}
DETAILS_BATCH, DEALS_BATCH = 10, 5


def call_tool(ctx: RunContext, step: dict, args: dict, records: list[dict], round_: int,
              purpose: str | None = None) -> ToolResult:
    payload = {"step_id": step["step_id"], "tool": step["tool"], "args": args, "phase": step["phase"], "round": round_}
    if purpose:
        payload["purpose"] = purpose
    ctx.pub.emit("tool_called", node="execute", **payload)
    ctx.stats["tool_calls"] += 1
    res = ctx.registry.run(step["tool"], args)
    items = (res.data or {}).get("items") or []
    counts = dict(Counter(i.get("status", "?") for i in items))
    ctx.pub.emit("tool_returned", node="execute", step_id=step["step_id"], tool=step["tool"], ok=res.ok,
                 error_code=res.error.code.value if res.error else None, item_status_counts=counts,
                 estimated=res.meta.estimated, elapsed_ms=res.meta.elapsed_ms,
                 notes=res.meta.notes[:3], defaults_applied=res.meta.defaults_applied)
    records.append({"step_id": step["step_id"], "tool": step["tool"], "source": res.meta.source, "ok": res.ok,
                    "error_code": res.error.code.value if res.error else None, "elapsed_ms": res.meta.elapsed_ms,
                    "cached": False, "items": len(items)})
    return res


def _cache_hit(ctx: RunContext, step: dict, keys: list, records: list[dict]) -> None:
    ctx.stats["cache_hits"] += len(keys)
    ctx.pub.emit("tool_cache_hit", node="execute", step_id=step["step_id"], tool=step["tool"], keys=keys)
    records.append({"step_id": step["step_id"], "tool": step["tool"], "source": "cache", "ok": True,
                    "error_code": None, "elapsed_ms": 0, "cached": True, "items": len(keys)})


def execute(state: AgentState, ctx: RunContext) -> dict[str, Any]:
    if state.get("failure"):
        return {}
    phase = state.get("phase", "collect")
    intent, cond = state["intent"], state["conditions"]
    party = cond.get("party_size") or 0
    rp = dict(state.get("replan") or {})
    round_ = rp.get("count", 0)
    candidates = list(state.get("candidates") or [])
    round_items = list(state.get("round_items") or [])
    details = dict(state.get("details") or {})
    deals = dict(state.get("deals") or {})
    records = list(state.get("tool_calls") or [])
    errors = list(state.get("errors") or [])
    fatal = state.get("fatal")
    search_status = state.get("search_status")
    ambiguous = list(state.get("ambiguous") or [])
    deals_error = state.get("deals_error")
    sid = ctx.session_id

    for step in state["plan"]["steps"]:
        if step["phase"] != phase:
            continue
        tool = step["tool"]
        if fatal:
            ctx.pub.emit("tool_skipped", node="execute", step_id=step["step_id"], tool=tool, reason="치명적 실패로 남은 단계를 건너뜀")
            continue

        if tool == "search_games":
            args = step["args"]
            key = json.dumps(args, sort_keys=True, ensure_ascii=False)
            cached = ctx.cache.get(sid, "search", key)
            if cached is not None:
                _cache_hit(ctx, step, [key], records)
                data = cached
            else:
                res = call_tool(ctx, step, args, records, round_)
                if not res.ok:
                    code = res.error.code.value
                    errors.append({"tool": tool, "code": code, "message": res.error.message})
                    if code in FATAL:
                        fatal = {"tool": tool, "code": code, "message": res.error.message,
                                 "missing": (res.error.details or {}).get("missing", [])}
                    elif code == "NO_RESULT":
                        search_status, round_items = "no_result", []
                        # 결과가 없어도 다음 페이지 오프셋을 넘긴다. 넘기지 않으면 다음 재계획이 같은 입력으로 다시 부른다
                        # (심화 F3020 이상 징후 판단이 R3에서 찾아낸 반복 호출 결함)
                        rp["next_offset"] = args.get("offset", 0) + args.get("limit", 10)
                    elif code == "AMBIGUOUS":
                        search_status = "ambiguous"
                        ambiguous = (res.error.details or {}).get("candidates", [])
                    else:
                        search_status = "failed"
                    continue
                data = res.data
                ctx.cache.put(sid, "search", key, data)
            round_items = data["items"]
            known = {c["igdb_id"] for c in candidates}
            candidates += [i for i in round_items if i["igdb_id"] not in known]
            rp["seen_ids"] = list(dict.fromkeys((rp.get("seen_ids") or []) + [i["igdb_id"] for i in round_items]))
            rp["next_offset"] = data.get("next_offset")
            search_status = "ok"

        elif tool == "get_game_details":
            if intent == "fact_query":
                appids = [i["steam_appid"] for i in round_items[:1] if i.get("steam_appid")]
            else:
                appids = [i["steam_appid"] for i in round_items
                          if i["status"] == "OK" and (i.get("max_players") or 0) >= party]
            appids = list(dict.fromkeys(appids))
            if not appids:
                ctx.pub.emit("tool_skipped", node="execute", step_id=step["step_id"], tool=tool,
                             reason="가격을 조회할 후보가 없음 (인원 조건을 만족하는 Steam 게임 없음)")
                continue
            _fetch_details(ctx, step, appids, details, records, errors, round_)
            # 첫 AppID가 NO_PRICE면 다른 Steam AppID로 1회 더 조회한다 (같은 계획 단계)
            alt_map = {}
            for i in round_items:
                d = details.get(str(i.get("steam_appid")))
                if i.get("steam_appid") in appids and d and d.get("status") == "NO_PRICE" and i.get("alt_steam_appids"):
                    alt_map[i["alt_steam_appids"][0]] = i
            if alt_map:
                _fetch_details(ctx, step, list(alt_map), details, records, errors, round_, purpose="alt_appid")
                for alt, item in alt_map.items():
                    if details.get(str(alt), {}).get("status") == "OK":
                        for c in candidates + round_items:
                            if c["igdb_id"] == item["igdb_id"]:
                                c["steam_appid"], c["alt_used"] = alt, True

        elif tool == "get_deal_info":
            passed = (state.get("evaluation") or {}).get("passed") or []
            appids = [p["steam_appid"] for p in passed[:3]]
            if not appids:
                ctx.pub.emit("tool_skipped", node="execute", step_id=step["step_id"], tool=tool, reason="추천 후보가 없음")
                continue
            hit = [a for a in appids if ctx.cache.get(sid, "deals", str(a)) is not None]
            for a in hit:
                deals[str(a)] = ctx.cache.get(sid, "deals", str(a))
            if hit:
                _cache_hit(ctx, step, hit, records)
            todo = [a for a in appids if a not in hit]
            if todo:
                res = call_tool(ctx, step, {"steam_appids": todo[:DEALS_BATCH]}, records, round_)
                if res.ok:
                    for it in res.data["items"]:
                        deals[str(it["steam_appid"])] = it
                        if it["status"] in CACHEABLE_DEAL:
                            ctx.cache.put(sid, "deals", str(it["steam_appid"]), it)
                else:
                    deals_error = res.error.code.value
                    errors.append({"tool": tool, "code": deals_error, "message": res.error.message})

    return {"candidates": candidates, "round_items": round_items, "details": details, "deals": deals,
            "tool_calls": records, "errors": errors, "fatal": fatal, "search_status": search_status,
            "ambiguous": ambiguous, "deals_error": deals_error, "replan": rp}


def _fetch_details(ctx: RunContext, step: dict, appids: list[int], details: dict, records: list[dict],
                   errors: list[dict], round_: int, purpose: str | None = None) -> None:
    sid = ctx.session_id
    hit = []
    for a in appids:
        c = ctx.cache.get(sid, "details", str(a))
        if c is not None:
            details[str(a)] = c
            hit.append(a)
    if hit:
        _cache_hit(ctx, step, hit, records)
    todo = [a for a in appids if a not in hit]
    for i in range(0, len(todo), DETAILS_BATCH):
        chunk = todo[i:i + DETAILS_BATCH]
        res = call_tool(ctx, step, {"steam_appids": chunk}, records, round_, purpose=purpose)
        if not res.ok:
            errors.append({"tool": step["tool"], "code": res.error.code.value, "message": res.error.message})
            for a in chunk:
                details[str(a)] = {"steam_appid": a, "status": "DETAILS_FAILED", "status_reason": res.error.message}
            continue
        for it in res.data["items"]:
            it = {**it, "checked_at": res.data.get("checked_at")}
            details[str(it["steam_appid"])] = it
            if it["status"] in CACHEABLE_DETAIL:
                ctx.cache.put(sid, "details", str(it["steam_appid"]), it)
