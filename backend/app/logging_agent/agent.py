"""로깅 서브 Agent (F3013, Agent설계 12절).

이벤트 버스를 구독해 받는 즉시 세션 단위 실행 로그(logs.db)에 발생 순서대로 덧붙인다.
수집과 저장에는 LLM을 쓰지 않고, 원본 이벤트를 가공·요약하지 않은 채 그대로 남긴다.
저장에 실패해도 예외를 밖으로 내보내지 않으므로 대화는 정상 동작한다.
(심화 F3020 이상 징후 판단은 이 Agent에 추가한다.)
"""
from __future__ import annotations

import logging

from ..data.logs_repo import LogRepository
from ..events.bus import EventBus
from ..events.schema import Event

logger = logging.getLogger(__name__)


class LoggingAgent:
    def __init__(self, repo: LogRepository):
        self.repo = repo
        self.saved = 0
        self.failed = 0
        self._sid: int | None = None

    def attach(self, bus: EventBus) -> None:
        if self._sid is None:
            self._sid = bus.subscribe(self.on_event)

    def detach(self, bus: EventBus) -> None:
        if self._sid is not None:
            bus.unsubscribe(self._sid)
            self._sid = None

    @property
    def attached(self) -> bool:
        return self._sid is not None

    def on_event(self, event: Event) -> None:
        try:
            self.repo.append(event)
            self.saved += 1
        except Exception:  # noqa: BLE001 - 저장 실패가 대화를 막지 않게 한다
            self.failed += 1
            logger.exception("logging agent failed to store event %s", event.type)
