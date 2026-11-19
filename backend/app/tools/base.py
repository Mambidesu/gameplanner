"""Tool 공통 응답 형식과 실패 코드 (Tool 정의서 4.3·4.4절, F3001).

모든 Tool은 예외를 밖으로 던지지 않는다. 성공이면 ok=True와 data, 실패면 ok=False와 error(code, message, retryable)를
돌려준다. 여러 항목을 다루는 Tool은 Tool 전체가 성공해도 항목마다 status를 둔다.
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)


class ErrorCode(str, Enum):
    """Tool 수준 실패 코드."""

    MISSING_API_KEY = "MISSING_API_KEY"
    AUTH_FAILED = "AUTH_FAILED"
    INVALID_INPUT = "INVALID_INPUT"
    NO_RESULT = "NO_RESULT"
    AMBIGUOUS = "AMBIGUOUS"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    NO_INDEX = "NO_INDEX"


RETRYABLE: dict[ErrorCode, bool] = {
    ErrorCode.MISSING_API_KEY: False,
    ErrorCode.AUTH_FAILED: False,
    ErrorCode.INVALID_INPUT: True,
    ErrorCode.NO_RESULT: True,
    ErrorCode.AMBIGUOUS: False,
    ErrorCode.RATE_LIMITED: True,
    ErrorCode.TIMEOUT: True,
    ErrorCode.UPSTREAM_ERROR: False,
    ErrorCode.NO_INDEX: False,
}


class ItemStatus(str, Enum):
    """항목 수준 상태. 일시 오류(TIMEOUT 등)도 항목 하나에만 해당하면 항목 상태로 남긴다."""

    OK = "OK"
    NO_PLAYER_INFO = "NO_PLAYER_INFO"
    NO_STEAM_ID = "NO_STEAM_ID"
    NO_PRICE = "NO_PRICE"
    NO_DEAL = "NO_DEAL"
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"


class ToolError(BaseModel):
    code: ErrorCode
    message: str
    retryable: bool
    details: dict[str, Any] | None = None


class ToolMeta(BaseModel):
    source: str
    elapsed_ms: int = 0
    requested: dict[str, Any] = Field(default_factory=dict, description="호출자가 지정한 인자")
    actual: dict[str, Any] = Field(default_factory=dict, description="실제 조회에 적용한 기준")
    defaults_applied: list[str] = Field(default_factory=list, description="지정하지 않아 기본값을 쓴 인자")
    estimated: bool = Field(False, description="요청한 기준과 다른 기준으로 조회한 값이 섞였는지")
    notes: list[str] = Field(default_factory=list)


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] | None = None
    error: ToolError | None = None
    meta: ToolMeta


class ToolFailure(Exception):
    """Tool 구현 내부에서 Tool 수준 실패를 알릴 때 쓴다. Tool.run이 ToolResult로 바꾼다."""

    def __init__(self, code: ErrorCode, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def _validation_message(e: ValidationError) -> str:
    """입력 검증 오류를 필드 이름과 이유로만 요약한다 (입력값 자체는 담지 않음)."""
    parts = []
    for err in e.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "입력"
        parts.append(f"{loc}: {err.get('msg', '형식 오류')}")
    return "입력값이 올바르지 않습니다. " + "; ".join(parts)


class Tool(ABC):
    """Tool 기본 클래스. 하위 클래스는 이름·설명·입력 모델과 _execute만 정의한다."""

    name: ClassVar[str]
    description: ClassVar[str]          # Agent에게 주는 설명: 기능이 아니라 '언제 쓰는지'
    category: ClassVar[Literal["external_api", "local_server"]]
    source: ClassVar[str]
    requirement: ClassVar[str]
    input_model: ClassVar[type[BaseModel]]
    criteria_fields: ClassVar[tuple[str, ...]] = ()   # 지정하지 않으면 기본값을 기록할 조회 기준 (F3002)

    def run(self, args: dict[str, Any] | BaseModel | None = None) -> ToolResult:
        started = time.perf_counter()
        meta = ToolMeta(source=self.source)
        raw = args.model_dump(exclude_unset=True) if isinstance(args, BaseModel) else dict(args or {})
        meta.requested = raw
        try:
            try:
                params = self.input_model.model_validate(raw)
            except ValidationError as e:
                raise ToolFailure(ErrorCode.INVALID_INPUT, _validation_message(e)) from None
            meta.actual = params.model_dump()
            meta.defaults_applied = [f"{k}={getattr(params, k)}" for k in self.criteria_fields if k not in raw]
            data = self._execute(params, meta)
            return self._finish(ToolResult(ok=True, data=data, meta=meta), started)
        except ToolFailure as f:
            err = ToolError(code=f.code, message=f.message, retryable=RETRYABLE[f.code], details=f.details)
            return self._finish(ToolResult(ok=False, error=err, meta=meta), started)
        except Exception:  # noqa: BLE001 - 어떤 예외도 밖으로 내보내지 않는다 (NF3003)
            logger.exception("tool %s failed unexpectedly", self.name)
            err = ToolError(code=ErrorCode.UPSTREAM_ERROR, message="Tool 내부 처리 중 오류가 발생했습니다.",
                            retryable=RETRYABLE[ErrorCode.UPSTREAM_ERROR])
            return self._finish(ToolResult(ok=False, error=err, meta=meta), started)

    @staticmethod
    def _finish(result: ToolResult, started: float) -> ToolResult:
        result.meta.elapsed_ms = round((time.perf_counter() - started) * 1000)
        return result

    @abstractmethod
    def _execute(self, params: BaseModel, meta: ToolMeta) -> dict[str, Any]:
        """성공하면 data(dict)를 돌려주고, Tool 수준 실패는 ToolFailure로 알린다."""

    def missing_config(self) -> list[str]:
        """실행에 필요한데 설정되지 않은 환경변수 이름 (키 값은 담지 않음)."""
        return []

    def spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "source": self.source,
            "requirement": self.requirement,
            "description": self.description,
            "input_schema": self.input_model.model_json_schema(),
        }
