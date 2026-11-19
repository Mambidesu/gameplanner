"""get_deal_info: CheapShark 보조 정보 검색 Tool (F3004, Tool 정의서 4.5 ③).

Steam AppID로만 CheapShark 게임을 찾으므로 다른 게임과 임의로 묶지 않는다.
1) games?steamAppID= 로 gameID를 찾고  2) games?ids= 로 할인 목록과 역대 최저가를 한 번에 받는다.
이용 조건(2026-11-19 확인): 식별 가능한 User-Agent 필수, 할인 링크는 CheapShark 리다이렉트 링크 사용,
429면 Retry-After 동안 차단, 가격은 USD. USD 값은 참고 표시용이며 예산 판단에 쓰지 않는다.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config import get_settings
from .base import ErrorCode, ItemStatus, Tool, ToolFailure, ToolMeta
from .http import request_json

SOURCE = "CheapShark"
BASE = "https://www.cheapshark.com/api/1.0"
REDIRECT = "https://www.cheapshark.com/redirect?dealID="
KST = timezone(timedelta(hours=9))
STORES_TTL_SEC = 24 * 3600
TRANSPORT_STATUSES = {ItemStatus.TIMEOUT.value, ItemStatus.RATE_LIMITED.value, ItemStatus.UPSTREAM_ERROR.value}


class DealInfoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steam_appids: list[int] = Field(min_length=1, max_length=5,
                                    description="판단을 통과한 추천 후보의 Steam AppID. 최대 5개")

    @field_validator("steam_appids")
    @classmethod
    def _positive_unique(cls, v: list[int]) -> list[int]:
        if any(a <= 0 for a in v):
            raise ValueError("Steam AppID는 양의 정수여야 합니다")
        return list(dict.fromkeys(v))


class _StoreNames:
    """storeID → 스토어 이름. 하루 한 번만 받는다 (CheapShark 과다 호출 자제)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._names: dict[str, str] = {}
        self._fetched_at = 0.0

    def get(self, headers: dict, timeout: float) -> dict[str, str]:
        with self._lock:
            if self._names and time.time() - self._fetched_at < STORES_TTL_SEC:
                return self._names
            try:
                body = request_json("GET", f"{BASE}/stores", source=SOURCE, timeout=timeout, headers=headers)
                self._names = {str(s["storeID"]): s.get("storeName", "") for s in body if isinstance(s, dict)}
                self._fetched_at = time.time()
            except (ToolFailure, KeyError, TypeError):
                pass   # 스토어 이름은 보조 정보라 실패해도 storeID로 표시
            return self._names


STORES = _StoreNames()


def _to_float(v: Any) -> float | None:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


class GetDealInfoTool(Tool):
    name = "get_deal_info"
    description = ("게임을 추천할 때, 판단을 통과한 최종 추천 후보에 다른 스토어 할인가·역대 최저가·구매 링크를 "
                   "함께 보여 줘야 할 때. 추천 후보의 Steam AppID가 필요하다.")
    category = "external_api"
    source = SOURCE
    requirement = "F3004"
    input_model = DealInfoInput

    def _execute(self, params: DealInfoInput, meta: ToolMeta) -> dict[str, Any]:
        s = get_settings()
        headers = {"User-Agent": s.cheapshark_user_agent}
        timeout = s.tool_timeout_sec

        failures: list[ToolFailure] = []

        def lookup(appid: int) -> tuple[int, str | None, dict | None]:
            try:
                body = request_json("GET", f"{BASE}/games", source=SOURCE, timeout=timeout, headers=headers,
                                    params={"steamAppID": appid})
            except ToolFailure as f:
                failures.append(f)
                status = f.code.value if f.code.value in TRANSPORT_STATUSES else ItemStatus.UPSTREAM_ERROR.value
                return appid, None, {"steam_appid": appid, "status": status, "status_reason": f.message}
            if not isinstance(body, list):
                return appid, None, {"steam_appid": appid, "status": ItemStatus.UPSTREAM_ERROR.value,
                                     "status_reason": "응답 형식 오류"}
            if not body:
                return appid, None, {"steam_appid": appid, "status": ItemStatus.NO_DEAL.value,
                                     "status_reason": "CheapShark에 등록되지 않은 게임"}
            return appid, str(body[0].get("gameID")), None

        with ThreadPoolExecutor(max_workers=min(3, len(params.steam_appids))) as pool:
            looked = list(pool.map(lookup, params.steam_appids))

        results: dict[int, dict] = {a: item for a, _, item in looked if item is not None}
        game_ids = {gid: a for a, gid, item in looked if gid}
        if game_ids:
            try:
                body = request_json("GET", f"{BASE}/games", source=SOURCE, timeout=timeout, headers=headers,
                                    params={"ids": ",".join(game_ids)})
                if not isinstance(body, dict):
                    raise ToolFailure(ErrorCode.UPSTREAM_ERROR, "CheapShark 응답 형식이 예상과 다릅니다.")
                stores = STORES.get(headers, timeout)
                for gid, appid in game_ids.items():
                    results[appid] = self._to_item(appid, body.get(gid), stores)
            except ToolFailure as f:
                failures.append(f)
                status = f.code.value if f.code.value in TRANSPORT_STATUSES else ItemStatus.UPSTREAM_ERROR.value
                for appid in game_ids.values():
                    results[appid] = {"steam_appid": appid, "status": status, "status_reason": f.message}

        items = [results[a] for a in params.steam_appids]
        failed = [i for i in items if i["status"] in TRANSPORT_STATUSES]
        if len(failed) == len(items):   # 전부 일시 오류면 Tool 전체 실패 (첫 실패의 코드와 세부 정보를 그대로)
            first = failures[0] if failures else None
            raise ToolFailure(ErrorCode(failed[0]["status"]), first.message if first else "CheapShark 조회에 실패했습니다.",
                              first.details if first else None)
        meta.notes.append("가격은 USD 기준 참고 정보이며 예산 판단에는 쓰지 않습니다.")
        return {"items": items}

    @staticmethod
    def _to_item(appid: int, g: dict | None, stores: dict[str, str]) -> dict[str, Any]:
        if not g:
            return {"steam_appid": appid, "status": ItemStatus.NO_DEAL.value, "status_reason": "할인 정보 없음"}
        deals = [d for d in g.get("deals") or [] if _to_float(d.get("price")) is not None]
        best = min(deals, key=lambda d: _to_float(d["price"])) if deals else None
        ever = g.get("cheapestPriceEver") or {}
        ever_date = None
        if isinstance(ever.get("date"), (int, float)):
            ever_date = datetime.fromtimestamp(ever["date"], KST).date().isoformat()
        return {
            "steam_appid": appid,
            "title": (g.get("info") or {}).get("title"),
            "cheapest_now_usd": _to_float(best["price"]) if best else None,
            "retail_usd": _to_float(best.get("retailPrice")) if best else None,
            "savings_pct": round(float(best.get("savings") or 0)) if best else None,
            "cheapest_store": (stores.get(str(best.get("storeID"))) or f"store {best.get('storeID')}") if best else None,
            "deal_url": f"{REDIRECT}{best['dealID']}" if best and best.get("dealID") else None,
            "cheapest_ever_usd": _to_float(ever.get("price")),
            "cheapest_ever_date": ever_date,
            "deals_count": len(deals),
            "status": ItemStatus.OK.value if best else ItemStatus.NO_DEAL.value,
        }
