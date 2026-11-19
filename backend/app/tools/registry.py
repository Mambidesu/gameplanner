"""Tool 레지스트리 (F3001).

Tool을 이름으로 등록하고, Agent에는 이름·설명·입력 스키마만 넘긴다.
새 Tool은 Tool을 상속해 name·description·input_model·_execute를 정의한 뒤 register()로 등록하면
계획 수립 단계의 Tool 명세 목록에 자동으로 포함된다.
"""
from __future__ import annotations

from typing import Any, Iterable

from .base import ErrorCode, RETRYABLE, Tool, ToolError, ToolMeta, ToolResult


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()):
        self._tools: dict[str, Tool] = {}
        for t in tools:
            self.register(t)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"이미 등록된 Tool 이름입니다: {tool.name}")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def run(self, name: str, args: dict[str, Any] | None = None) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(ok=False, meta=ToolMeta(source="registry", requested=dict(args or {})),
                              error=ToolError(code=ErrorCode.INVALID_INPUT, message=f"등록되지 않은 Tool입니다: {name}",
                                              retryable=RETRYABLE[ErrorCode.INVALID_INPUT]))
        return tool.run(args)

    def specs(self) -> list[dict[str, Any]]:
        """등록된 Tool 명세 전체 (GET /api/tools, 4.1 검증용)."""
        return [t.spec() for t in self._tools.values()]

    def agent_specs(self) -> list[dict[str, Any]]:
        """Agent(LLM)에게 넘기는 명세: 이름·설명·입력 스키마만."""
        return [{"name": t.name, "description": t.description, "input_schema": t.input_model.model_json_schema()}
                for t in self._tools.values()]

    def missing_config(self) -> dict[str, list[str]]:
        return {t.name: t.missing_config() for t in self._tools.values()}

    def langchain_tools(self) -> list:
        """LangChain StructuredTool로 변환한다 (bind_tools 등 LangChain이 인식하는 형식)."""
        from langchain_core.tools import StructuredTool

        out = []
        for t in self._tools.values():
            def _call(_tool=t, **kwargs):
                return _tool.run(kwargs).model_dump(mode="json")
            out.append(StructuredTool.from_function(func=_call, name=t.name, description=t.description,
                                                    args_schema=t.input_model))
        return out


def build_default_registry() -> ToolRegistry:
    """필수 외부 API 툴 3개를 등록한 레지스트리. 로컬 서버 API 툴(심화)은 구현 시 여기에 추가한다."""
    from .cheapshark import GetDealInfoTool
    from .igdb import SearchGamesTool
    from .steam_store import GetGameDetailsTool

    return ToolRegistry([SearchGamesTool(), GetGameDetailsTool(), GetDealInfoTool()])
