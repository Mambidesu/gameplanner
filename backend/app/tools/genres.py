"""장르 키 → IGDB 장르·테마 id (Agent설계 4.2절).

id는 2026-11-19 IGDB `genres`, `themes` 엔드포인트 응답으로 확인했다.
의도 분석의 LLM 출력도 이 키로 제한한다.
"""
from __future__ import annotations

from typing import Literal

GENRE_MAP: dict[str, tuple[Literal["genres", "themes"], tuple[int, ...]]] = {
    "슈팅": ("genres", (5,)),
    "RPG": ("genres", (12,)),
    "전략": ("genres", (11, 15, 16)),
    "어드벤처": ("genres", (31,)),
    "시뮬레이션": ("genres", (13,)),
    "퍼즐": ("genres", (9,)),
    "플랫포머": ("genres", (8,)),
    "카드·보드": ("genres", (35,)),
    "MOBA": ("genres", (36,)),
    "레이싱": ("genres", (10,)),
    "스포츠": ("genres", (14,)),
    "격투": ("genres", (4,)),
    "인디": ("genres", (32,)),
    "액션": ("themes", (1,)),
    "생존": ("themes", (21,)),
    "공포": ("themes", (19,)),
    "샌드박스": ("themes", (33,)),
    "오픈월드": ("themes", (38,)),
    "파티": ("themes", (40,)),
}

GENRE_KEYS: tuple[str, ...] = tuple(GENRE_MAP)
GenreKey = Literal[GENRE_KEYS]  # type: ignore[valid-type]


def igdb_genre_filter(keys: list[str]) -> str | None:
    """여러 장르는 하나라도 맞으면 통과(OR)하는 IGDB where 조각을 만든다."""
    genre_ids = sorted({i for k in keys if GENRE_MAP[k][0] == "genres" for i in GENRE_MAP[k][1]})
    theme_ids = sorted({i for k in keys if GENRE_MAP[k][0] == "themes" for i in GENRE_MAP[k][1]})
    parts = []
    if genre_ids:
        parts.append(f"genres = ({','.join(map(str, genre_ids))})")
    if theme_ids:
        parts.append(f"themes = ({','.join(map(str, theme_ids))})")
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else "(" + " | ".join(parts) + ")"
