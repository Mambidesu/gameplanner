"""Tool 단위 테스트 공통: 외부 HTTP를 가짜 응답으로 바꾼다 (실제 API를 부르지 않음)."""
from __future__ import annotations

import os

os.environ.setdefault("PLANNER_NO_AUTOAPP", "1")   # 테스트에서는 기본 앱(실제 데이터 폴더)을 만들지 않음

from typing import Any, Callable

import pytest

from app.tools import cheapshark, igdb

INVALID_JSON = object()


class FakeResponse:
    def __init__(self, status_code: int = 200, body: Any = None, headers: dict | None = None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        if self._body is INVALID_JSON:
            raise ValueError("invalid json")
        return self._body


class FakeHTTP:
    """(메서드, URL 일부, 조건)별로 응답을 차례대로 돌려준다. 마지막 응답은 반복된다."""

    def __init__(self):
        self.routes: list[tuple[str, str, Callable | None, list]] = []
        self.calls: list[dict] = []

    def add(self, method: str, url_part: str, *responses, when: Callable[[dict, Any], bool] | None = None):
        self.routes.append((method, url_part, when, list(responses)))
        return self

    def count(self, url_part: str, when: Callable[[dict, Any], bool] | None = None) -> int:
        return sum(1 for c in self.calls if url_part in c["url"] and (when is None or when(c["params"] or {}, c["data"])))

    def __call__(self, method, url, params=None, headers=None, data=None, timeout=None):
        self.calls.append({"method": method, "url": url, "params": params, "headers": headers, "data": data})
        for m, part, when, queue in self.routes:
            if m == method and part in url and (when is None or when(params or {}, data)) and queue:
                r = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError(f"예상하지 못한 호출: {method} {url} {params}")


@pytest.fixture
def http(monkeypatch):
    fake = FakeHTTP()
    monkeypatch.setattr("app.tools.http.requests.request", fake)
    monkeypatch.setattr("app.tools.http.time.sleep", lambda s: None)
    monkeypatch.setattr(igdb, "TOKENS", igdb._TokenCache())
    monkeypatch.setattr(cheapshark, "STORES", cheapshark._StoreNames())
    monkeypatch.setenv("IGDB_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("CHEAPSHARK_USER_AGENT", "GamePlayPlanner/test")
    return fake


def token_ok(fake: FakeHTTP, *extra):
    return fake.add("POST", "id.twitch.tv", FakeResponse(200, {"access_token": "tok", "expires_in": 3600}), *extra)
