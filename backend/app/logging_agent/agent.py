"""로깅 서브 Agent (F3013, 심화 F3020, Agent설계 12·16절).

1) 수집·저장 (F3013): 이벤트 버스를 구독해 받는 즉시 세션 단위 실행 로그(logs.db)에 발생 순서대로 덧붙인다.
   수집과 저장에는 LLM을 쓰지 않고, 원본 이벤트를 가공·요약하지 않은 채 그대로 남긴다.
2) 이상 징후 판정 (F3020): run_finished를 받으면 저장된 그 실행의 로그를 규칙으로 판정해 run_inspections에 남긴다 (LLM 없음).
3) 원인 진단 (F3020): 판정이 anomaly인 실행에만 LLM으로 진단해 run_diagnoses에 따로 남긴다.
   응답을 늦추지 않도록 백그라운드 스레드에서 처리하고, 진단이 실패해도 판정과 실행 로그는 그대로 남는다.
어느 단계가 실패해도 예외를 밖으로 내보내지 않으므로 대화는 정상 동작한다.
"""
from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any, Callable

from ..data.inspections_repo import InspectionRepository
from ..data.logs_repo import LogRepository
from ..events.bus import EventBus
from ..events.schema import Event
from .diagnosis import diagnose
from .inspector import inspect_run

logger = logging.getLogger(__name__)


class LoggingAgent:
    def __init__(self, repo: LogRepository, inspections: InspectionRepository | None = None,
                 llm_provider: Callable[[], Any] | None = None, replan_threshold: Callable[[], int] = lambda: 3,
                 diagnosis_async: bool = True):
        self.repo, self.inspections = repo, inspections
        self.llm_provider, self.replan_threshold = llm_provider, replan_threshold
        self.diagnosis_async = diagnosis_async
        self.saved = self.failed = self.inspected = self.diagnosis_calls = 0
        self._sid: int | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="diagnosis") if diagnosis_async else None
        self._futures: list[Future] = []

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
        if event.type == "run_finished" and self.inspections is not None:
            try:
                self.inspect(event.session_id, event.run_id)
            except Exception:  # noqa: BLE001
                logger.exception("logging agent failed to inspect run %s", event.run_id)

    # ------------------------------------------------------------------ 판정 (규칙)
    def inspect(self, session_id: str, run_id: str) -> dict[str, Any]:
        detail = self.repo.get_session(session_id, run_id)
        events = detail["runs"][0]["events"] if detail and detail["runs"] else []
        ins = inspect_run(events, self.replan_threshold(), run_id=run_id, session_id=session_id)
        self.inspections.save_inspection(ins)
        self.inspected += 1
        if ins["verdict"] == "anomaly":                    # 이상으로 판정한 실행에만 진단
            if self._executor:
                self._futures.append(self._executor.submit(self._diagnose, ins, events))
            else:
                self._diagnose(ins, events)
        return ins

    # ------------------------------------------------------------------ 진단 (LLM)
    def _diagnose(self, ins: dict[str, Any], events: list[dict[str, Any]]) -> None:
        run_id, session_id = ins["run_id"], ins["session_id"]
        llm = None
        try:
            llm = self.llm_provider() if self.llm_provider else None
        except Exception:  # noqa: BLE001
            llm = None
        if llm is None:
            self.inspections.save_diagnosis(run_id, session_id, "failed", reason="LLM이 설정되지 않음")
            return
        self.diagnosis_calls += 1
        try:
            text = diagnose(llm, ins, events)
            self.inspections.save_diagnosis(run_id, session_id, "done", text=text, model=getattr(llm, "model", None))
        except Exception as e:  # noqa: BLE001 - 진단 실패가 판정과 로그를 지우지 않는다
            logger.warning("diagnosis failed for %s: %s", run_id, type(e).__name__)
            self.inspections.save_diagnosis(run_id, session_id, "failed", reason=f"진단 LLM 호출 실패 ({type(e).__name__})",
                                            model=getattr(llm, "model", None))

    def flush(self, timeout: float = 60) -> None:
        """대기 중인 진단이 끝날 때까지 기다린다 (테스트·검증 스크립트용)."""
        if self._futures:
            wait(self._futures, timeout=timeout)
            self._futures = [f for f in self._futures if not f.done()]
