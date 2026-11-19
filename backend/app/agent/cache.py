"""세션 캐시 (Agent설계 6·10절). 대화 맥락(Memory)과 별개로, Tool 결과 요약을 30분 동안 재사용한다.

- search:  search_games 인자 묶음 → 결과 data
- details: Steam AppID → get_game_details 항목 (OK, NO_PRICE만 저장. 일시 오류는 저장하지 않음)
- deals:   Steam AppID → get_deal_info 항목 (OK, NO_DEAL만 저장)
"""
from __future__ import annotations

import threading
import time
from typing import Any


class SessionCache:
    def __init__(self, ttl_sec: int):
        self.ttl = ttl_sec
        self._lock = threading.Lock()
        self._data: dict[tuple[str, str, str], tuple[float, Any]] = {}

    def get(self, session_id: str, ns: str, key: str) -> Any | None:
        with self._lock:
            hit = self._data.get((session_id, ns, key))
            if not hit:
                return None
            if time.time() - hit[0] > self.ttl:
                self._data.pop((session_id, ns, key), None)
                return None
            return hit[1]

    def put(self, session_id: str, ns: str, key: str, value: Any) -> None:
        with self._lock:
            self._data[(session_id, ns, key)] = (time.time(), value)

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            for k in [k for k in self._data if k[0] == session_id]:
                self._data.pop(k, None)
