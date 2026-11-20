"""API 경로 (F3017, API명세서 2~5절). 대화, 계획 관리, 실행 로그, 상태를 서로 다른 경로로 나눈다."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..container import Container
from ..services.plans import PlanError
from .schemas import (ChatRequest, ChatResponse, Health, LogDetail, LogSessionList, PlanCreate, PlanList, Plan,
                      PlanSaveResult, PlanUpdate, ToolSpec)

chat_router = APIRouter(prefix="/api/chat", tags=["대화"])
plans_router = APIRouter(prefix="/api/plans", tags=["계획 관리"])
logs_router = APIRouter(prefix="/api/logs", tags=["실행 로그"])
status_router = APIRouter(prefix="/api", tags=["상태"])


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status, detail={"code": code, "message": message})


def _c(request: Request) -> Container:
    return request.app.state.container


# ------------------------------------------------------------------ 대화
@chat_router.post("", response_model=ChatResponse, summary="대화 요청 처리 (메인 Agent 실행)")
def chat(body: ChatRequest, request: Request) -> dict:
    c = _c(request)
    result = c.runner.run(body.session_id, body.message)
    result["inspection"] = c.inspections.get_inspection(result["run_id"])   # run_finished 때 규칙 판정이 끝나 있다
    return result


# ------------------------------------------------------------------ 계획
@plans_router.get("", response_model=PlanList, summary="계획 목록 (날짜·시작 시각 순)")
def list_plans(request: Request, date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$")) -> dict:
    return {"items": _c(request).plan_service.list_with_overlaps(date)}


@plans_router.get("/{plan_id}", response_model=Plan, summary="계획 상세")
def get_plan(plan_id: int, request: Request) -> dict:
    plan = _c(request).plans_repo.get(plan_id)
    if plan is None:
        raise ApiError(404, "PLAN_NOT_FOUND", "계획을 찾을 수 없습니다.")
    return plan


@plans_router.post("", status_code=201, response_model=PlanSaveResult, summary="직전 추천을 계획으로 저장")
def create_plan(body: PlanCreate, request: Request) -> dict:
    c = _c(request)
    memory = c.memory_repo.get(body.session_id)
    if memory is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "대화 세션을 찾을 수 없습니다.")
    recs = memory.get("last_recommendations") or []
    if body.recommendation_rank > len(recs):
        raise ApiError(404, "RECOMMENDATION_NOT_FOUND", "해당 순번의 추천이 없습니다.")
    try:
        plan, overlaps = c.plan_service.create_from_recommendation(
            body.session_id, recs[body.recommendation_rank - 1], memory.get("conditions"), body.play_date,
            body.start_time, body.end_time, participants=[p.model_dump() for p in body.participants], memo=body.memo,
            participant_count=body.participant_count)
    except PlanError as e:
        raise ApiError(400, e.code, e.message) from None
    memory["last_plan_id"] = plan["plan_id"]
    c.memory_repo.save(body.session_id, memory)
    return {"plan": plan, "overlaps": overlaps}


@plans_router.patch("/{plan_id}", response_model=PlanSaveResult, summary="계획 수정 (날짜·시각·인원·참여자·메모)")
def update_plan(plan_id: int, body: PlanUpdate, request: Request) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if "participants" in fields and fields["participants"] is not None:
        fields["participants"] = [dict(p) for p in fields["participants"]]
    try:
        result = _c(request).plan_service.update(plan_id, fields)
    except PlanError as e:
        raise ApiError(400, e.code, e.message) from None
    if result is None:
        raise ApiError(404, "PLAN_NOT_FOUND", "계획을 찾을 수 없습니다.")
    plan, overlaps = result
    return {"plan": plan, "overlaps": overlaps}


@plans_router.delete("/{plan_id}", status_code=204, summary="계획 삭제")
def delete_plan(plan_id: int, request: Request) -> Response:
    if not _c(request).plans_repo.delete(plan_id):
        raise ApiError(404, "PLAN_NOT_FOUND", "계획을 찾을 수 없습니다.")
    return Response(status_code=204)


# ------------------------------------------------------------------ 실행 로그 (수정 경로 없음)
@logs_router.get("", response_model=LogSessionList, summary="실행 로그 세션 목록")
def list_logs(request: Request) -> dict:
    return {"items": _c(request).logs_repo.list_sessions()}


@logs_router.get("/{session_id}", response_model=LogDetail, summary="세션 실행 로그 상세 (실행 순서대로)")
def get_log(session_id: str, request: Request, run_id: str | None = None) -> dict:
    c = _c(request)
    detail = c.logs_repo.get_session(session_id, run_id)
    if detail is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "실행 로그를 찾을 수 없습니다.")
    found = c.inspections.for_session(session_id)
    for run in detail["runs"]:
        run.update(found.get(run["run_id"], {}))
    return detail


@logs_router.delete("/{session_id}", status_code=204, summary="세션 실행 로그 삭제")
def delete_log(session_id: str, request: Request) -> Response:
    c = _c(request)
    if not c.logs_repo.delete_session(session_id):
        raise ApiError(404, "SESSION_NOT_FOUND", "실행 로그를 찾을 수 없습니다.")
    c.inspections.delete_session(session_id)
    return Response(status_code=204)


# ------------------------------------------------------------------ 상태
@status_router.get("/health", response_model=Health, summary="설정 상태 (키 값은 담지 않음)")
def health(request: Request) -> dict:
    c = _c(request)
    s = c.settings_fn()
    tools = {name: {"ready": not miss, "missing": miss} for name, miss in c.registry.missing_config().items()}
    llm_missing = [] if s.openai_api_key else ["OPENAI_API_KEY"]
    return {"status": "ok", "llm": {"ready": not llm_missing, "missing": llm_missing, "model": s.llm_model},
            "tools": tools, "logging_agent": "on" if c.logging_agent.attached else "off"}


@status_router.get("/tools", response_model=list[ToolSpec], summary="등록된 Tool 명세")
def tools(request: Request) -> list[dict]:
    return _c(request).registry.specs()
