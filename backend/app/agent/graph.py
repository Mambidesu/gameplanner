"""메인 Agent 그래프와 실행기 (Agent설계 2절).

analyze → plan → execute → judge → respond. judge에서 재계획이면 plan으로, 보조 정보 단계가 남았으면 execute로 돌아간다.
각 노드의 진입·종료는 이벤트로 발행하고, 노드 안의 예외는 잡아서 응답 단계로 보낸다 (NF3003).
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..config import Settings, get_settings
from ..data.sessions_repo import SessionMemoryRepository
from ..events.bus import EventBus, EventPublisher, TraceCollector
from ..events.schema import summarize_event
from ..services.plans import PlanService
from ..tools.registry import ToolRegistry
from .analyze import analyze
from .cache import SessionCache
from .execute import execute
from .judge import judge
from .llm import LLMClient, LLMNotConfigured, OpenAILLM
from .plan import plan
from .respond import empty_reply, respond
from .state import AgentState, RunContext

logger = logging.getLogger(__name__)
KST = timezone(timedelta(hours=9))
NodeFn = Callable[[AgentState, RunContext], dict]


def _summary(name: str, update: dict) -> dict[str, Any]:
    if name == "analyze":   # F3012: 의도 분석 종료 이벤트에 분류한 의도와 이유를 함께 싣는다
        return {"intent": update.get("intent"), "intent_reason": update.get("intent_reason"), "route": update.get("route")}
    if name == "plan":
        p = update.get("plan") or {}
        return {"round": p.get("round"), "source": p.get("source"), "tools": [s["tool"] for s in p.get("steps", [])]}
    if name == "execute":
        return {"candidates": len(update.get("candidates") or []), "details": len(update.get("details") or {}),
                "fatal": (update.get("fatal") or {}).get("code"), "search_status": update.get("search_status")}
    if name == "judge":
        ev = update.get("evaluation") or {}
        return {"decision": update.get("decision"), "passed": len(ev.get("passed") or [])}
    if name == "respond":
        return {"kind": (update.get("reply") or {}).get("kind"), "status": update.get("status")}
    return {}


def node(name: str, fn: NodeFn):
    def wrapper(state: AgentState, runtime: Runtime[RunContext]) -> dict:
        ctx = runtime.context
        rnd = (state.get("replan") or {}).get("count", 0)
        ctx.pub.emit("node_entered", node=name, round=rnd)
        started = time.perf_counter()
        try:
            update = fn(state, ctx) or {}
        except Exception:  # noqa: BLE001 - 노드 예외도 응답 단계로 보낸다
            logger.exception("node %s failed", name)
            ctx.pub.emit("error", node=name, where=name, code="INTERNAL_ERROR", message="처리 중 오류가 발생했습니다.")
            update = {"failure": {"code": "INTERNAL_ERROR", "node": name}, "route": "respond", "decision": "respond"}
            if name == "respond":
                update.update(reply=empty_reply("notice", "처리 중 오류가 발생했어요. 잠시 후 다시 시도해 주세요."), status="error")
        ctx.pub.emit("node_exited", node=name, round=rnd, elapsed_ms=round((time.perf_counter() - started) * 1000),
                     summary=_summary(name, update))
        return update
    return wrapper


def build_graph():
    g = StateGraph(AgentState, context_schema=RunContext)
    g.add_node("analyze", node("analyze", analyze))
    g.add_node("plan", node("plan", plan))
    g.add_node("execute", node("execute", execute))
    g.add_node("judge", node("judge", judge))
    g.add_node("respond", node("respond", respond))
    g.add_edge(START, "analyze")
    g.add_conditional_edges("analyze", lambda s: s.get("route", "respond"), {"plan": "plan", "respond": "respond"})
    g.add_edge("plan", "execute")
    g.add_edge("execute", "judge")
    g.add_conditional_edges("judge", lambda s: {"replan": "plan", "enrich": "execute"}.get(s.get("decision"), "respond"),
                            {"plan": "plan", "execute": "execute", "respond": "respond"})
    g.add_edge("respond", END)
    return g.compile()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class AgentRunner:
    """요청 1건을 실행한다. 발행은 버스에만 하고, 로깅 Agent의 연결 여부와 무관하게 동작한다."""

    def __init__(self, registry: ToolRegistry, bus: EventBus, memory_repo: SessionMemoryRepository,
                 plan_service: PlanService, cache: SessionCache, settings_fn: Callable[[], Settings] = get_settings,
                 llm_factory: Callable[[Settings], LLMClient] | None = None,
                 inspection_reader: Callable[[str], dict | None] | None = None):
        self.registry, self.bus, self.memory_repo = registry, bus, memory_repo
        self.plans, self.cache, self.settings_fn = plan_service, cache, settings_fn
        self.llm_factory = llm_factory or OpenAILLM
        self.inspection_reader = inspection_reader
        self.graph = build_graph()
        self._llm: tuple[tuple, LLMClient] | None = None

    def _get_llm(self, s: Settings) -> tuple[LLMClient | None, str | None]:
        key = (s.openai_api_key, s.openai_base_url, s.llm_model)
        if self._llm and self._llm[0] == key:
            return self._llm[1], None
        try:
            llm = self.llm_factory(s)
        except LLMNotConfigured as e:
            return None, str(e)
        self._llm = (key, llm)
        return llm, None

    def llm_client(self) -> LLMClient | None:
        """로깅 Agent의 진단도 같은 LLM 설정을 쓴다."""
        return self._get_llm(self.settings_fn())[0]

    def _last_inspection(self, session_id: str) -> dict | None:
        if not self.inspection_reader:
            return None
        try:
            return self.inspection_reader(session_id)
        except Exception:  # noqa: BLE001 - 판정을 읽지 못해도 대화는 진행한다
            logger.exception("inspection read failed")
            return None

    def run(self, session_id: str | None, message: str) -> dict[str, Any]:
        s = self.settings_fn()
        session_id = session_id or new_id("s")
        run_id = new_id("r")
        pub = EventPublisher(self.bus, session_id, run_id)
        started = time.perf_counter()
        with TraceCollector(self.bus, run_id) as trace:
            pub.emit("run_started", user_message=message[:500])
            try:
                memory = self.memory_repo.get(session_id) or {}
            except Exception:  # noqa: BLE001
                logger.exception("memory load failed")
                memory = {}
            llm, llm_error = self._get_llm(s)
            ctx = RunContext(session_id=session_id, run_id=run_id, pub=pub, registry=self.registry, llm=llm,
                             llm_error=llm_error, cache=self.cache, memory=memory, plans=self.plans, settings=s,
                             now=datetime.now(KST), last_inspection=self._last_inspection(session_id))
            try:
                final = self.graph.invoke({"session_id": session_id, "run_id": run_id, "user_message": message},
                                          context=ctx, config={"recursion_limit": 50})
            except Exception:  # noqa: BLE001
                logger.exception("graph failed")
                pub.emit("error", where="graph", code="INTERNAL_ERROR", message="처리 중 오류가 발생했습니다.")
                final = {"reply": empty_reply("notice", "처리 중 오류가 발생했어요. 잠시 후 다시 시도해 주세요."), "status": "error"}
            try:
                self.memory_repo.save(session_id, ctx.memory)
            except Exception:  # noqa: BLE001
                logger.exception("memory save failed")
            rp = final.get("replan") or {}
            elapsed = round((time.perf_counter() - started) * 1000)
            pub.emit("run_finished", status=final.get("status", "error"), reply_kind=final["reply"]["kind"],
                     elapsed_ms=elapsed, llm_calls=ctx.stats["llm_calls"], tool_calls=ctx.stats["tool_calls"],
                     cache_hits=ctx.stats["cache_hits"], replan_count=rp.get("count", 0))
        return {
            "session_id": session_id, "run_id": run_id, "status": final.get("status", "error"), "reply": final["reply"],
            "replans": rp.get("history", []), "elapsed_ms": elapsed,
            "trace": [{"seq": e.seq, "ts": e.ts, "type": e.type, "node": e.node, "round": e.payload.get("round"),
                       "summary": summarize_event(e), "payload": e.payload} for e in trace.events],
        }
