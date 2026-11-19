"""구성 요소 조립. API 서버, 스크립트, 테스트가 같은 방식으로 Agent·Tool·이벤트·저장소를 만든다."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .agent.cache import SessionCache
from .agent.graph import AgentRunner
from .agent.llm import LLMClient
from .config import Settings, get_settings
from .data.db import APP_SCHEMA, LOGS_SCHEMA, Database
from .data.logs_repo import LogRepository
from .data.plans_repo import PlanRepository
from .data.sessions_repo import SessionMemoryRepository
from .events.bus import EventBus
from .logging_agent.agent import LoggingAgent
from .services.plans import PlanService
from .tools.registry import ToolRegistry, build_default_registry


@dataclass
class Container:
    settings_fn: Callable[[], Settings]
    plans_repo: PlanRepository
    memory_repo: SessionMemoryRepository
    logs_repo: LogRepository
    plan_service: PlanService
    bus: EventBus
    logging_agent: LoggingAgent
    registry: ToolRegistry
    cache: SessionCache
    runner: AgentRunner


def build_container(data_dir: Path | None = None, registry: ToolRegistry | None = None,
                    llm_factory: Callable[[Settings], LLMClient] | None = None,
                    logging_enabled: bool | None = None,
                    settings_fn: Callable[[], Settings] = get_settings) -> Container:
    s = settings_fn()
    data_dir = Path(data_dir or s.data_dir)
    app_db = Database(data_dir / "app.db", APP_SCHEMA)
    logs_db = Database(data_dir / "logs.db", LOGS_SCHEMA)
    plans_repo, memory_repo, logs_repo = PlanRepository(app_db), SessionMemoryRepository(app_db), LogRepository(logs_db)
    plan_service = PlanService(plans_repo)
    bus = EventBus()
    logging_agent = LoggingAgent(logs_repo)
    if s.logging_agent_enabled if logging_enabled is None else logging_enabled:
        logging_agent.attach(bus)
    registry = registry or build_default_registry()
    cache = SessionCache(s.cache_ttl_sec)
    runner = AgentRunner(registry, bus, memory_repo, plan_service, cache, settings_fn=settings_fn, llm_factory=llm_factory)
    return Container(settings_fn, plans_repo, memory_repo, logs_repo, plan_service, bus, logging_agent, registry, cache, runner)
