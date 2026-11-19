"""search_games: IGDB 후보 조회 Tool (F3002, Tool 정의서 4.5 ①).

조건 검색: PC + 게임 유형 + 인원(+장르)으로 후보 게임과 Steam AppID를 확보한다.
이름 검색: 게임 이름으로 한 게임의 최대 인원·게임 모드를 확인한다 (사실 조회).

실측(2026-11-19)으로 정한 처리
- IGDB의 `multiplayer_modes.onlinecoopmax >= N`은 어느 플랫폼 항목이든 맞으면 통과시키므로, 받은 뒤 PC 기준으로 다시 계산한다.
- PC 항목이 없으면 플랫폼 미지정 항목을 쓰고 추정으로 표시한다. 콘솔 값은 쓰지 않는다.
- 본편만 찾는다 (조건 검색 game_type 0,8,9,10 / 이름 검색 game_type 0).
- Steam AppID는 external_games에서 external_game_source = 1인 항목의 uid.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import get_settings
from .base import ErrorCode, ItemStatus, Tool, ToolFailure, ToolMeta
from .genres import GenreKey, igdb_genre_filter
from .http import AuthError, request_json

SOURCE = "IGDB"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
GAMES_URL = "https://api.igdb.com/v4/games"
PC_PLATFORM = 6
STEAM_SOURCE = 1
MODE_ID = {"coop": 3, "multiplayer": 2}
PLAYER_FIELD = {"coop": "onlinecoopmax", "multiplayer": "onlinemax"}
CANDIDATE_GAME_TYPES = "(0,8,9,10)"     # 본편, 리메이크, 리마스터, 확장판
FIELDS = ("fields name,total_rating,total_rating_count,first_release_date,game_type,game_modes.name,genres.name,"
          "multiplayer_modes.platform,multiplayer_modes.onlinecoopmax,multiplayer_modes.onlinemax,"
          "external_games.external_game_source,external_games.uid;")
KST = timezone(timedelta(hours=9))


class SearchGamesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_players: int | None = Field(None, ge=1, le=1000,
                                    description="참여 인원(본인 포함). 조건 검색에서 필수. 최대 인원이 이 값 이상인 후보를 찾는다")
    name: str | None = Field(None, min_length=1, max_length=100,
                             description="게임 이름(공식 영어 제목). 이름 검색에서 필수")
    game_mode: Literal["coop", "multiplayer"] = Field(
        "coop", description="coop: 협동(인원 기준 onlinecoopmax), multiplayer: 멀티플레이(인원 기준 onlinemax)")
    platform: Literal["pc"] = Field("pc", description="PC만 지원")
    genres: list[GenreKey] = Field(default_factory=list, max_length=5, description="장르 키. 하나라도 맞으면 통과")
    exclude_ids: list[int] = Field(default_factory=list, max_length=300, description="이미 본 후보의 igdb_id (재계획 시)")
    limit: int = Field(10, ge=1, le=20, description="받을 후보 수")
    offset: int = Field(0, ge=0, le=500, description="건너뛸 후보 수 (재계획 '다음 페이지 탐색'에서 증가)")

    @model_validator(mode="after")
    def _one_mode(self):
        if (self.min_players is None) == (self.name is None):
            raise ValueError("min_players(조건 검색)와 name(이름 검색) 중 하나만 지정해야 합니다")
        return self


class _TokenCache:
    """Twitch App Access Token. 만료 1분 전이면 새로 받는다."""

    def __init__(self):
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0
        self._client_id: str | None = None

    def get(self, client_id: str, secret: str, timeout: float, force: bool = False) -> str:
        with self._lock:
            if not force and self._token and self._client_id == client_id and time.time() < self._expires_at - 60:
                return self._token
            try:
                # 비밀 값이 URL에 남지 않도록 쿼리가 아닌 본문으로 보낸다
                body = request_json("POST", TOKEN_URL, source="Twitch 인증", timeout=timeout,
                                    data={"client_id": client_id, "client_secret": secret,
                                          "grant_type": "client_credentials"})
            except ToolFailure as f:
                if f.code is ErrorCode.UPSTREAM_ERROR and (f.details or {}).get("http_status") == 400:
                    raise ToolFailure(ErrorCode.AUTH_FAILED, "IGDB 토큰 발급에 실패했습니다. Client ID와 Secret을 확인해 주세요.") from None
                raise
            if not isinstance(body, dict) or "access_token" not in body:
                raise ToolFailure(ErrorCode.AUTH_FAILED, "IGDB 토큰 응답에 access_token이 없습니다.")
            self._token = body["access_token"]
            self._expires_at = time.time() + float(body.get("expires_in", 3600))
            self._client_id = client_id
            return self._token


TOKENS = _TokenCache()


def _pc_players(modes: list[dict], field: str) -> tuple[int | None, str | None]:
    """PC(6) 항목 값 우선, 없으면 플랫폼 미지정 항목 값. 0과 null은 값이 없는 것으로 본다."""
    pc = [m.get(field) for m in modes if m.get("platform") == PC_PLATFORM and m.get(field)]
    if pc:
        return max(pc), "pc"
    unspecified = [m.get(field) for m in modes if m.get("platform") is None and m.get(field)]
    if unspecified:
        return max(unspecified), "unspecified"
    return None, None


def _steam_appids(external: list[dict]) -> list[int]:
    out = []
    for e in external:
        uid = str(e.get("uid") or "")
        if e.get("external_game_source") == STEAM_SOURCE and uid.isdigit() and int(uid) not in out:
            out.append(int(uid))
    return out


def _to_item(g: dict, game_mode: str) -> dict[str, Any]:
    modes = g.get("multiplayer_modes") or []
    coop_max, coop_plat = _pc_players(modes, "onlinecoopmax")
    online_max, online_plat = _pc_players(modes, "onlinemax")
    max_players, platform = (coop_max, coop_plat) if game_mode == "coop" else (online_max, online_plat)
    appids = _steam_appids(g.get("external_games") or [])
    if max_players is None:
        status = ItemStatus.NO_PLAYER_INFO
    elif not appids:
        status = ItemStatus.NO_STEAM_ID
    else:
        status = ItemStatus.OK
    released = g.get("first_release_date")
    return {
        "igdb_id": g.get("id"),
        "name": g.get("name"),
        "genres": [x.get("name") for x in g.get("genres") or [] if x.get("name")],
        "game_modes": [x.get("name") for x in g.get("game_modes") or [] if x.get("name")],
        "max_players": max_players,
        "player_basis": PLAYER_FIELD[game_mode],
        "player_platform": platform,
        "max_coop_players": coop_max,
        "max_online_players": online_max,
        "steam_appid": appids[0] if appids else None,
        "alt_steam_appids": appids[1:],
        "release_year": datetime.fromtimestamp(released, KST).year if isinstance(released, (int, float)) else None,
        "rating": round(g["total_rating"], 1) if isinstance(g.get("total_rating"), (int, float)) else None,
        "rating_count": g.get("total_rating_count"),
        "status": status.value,
    }


def _clean_name(name: str) -> str:
    return " ".join(name.replace('"', " ").replace("\\", " ").split())


def _norm(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


class SearchGamesTool(Tool):
    name = "search_games"
    description = ("할 게임이 정해지지 않아 인원·게임 유형·장르 조건으로 후보 게임을 찾아야 할 때(min_players 사용), "
                   "또는 사용자가 특정 게임 이름을 대며 최대 인원·게임 모드를 물을 때(name 사용). "
                   "다음 Tool에 넘길 Steam AppID를 준다.")
    category = "external_api"
    source = SOURCE
    requirement = "F3002"
    input_model = SearchGamesInput
    criteria_fields = ("game_mode", "platform")

    def missing_config(self) -> list[str]:
        s = get_settings()
        return [n for n, v in (("IGDB_CLIENT_ID", s.igdb_client_id), ("IGDB_CLIENT_SECRET", s.igdb_client_secret)) if not v]

    def _execute(self, params: SearchGamesInput, meta: ToolMeta) -> dict[str, Any]:
        missing = self.missing_config()
        if missing:
            raise ToolFailure(ErrorCode.MISSING_API_KEY, f"IGDB 키가 설정되지 않았습니다: {', '.join(missing)}",
                              {"missing": missing})
        if params.name is not None:
            return self._by_name(params, meta)
        return self._by_condition(params, meta)

    # ------------------------------------------------------------------ 조건 검색
    def _by_condition(self, p: SearchGamesInput, meta: ToolMeta) -> dict[str, Any]:
        field = PLAYER_FIELD[p.game_mode]
        where = [f"platforms = ({PC_PLATFORM})", f"game_modes = ({MODE_ID[p.game_mode]})",
                 f"game_type = {CANDIDATE_GAME_TYPES}", f"multiplayer_modes.{field} >= {p.min_players}"]
        genre_filter = igdb_genre_filter(list(p.genres))
        if genre_filter:
            where.append(genre_filter)
        if p.exclude_ids:
            where.append(f"id != ({','.join(str(i) for i in p.exclude_ids)})")
        query = f"{FIELDS} where {' & '.join(where)}; sort total_rating_count desc; limit {p.limit}; offset {p.offset};"
        raw = self._query(query)
        meta.actual.update({"player_basis": field, "player_platform_rule": "PC 항목 우선, 없으면 플랫폼 미지정 항목(추정)"})
        if not raw:
            raise ToolFailure(ErrorCode.NO_RESULT, "조건에 맞는 게임이 없습니다.", {"offset": p.offset})
        items = [_to_item(g, p.game_mode) for g in raw]
        self._mark_estimated(items, meta)
        return {"items": items, "next_offset": p.offset + len(raw)}

    # ------------------------------------------------------------------ 이름 검색
    def _by_name(self, p: SearchGamesInput, meta: ToolMeta) -> dict[str, Any]:
        name = _clean_name(p.name or "")
        if not name:
            raise ToolFailure(ErrorCode.INVALID_INPUT, "게임 이름이 비어 있습니다.")
        raw = self._query(f'search "{name}"; {FIELDS} where game_type = 0; limit 10;')
        if not raw:
            raise ToolFailure(ErrorCode.NO_RESULT, f"'{name}'와 일치하는 게임을 찾지 못했습니다.")
        exact = [g for g in raw if _norm(g.get("name") or "") == _norm(name)]
        if len(exact) == 1:
            chosen = exact[0]
        elif len(exact) == 0 and len(raw) == 1:
            chosen = raw[0]
            meta.estimated = True
            meta.notes.append(f"이름이 정확히 같은 게임이 없어 가장 가까운 '{chosen.get('name')}'로 답합니다.")
        else:
            pool = exact or raw
            candidates = [self._label(g) for g in pool[:5]]
            raise ToolFailure(ErrorCode.AMBIGUOUS, "어떤 게임인지 정확히 알려 주세요: " + ", ".join(candidates),
                              {"candidates": candidates})
        items = [_to_item(chosen, p.game_mode)]
        self._mark_estimated(items, meta)
        return {"items": items, "next_offset": None}

    # ------------------------------------------------------------------ 공통
    def _query(self, body: str) -> list[dict]:
        s = get_settings()
        token = TOKENS.get(s.igdb_client_id, s.igdb_client_secret, s.tool_timeout_sec)
        for attempt in (1, 2):
            headers = {"Client-ID": s.igdb_client_id, "Authorization": f"Bearer {token}", "Accept": "application/json"}
            try:
                result = request_json("POST", GAMES_URL, source=SOURCE, timeout=s.tool_timeout_sec,
                                      headers=headers, data=body.encode("utf-8"))
            except AuthError:
                if attempt == 1:   # 토큰 만료 가능성: 1회 재발급
                    token = TOKENS.get(s.igdb_client_id, s.igdb_client_secret, s.tool_timeout_sec, force=True)
                    continue
                raise ToolFailure(ErrorCode.AUTH_FAILED, "IGDB 인증에 실패했습니다. Client ID와 Secret을 확인해 주세요.") from None
            if not isinstance(result, list):
                raise ToolFailure(ErrorCode.UPSTREAM_ERROR, "IGDB 응답 형식이 예상과 다릅니다.")
            return result
        return []  # pragma: no cover

    @staticmethod
    def _label(g: dict) -> str:
        released = g.get("first_release_date")
        year = datetime.fromtimestamp(released, KST).year if isinstance(released, (int, float)) else None
        return f"{g.get('name')} ({year})" if year else str(g.get("name"))

    @staticmethod
    def _mark_estimated(items: list[dict], meta: ToolMeta) -> None:
        guessed = [i["name"] for i in items if i["player_platform"] == "unspecified"]
        if guessed:
            meta.estimated = True
            meta.notes.append("PC 항목이 없어 플랫폼 미지정 인원 값을 쓴 게임: " + ", ".join(guessed[:5]))
