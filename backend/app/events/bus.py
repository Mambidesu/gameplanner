"""이벤트 버스 (F3012).

발행자(메인 Agent)는 publish만 하고 누가 구독하는지 모른다. 구독자가 없어도 그대로 동작한다.
구독자 예외는 버스가 잡아 서버 로그에만 남기므로 대화는 멈추지 않는다.
"""
from __future__ import annotations

import itertools
import logging
import threading
from typing import Any, Callable

from .schema import Event

logger = logging.getLogger(__name__)
Subscriber = Callable[[Event], None]


class EventBus:
    def __init__(self):
        self._lock = threading.Lock()
        self._subs: dict[int, Subscriber] = {}
        self._ids = itertools.count(1)

    def subscribe(self, fn: Subscriber) -> int:
        with self._lock:
            sid = next(self._ids)
            self._subs[sid] = fn
            return sid

    def unsubscribe(self, sid: int) -> None:
        with self._lock:
            self._subs.pop(sid, None)

    def subscriber_count(self) -> int:
        return len(self._subs)

    def publish(self, event: Event) -> None:
        with self._lock:
            subs = list(self._subs.values())
        for fn in subs:
            try:
                fn(event)
            except Exception:  # noqa: BLE001 - 구독자 실패가 발행자를 멈추지 않게 한다
                logger.exception("event subscriber failed (%s)", event.type)


class EventPublisher:
    """실행(run) 하나의 이벤트를 발행한다. seq는 실행 안에서 1부터 증가한다."""

    def __init__(self, bus: EventBus, session_id: str, run_id: str):
        self.bus, self.session_id, self.run_id = bus, session_id, run_id
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def emit(self, type_: str, node: str | None = None, **payload: Any) -> Event:
        with self._lock:
            seq = next(self._seq)
        event = Event(session_id=self.session_id, run_id=self.run_id, seq=seq, type=type_, node=node, payload=payload)
        self.bus.publish(event)
        return event


class TraceCollector:
    """API 계층이 요청마다 붙이는 구독자. 그 실행의 이벤트만 모아 응답의 trace로 돌려준다."""

    def __init__(self, bus: EventBus, run_id: str):
        self.bus, self.run_id = bus, run_id
        self.events: list[Event] = []
        self._sid: int | None = None

    def __enter__(self) -> "TraceCollector":
        self._sid = self.bus.subscribe(self._on_event)
        return self

    def __exit__(self, *exc) -> None:
        if self._sid is not None:
            self.bus.unsubscribe(self._sid)

    def _on_event(self, e: Event) -> None:
        if e.run_id == self.run_id:
            self.events.append(e)
