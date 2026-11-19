"""get_game_details: Steam Store 상세정보 조회 Tool (F3003, Tool 정의서 4.5 ②).

AppID마다 단건 상세(appdetails, cc=kr, l=korean)를 조회한다.
실측(2026-11-19): 여러 AppID 묶음 조회는 filters=price_overview일 때만 되고, 그때 무료 게임이 data=[]로 와서
판매하지 않는 게임과 구분할 수 없다. 그래서 단건 조회를 동시에 4건까지 병렬로 보낸다.
판단에 쓰는 값: 무료 여부, 원화 가격, 할인율 / 사용자에게 보여 줄 값: 장르, 이용 연령, 이미지, 상점 링크.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config import get_settings
from .base import ErrorCode, ItemStatus, Tool, ToolFailure, ToolMeta
from .http import request_json

SOURCE = "Steam Store"
URL = "https://store.steampowered.com/api/appdetails"
ONLINE_COOP_CATEGORY = 38
MAX_WORKERS = 4
KST = timezone(timedelta(hours=9))
TRANSPORT_STATUSES = {ItemStatus.TIMEOUT.value, ItemStatus.RATE_LIMITED.value, ItemStatus.UPSTREAM_ERROR.value}


class GameDetailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steam_appids: list[int] = Field(min_length=1, max_length=10,
                                    description="Steam AppID 목록 (search_games 결과의 steam_appid). 최대 10개")

    @field_validator("steam_appids")
    @classmethod
    def _positive_unique(cls, v: list[int]) -> list[int]:
        if any(a <= 0 for a in v):
            raise ValueError("Steam AppID는 양의 정수여야 합니다")
        return list(dict.fromkeys(v))


def _age(value: Any) -> int:
    m = re.search(r"\d+", str(value or "0"))
    return int(m.group()) if m else 0


def _parse(appid: int, body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or str(appid) not in body:
        return {"steam_appid": appid, "status": ItemStatus.UPSTREAM_ERROR.value, "status_reason": "응답 형식 오류"}
    entry = body[str(appid)] or {}
    if not entry.get("success"):
        return {"steam_appid": appid, "status": ItemStatus.NO_PRICE.value, "status_reason": "Steam에서 찾을 수 없음"}
    d = entry.get("data") or {}
    common = {
        "steam_appid": appid,
        "name": d.get("name"),
        "genres": [g.get("description") for g in d.get("genres") or [] if g.get("description")],
        "required_age": _age(d.get("required_age")),
        "has_online_coop": any(c.get("id") == ONLINE_COOP_CATEGORY for c in d.get("categories") or []),
        "header_image": d.get("header_image"),
        "store_url": f"https://store.steampowered.com/app/{appid}",
    }
    if d.get("is_free"):
        return {**common, "is_free": True, "currency": "KRW", "initial_krw": 0, "final_krw": 0, "discount_pct": 0,
                "status": ItemStatus.OK.value}
    po = d.get("price_overview")
    if not po or po.get("currency") != "KRW" or not isinstance(po.get("final"), int):
        coming = bool((d.get("release_date") or {}).get("coming_soon"))
        return {**common, "is_free": False, "status": ItemStatus.NO_PRICE.value,
                "status_reason": "출시 예정" if coming else "한국 판매 가격 없음"}
    return {**common, "is_free": False, "currency": "KRW", "initial_krw": po.get("initial", po["final"]) // 100,
            "final_krw": po["final"] // 100, "discount_pct": int(po.get("discount_percent") or 0),
            "status": ItemStatus.OK.value}


class GetGameDetailsTool(Tool):
    name = "get_game_details"
    description = ("후보 게임의 현재 한국 원화 가격·무료 여부·할인율로 예산과 비교해야 할 때, "
                   "또는 사용자가 특정 게임의 가격을 물을 때. search_games가 준 Steam AppID가 필요하다.")
    category = "external_api"
    source = SOURCE
    requirement = "F3003"
    input_model = GameDetailsInput

    def _execute(self, params: GameDetailsInput, meta: ToolMeta) -> dict[str, Any]:
        timeout = get_settings().tool_timeout_sec

        def one(appid: int) -> tuple[dict[str, Any], ToolFailure | None]:
            try:
                body = request_json("GET", URL, source=SOURCE, timeout=timeout,
                                    params={"appids": appid, "cc": "kr", "l": "korean"})
            except ToolFailure as f:
                status = f.code.value if f.code.value in TRANSPORT_STATUSES else ItemStatus.UPSTREAM_ERROR.value
                return {"steam_appid": appid, "status": status, "status_reason": f.message}, f
            return _parse(appid, body), None

        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(params.steam_appids))) as pool:
            pairs = list(pool.map(one, params.steam_appids))
        items = [item for item, _ in pairs]

        failed = [i for i in items if i["status"] in TRANSPORT_STATUSES]
        if len(failed) == len(items):   # 전부 일시 오류면 Tool 전체 실패 (첫 실패의 코드와 세부 정보를 그대로)
            first = next((f for _, f in pairs if f is not None), None)
            if first is not None:
                raise ToolFailure(ErrorCode(failed[0]["status"]), first.message, first.details)
            raise ToolFailure(ErrorCode.UPSTREAM_ERROR, "Steam Store 응답 형식을 해석하지 못했습니다.")
        if failed:
            meta.notes.append(f"{len(failed)}개 게임의 가격 조회에 실패했습니다.")
        return {"items": items, "checked_at": datetime.now(KST).isoformat(timespec="seconds")}
