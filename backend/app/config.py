"""실행 설정 (Agent설계 14절).

모든 키는 저장소 루트의 .env에서 읽는다. 셸에 같은 이름의 환경변수가 있어도 .env를 우선한다
(설계 시험에서 셸의 다른 OPENAI_API_KEY 때문에 API 키가 무시된 사례가 있었음).
설정값은 호출할 때마다 os.environ에서 읽어, 테스트에서 환경변수를 바꿔 실패 경로를 확인할 수 있게 한다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
# PLANNER_ENV_FILE로 다른 설정 파일을 지정할 수 있다 (예: 키 누락 상태를 재현하는 검증용 설정)
ENV_FILE = Path(os.getenv("PLANNER_ENV_FILE") or ROOT / ".env")
load_dotenv(ENV_FILE, override=True)

DEFAULT_USER_AGENT = "GamePlayPlanner/0.1 (student project)"


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None
    openai_base_url: str | None
    llm_model: str
    igdb_client_id: str | None
    igdb_client_secret: str | None
    cheapshark_user_agent: str
    replan_limit: int
    worker_retry_limit: int
    tool_timeout_sec: float
    cache_ttl_sec: int
    logging_agent_enabled: bool
    data_dir: Path
    anomaly_replan_threshold: int
    diagnosis_async: bool


def get_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR") or ROOT / "backend" / "data")
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    return Settings(
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_base_url=os.getenv("OPENAI_BASE_URL") or None,
        llm_model=os.getenv("LLM_MODEL") or "gpt-4.1-mini",
        igdb_client_id=os.getenv("IGDB_CLIENT_ID") or None,
        igdb_client_secret=os.getenv("IGDB_CLIENT_SECRET") or None,
        cheapshark_user_agent=os.getenv("CHEAPSHARK_USER_AGENT") or DEFAULT_USER_AGENT,
        replan_limit=_int("REPLAN_LIMIT", 3),
        worker_retry_limit=_int("WORKER_RETRY_LIMIT", 1),
        tool_timeout_sec=_float("TOOL_TIMEOUT_SEC", 10.0),
        cache_ttl_sec=_int("CACHE_TTL_SEC", 1800),
        logging_agent_enabled=(os.getenv("LOGGING_AGENT_ENABLED", "true").lower() != "false"),
        data_dir=data_dir,
        anomaly_replan_threshold=_int("ANOMALY_REPLAN_THRESHOLD", _int("REPLAN_LIMIT", 3)),
        diagnosis_async=(os.getenv("DIAGNOSIS_ASYNC", "true").lower() != "false"),
    )
