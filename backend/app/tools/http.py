"""외부 API 호출 공통 처리 (Tool 정의서 4.4절 실패 코드 규칙).

- TIMEOUT: 규칙으로 1회 재시도 후 실패
- RATE_LIMITED(429): Retry-After가 2초 이하면 기다렸다가 1회 재시도, 길면 바로 실패 (CheapShark 이용 조건)
- 401/403: AUTH_FAILED (IGDB는 호출 쪽에서 토큰을 1회 재발급)
- 5xx, 그 밖의 4xx, JSON 파싱 실패, 연결 실패: UPSTREAM_ERROR
예외 메시지에는 URL(쿼리에 키가 있을 수 있음)과 헤더를 담지 않는다 (NF3002).
"""
from __future__ import annotations

import logging
import time
from typing import Any

import requests

from .base import ErrorCode, ToolFailure

logger = logging.getLogger(__name__)

MAX_RETRY_AFTER_SEC = 2.0


class AuthError(ToolFailure):
    def __init__(self, source: str, status: int):
        super().__init__(ErrorCode.AUTH_FAILED, f"{source} 인증에 실패했습니다 (HTTP {status}).", {"http_status": status})


def request_json(method: str, url: str, *, source: str, timeout: float, params: dict | None = None,
                 headers: dict | None = None, data: Any = None) -> Any:
    """JSON 응답 본문을 돌려준다. 실패는 ToolFailure(또는 AuthError)로 알린다."""
    for attempt in (1, 2):
        try:
            resp = requests.request(method, url, params=params, headers=headers, data=data, timeout=timeout)
        except requests.Timeout:
            if attempt == 1:
                logger.info("%s timeout, retry once", source)
                continue
            raise ToolFailure(ErrorCode.TIMEOUT, f"{source} 응답이 {timeout:g}초 안에 오지 않았습니다.") from None
        except requests.RequestException as e:
            logger.warning("%s connection error: %s", source, type(e).__name__)
            raise ToolFailure(ErrorCode.UPSTREAM_ERROR, f"{source}에 연결하지 못했습니다.") from None

        status = resp.status_code
        if status == 429:
            retry_after = _retry_after(resp)
            if attempt == 1 and retry_after is not None and retry_after <= MAX_RETRY_AFTER_SEC:
                time.sleep(retry_after)
                continue
            raise ToolFailure(ErrorCode.RATE_LIMITED, f"{source} 호출 한도를 넘었습니다. 잠시 후 다시 시도해 주세요.",
                              {"retry_after_sec": retry_after})
        if status in (401, 403):
            raise AuthError(source, status)
        if status >= 500:
            raise ToolFailure(ErrorCode.UPSTREAM_ERROR, f"{source} 서버 오류입니다 (HTTP {status}).", {"http_status": status})
        if status >= 400:
            raise ToolFailure(ErrorCode.UPSTREAM_ERROR, f"{source}가 요청을 거절했습니다 (HTTP {status}).", {"http_status": status})
        try:
            return resp.json()
        except ValueError:
            raise ToolFailure(ErrorCode.UPSTREAM_ERROR, f"{source} 응답 형식을 해석하지 못했습니다.") from None
    raise ToolFailure(ErrorCode.UPSTREAM_ERROR, f"{source} 호출에 실패했습니다.")  # pragma: no cover


def _retry_after(resp: requests.Response) -> float | None:
    value = resp.headers.get("Retry-After") if resp.headers else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
