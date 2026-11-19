"""LLM 호출 계층. 노드는 이 인터페이스만 써서, 테스트에서는 가짜 LLM으로 바꿀 수 있다."""
from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from ..config import Settings


class LLMNotConfigured(RuntimeError):
    pass


class LLMClient(Protocol):
    model: str

    def structured(self, schema: type[BaseModel], system: str, user: str) -> BaseModel: ...

    def text(self, system: str, user: str) -> str: ...


class OpenAILLM:
    """OpenAI 호환 API를 LangChain ChatOpenAI로 호출한다."""

    def __init__(self, settings: Settings):
        if not settings.openai_api_key:
            raise LLMNotConfigured("OPENAI_API_KEY")
        from langchain_openai import ChatOpenAI

        self.model = settings.llm_model
        self._llm = ChatOpenAI(model=settings.llm_model, temperature=0, timeout=30, max_retries=1,
                               api_key=settings.openai_api_key, base_url=settings.openai_base_url)

    def structured(self, schema: type[BaseModel], system: str, user: str) -> BaseModel:
        return self._llm.with_structured_output(schema, method="json_schema").invoke([("system", system), ("human", user)])

    def text(self, system: str, user: str) -> str:
        return str(self._llm.invoke([("system", system), ("human", user)]).content).strip()
