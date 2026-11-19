"""FastAPI 앱 (F3017). 실행: uvicorn app.api.main:app --app-dir backend --port 8000

화면에는 키 값이나 예외 상세를 보내지 않는다 (NF3002). 오류는 {"error": {"code", "message"}} 형식으로 통일한다.
"""
from __future__ import annotations

import logging
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from ..container import Container, build_container
from .routes import chat_router, logs_router, plans_router, status_router

logger = logging.getLogger(__name__)
DEFAULT_ORIGINS = "http://localhost:5500,http://127.0.0.1:5500"


def create_app(container: Container | None = None) -> FastAPI:
    app = FastAPI(title="AI 게임 플레이 플래너 API", version="0.1.0",
                  description="대화(메인 Agent), 계획 관리, 실행 로그 조회 API")
    app.state.container = container or build_container()
    origins = [o.strip() for o in (os.getenv("CORS_ORIGINS") or DEFAULT_ORIGINS).split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            body = exc.detail
        else:
            code, message = {404: ("NOT_FOUND", "요청한 경로를 찾을 수 없습니다."),
                             405: ("METHOD_NOT_ALLOWED", "허용되지 않은 요청입니다.")}.get(
                exc.status_code, ("HTTP_ERROR", "요청을 처리할 수 없습니다."))
            body = {"code": code, "message": message}
        return JSONResponse(status_code=exc.status_code, content={"error": body})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        fields = sorted({".".join(str(x) for x in e.get("loc", ())[1:]) or "body" for e in exc.errors()})
        return JSONResponse(status_code=422, content={"error": {"code": "VALIDATION_ERROR",
                                                                "message": "입력 형식이 올바르지 않습니다: " + ", ".join(fields)}})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        logger.exception("unhandled error")
        return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": "서버 오류가 발생했습니다."}})

    for r in (chat_router, plans_router, logs_router, status_router):
        app.include_router(r)
    return app


def _lazy_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()


app = _lazy_app() if os.getenv("PLANNER_NO_AUTOAPP") != "1" else None
